#!/usr/bin/env python3

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import traceback
import zlib
from pathlib import Path
from tkinter import Tk, BooleanVar, Canvas, StringVar, filedialog, messagebox
from tkinter import ttk
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from arc_slot_tool import (
    align_arc_rig,
    rebase_arc_to_reference,
    CHEST_ONLY_BONE_IDS,
    ensure_helm_xfs,
    normalize_arc_rig,
    reference_rig_from_arcs,
    restrict_reference_rig,
    rewrite_arc,
)


TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_KABUTO_RIG_ARC = TOOLS_DIR / "template" / "body.arc"
ALIGN_REFERENCE_ARMOR_A = "Armor A"
ALIGN_REFERENCE_KABUTO = "Kabuto rig"
ALIGN_REFERENCE_ARMOR_B = "Armor B"
ALIGN_REFERENCE_KABUTO_REBASE = "Kabuto rebase"
PERSONALIZATION_PATH = TOOLS_DIR / "personalization.json"
DEVKITPRO_GUIDE = "https://devkitpro.org/wiki/Getting_Started"
ARM_GCC_NAME = "arm-none-eabi-gcc.exe"
DEFAULT_PERSONALIZATION = {
    "arm_gcc": "",
    "devkitpro_check_shown": False,
}
SLOTS = ("helm", "body", "arm", "wst", "leg")
KEEP_B = "(keep Armor B)"
MERGE_MANIFEST = "dual_model/merge_manifest.json"
RMODEL = 0x58A15856
ARMOR_PATH = re.compile(
    r"(?:^|/)romfs/nativeNX/arc/player/com/([mf])/(\d{3})/(helm|body|arm|wst|leg)\.arc$",
    re.IGNORECASE,
)


def detect_arm_gcc(configured_path=""):
    candidates = []
    if configured_path:
        candidates.append(Path(configured_path).expanduser())

    devkitarm = os.environ.get("DEVKITARM")
    if devkitarm:
        candidates.append(Path(devkitarm) / "bin" / ARM_GCC_NAME)

    devkitpro = os.environ.get("DEVKITPRO")
    if devkitpro:
        candidates.append(Path(devkitpro) / "devkitARM" / "bin" / ARM_GCC_NAME)

    from_path = shutil.which(ARM_GCC_NAME) or shutil.which("arm-none-eabi-gcc")
    if from_path:
        candidates.append(Path(from_path))

    for drive in ("C:\\", "D:\\"):
        candidates.append(Path(drive) / "devkitPro" / "devkitARM" / "bin" / ARM_GCC_NAME)

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def load_personalization(path=PERSONALIZATION_PATH):
    settings_exists = path.exists()
    if settings_exists:
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
        if not isinstance(settings, dict):
            raise ValueError(f"Personalization file must contain a JSON object: {path}")
    else:
        settings = DEFAULT_PERSONALIZATION.copy()

    settings.setdefault("arm_gcc", "")
    settings.setdefault("devkitpro_check_shown", False)
    if not isinstance(settings["arm_gcc"], str):
        raise ValueError("The 'arm_gcc' setting must be a string.")
    if not isinstance(settings["devkitpro_check_shown"], bool):
        raise ValueError("The 'devkitpro_check_shown' setting must be true or false.")

    original_settings = settings.copy()
    compiler = detect_arm_gcc(settings["arm_gcc"])
    if compiler:
        settings["arm_gcc"] = str(compiler)
    if not settings_exists or settings != original_settings:
        path.write_text(
            json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return settings, compiler is not None


def save_personalization(settings, path=PERSONALIZATION_PATH):
    path.write_text(
        json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def path_key(value):
    return value.replace("\\", "/").lower()


def parse_arc(data):
    if len(data) < 12 or data[:4] != b"ARC\0":
        raise ValueError("invalid ARC header")
    version, count = struct.unpack_from("<HH", data, 4)
    if version != 17 or 12 + count * 80 > len(data):
        raise ValueError("unsupported ARC version")

    entries = []
    for index in range(count):
        table = 12 + index * 80
        raw_name = data[table:table + 64]
        name = raw_name.split(b"\0", 1)[0].decode("ascii", "replace")
        resource_type, size, flags, offset = struct.unpack_from("<IIII", data, table + 64)
        entries.append({
            "index": index,
            "table": table,
            "name": name,
            "raw_name": raw_name,
            "resource_type": resource_type,
            "size": size,
            "flags": flags,
            "offset": offset,
        })
    return entries


def model_info(data, entry):
    blob = data[entry["offset"]:entry["offset"] + entry["size"]]
    if entry["flags"] & 0x40000000:
        blob = zlib.decompress(blob)
    if len(blob) < 28 or blob[:4] != b"MOD\0":
        return None
    bones = struct.unpack_from("<H", blob, 6)[0]
    vertices, indices = struct.unpack_from("<II", blob, 12)
    vertex_bytes = struct.unpack_from("<I", blob, 24)[0]
    return {
        "bones": bones,
        "vertices": vertices,
        "indices": indices,
        "vertex_bytes": vertex_bytes,
    }


def read_arc_models(data):
    result = []
    for entry in parse_arc(data):
        if entry["resource_type"] != RMODEL:
            continue
        info = model_info(data, entry)
        if info:
            result.append({"path": entry["name"], **info})
    return result


def load_kabuto_body_rig(arc_path):
    if not arc_path.is_file():
        raise ValueError(f"Kabuto body rig ARC does not exist: {arc_path}")

    body_arc = arc_path.read_bytes()
    candidates = []
    for entry in parse_arc(body_arc):
        if entry["resource_type"] != RMODEL:
            continue
        start = entry["offset"]
        end = start + entry["size"]
        if start < 0 or end > len(body_arc):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = body_arc[start:end]
        if entry["flags"] & 0x40000000:
            try:
                payload = zlib.decompress(payload)
            except zlib.error as exc:
                raise ValueError(
                    f"could not decompress Kabuto body model {entry['name']}"
                ) from exc
        if len(payload) < 16 or payload[:4] != b"MOD\0":
            continue
        bones = struct.unpack_from("<H", payload, 6)[0]
        vertices = struct.unpack_from("<I", payload, 12)[0]
        if bones > 0 and vertices > 0:
            candidates.append((entry["name"], bytes(payload)))

    if len(candidates) != 1:
        raise ValueError(
            "Kabuto body rig ARC must contain exactly one rModel with bones "
            f"and vertices; found {len(candidates)}."
        )
    return candidates[0][1]


def model_path_for_slot(source_path, target_slot, gender, code):
    match = re.fullmatch(
        r"(.+[\\/])([mf])[\\/]pl\d{3}[\\/]m_(helm|body|arm|wst|leg)\d{3}",
        source_path,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError(
            "Cannot infer the destination model path from source path "
            f"{source_path!r}; the target ARC has no model to use as a reference."
        )
    prefix, _, separator = match.group(1), match.group(2), "\\"
    if "/" in source_path and "\\" not in source_path:
        separator = "/"
    return (
        f"{prefix}{gender}{separator}pl{code}{separator}"
        f"m_{target_slot}{code}"
    )


def model_path_for_transfer(source_path, target_slot, target_model, gender, code):
    if target_model:
        return target_model["path"]
    return model_path_for_slot(source_path, target_slot, gender, code)


def apply_arc_drag(slot_maps, b_slot_sources, source_side, source_slot, target_slot):
    if source_side not in ("A", "B"):
        raise ValueError(f"unsupported ARC source side: {source_side}")
    if source_slot not in SLOTS or target_slot not in SLOTS:
        raise ValueError("ARC source and destination must be valid armor slots.")

    updated_maps = dict(slot_maps)
    updated_b_sources = dict(b_slot_sources)
    if source_slot == target_slot and source_side == "B":
        return updated_maps, updated_b_sources

    if source_side == "A":
        conflict = next(
            (
                other for other, destination in updated_maps.items()
                if other != source_slot and destination == target_slot
            ),
            None,
        )
        if conflict:
            raise ValueError(
                f"Armor B {target_slot} already receives Armor A {conflict}."
            )
        if updated_b_sources[target_slot] != target_slot:
            raise ValueError(
                f"Armor B {target_slot} is already part of a B-to-B swap."
            )
        updated_maps[source_slot] = target_slot
        return updated_maps, updated_b_sources

    a_targets = {
        destination for destination in updated_maps.values()
        if destination != KEEP_B
    }
    if source_slot in a_targets or target_slot in a_targets:
        raise ValueError(
            "Clear the Armor A mapping before swapping an assigned Armor B slot."
        )
    updated_b_sources[source_slot], updated_b_sources[target_slot] = (
        updated_b_sources[target_slot],
        updated_b_sources[source_slot],
    )
    return updated_maps, updated_b_sources


def resolve_arc_sources(slot_maps, b_slot_sources):
    if (
        set(b_slot_sources) != set(SLOTS)
        or set(b_slot_sources.values()) != set(SLOTS)
    ):
        raise ValueError("Armor B slot sources must form a complete one-to-one mapping.")

    output_sources = {
        slot: ("B", b_slot_sources[slot])
        for slot in SLOTS
    }
    assigned_targets = {}
    for source_slot in SLOTS:
        target_slot = slot_maps.get(source_slot, KEEP_B)
        if target_slot == KEEP_B:
            continue
        if target_slot not in SLOTS:
            raise ValueError(f"Invalid Armor B target slot: {target_slot}")
        if target_slot in assigned_targets:
            raise ValueError(
                f"Armor B {target_slot} receives more than one Armor A ARC."
            )
        if b_slot_sources[target_slot] != target_slot:
            raise ValueError(
                f"Armor B {target_slot} is already part of a B-to-B swap."
            )
        assigned_targets[target_slot] = source_slot
        output_sources[target_slot] = ("A", source_slot)
    return output_sources


def find_zip_arcs(zip_path):
    candidates = {}
    with ZipFile(zip_path) as bundle:
        for info in bundle.infolist():
            name = path_key(info.filename)
            base = name.rsplit("/", 1)[-1]
            if base not in {f"{slot}.arc" for slot in SLOTS}:
                continue
            slot = base[:-4]
            match = ARMOR_PATH.search(name)
            identity = (match.group(1).lower(), match.group(2)) if match else None
            record = {
                "zip_name": info.filename,
                "data": bundle.read(info),
                "slot": slot,
                "identity": identity,
            }
            candidates.setdefault(identity, {}).setdefault(slot, []).append(record)

    complete = [
        rows for rows in candidates.values()
        if all(slot in rows for slot in SLOTS)
    ]
    if len(complete) != 1:
        if not complete:
            missing = {
                str(identity): [slot for slot in SLOTS if slot not in rows]
                for identity, rows in candidates.items()
            }
            raise ValueError(
                "ZIP must contain exactly one complete armor set with helm.arc, "
                "body.arc, arm.arc, wst.arc and leg.arc.\n"
                f"Missing slot details: {missing}"
            )
        raise ValueError(
            "ZIP contains multiple complete armor sets. Use a ZIP with only one "
            "target armor set."
        )

    selected = complete[0]
    duplicates = [slot for slot in SLOTS if len(selected[slot]) != 1]
    if duplicates:
        raise ValueError(
            "ZIP contains duplicate ARC files for this armor set: "
            + ", ".join(duplicates)
        )
    return {slot: selected[slot][0] for slot in SLOTS}


class DualModelGUI(Tk):
    def __init__(self):
        super().__init__()
        self.title("Dual Armor Model / NRO Builder")
        self.geometry("1180x760")
        self.minsize(980, 650)

        self.personalization_error = None
        try:
            self.personalization, self.arm_gcc_found = load_personalization()
        except (OSError, ValueError) as exc:
            self.personalization = DEFAULT_PERSONALIZATION.copy()
            self.arm_gcc_found = False
            self.personalization_error = str(exc)

        self.zip_a = StringVar()
        self.zip_b = StringVar()
        self.kabuto_rig_arc = StringVar(value=str(DEFAULT_KABUTO_RIG_ARC))
        self.merge_output_zip = StringVar()
        self.merged_zip = StringVar()
        self.output_zip = StringVar()
        self.plugin_filename = StringVar(value="kustom.nro")
        self.armor_gender = StringVar(value="m")
        self.armor_code = StringVar(value="001")
        self.plugin_name = StringVar(value="Custom Dual Armor")
        self.plugin_prefix = StringVar(value="dual")
        self.major = StringVar(value="1")
        self.minor = StringVar(value="0")
        self.patch = StringVar(value="0")
        self.nro_mode = StringVar(value="valor")
        self.nro_hide_mode = StringVar(value="alpha")
        self.normal_slot = StringVar(value="helm")
        self.active_slot = StringVar(value="body")
        self.cc = StringVar(value=self.personalization["arm_gcc"])
        self.status = StringVar(value="Waiting for two armor ZIP files.")

        self.arc_a = {}
        self.arc_b = {}
        self.merged_arcs = {}
        self.slot_maps = {}
        self.mapping_drag_source = None
        self.mapping_drag_side = None
        self.mapping_drag_position = None
        self.mapping_hover_target = None
        self.b_slot_sources = {}
        self.mapping_box_rects = {"A": {}, "B": {}}
        self.mapping_card_details = {"A": {}, "B": {}}
        self.mapping_card_has_geometry = {"A": {}, "B": {}}
        self.normalize_rig_vars = {
            side: {slot: BooleanVar(value=False) for slot in SLOTS}
            for side in ("A", "B")
        }
        self.rig_checkbuttons = {}
        self.align_rig_to_b = BooleanVar(value=True)
        self.align_strength = StringVar(value="1.0")
        self.align_chest_offset = StringVar(value="0")
        self.align_chest_offset_z = StringVar(value="0")
        self.align_upper_body_z = StringVar(value="0")
        self.align_chest_only = BooleanVar(value=False)
        self.align_whole_set = BooleanVar(value=True)
        self.align_reference_source = StringVar(value=ALIGN_REFERENCE_ARMOR_A)

        self.build_ui()
        if self.personalization_error:
            error = self.personalization_error
            self.after(
                100,
                lambda: messagebox.showerror(
                    "Personalization settings error",
                    f"{error}\n\nYou can choose ARM GCC with the Browse button "
                    "to recreate the settings file.",
                ),
            )
        elif (
            not self.arm_gcc_found
            and not self.personalization["devkitpro_check_shown"]
        ):
            self.personalization["devkitpro_check_shown"] = True
            try:
                save_personalization(self.personalization)
            except OSError as exc:
                error = str(exc)
                self.after(
                    100,
                    lambda: messagebox.showerror(
                        "Could not save personalization settings",
                        error,
                    ),
                )
            self.after(150, self.show_devkitpro_missing)

    def show_devkitpro_missing(self):
        messagebox.showwarning(
            "devkitPro ARM GCC not found",
            "The GUI can merge armor ZIPs, but building an NRO requires "
            "arm-none-eabi-gcc from devkitARM.\n\n"
            "Install devkitPro, then use the ARM GCC Browse button or set "
            "'arm_gcc' in personalization.json.\n\n"
            f"Setup guide: {DEVKITPRO_GUIDE}",
        )

    def choose_arm_gcc(self):
        selected = filedialog.askopenfilename(
            title="Select arm-none-eabi-gcc.exe",
            filetypes=(("ARM GCC", ARM_GCC_NAME), ("Executable", "*.exe"), ("All files", "*.*")),
        )
        if not selected:
            return
        self.cc.set(selected)
        try:
            self.save_arm_gcc_setting()
        except OSError as exc:
            messagebox.showerror("Could not save personalization settings", str(exc))

    def save_arm_gcc_setting(self):
        self.personalization["arm_gcc"] = self.cc.get().strip()
        save_personalization(self.personalization)
        self.status.set("ARM GCC path saved to personalization.json.")

    def build_ui(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)

        page1 = ttk.Frame(self.notebook)
        page2 = ttk.Frame(self.notebook)
        self.notebook.add(page1, text="1. Merge Armor ZIPs")
        self.notebook.add(page2, text="2. Build NRO from Merged Armor")

        slots_content, slots_canvas = self.create_scrollable_page(page1)
        nro_content, nro_canvas = self.create_scrollable_page(page2)
        self.page_scroll_canvases = {
            str(page1): slots_canvas,
            str(page2): nro_canvas,
        }
        self.bind_all("<MouseWheel>", self.on_mousewheel)

        self.build_slots_page(slots_content)
        self.build_nro_page(nro_content)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(bottom, textvariable=self.status, foreground="#185").pack(side="left")

    def create_scrollable_page(self, parent):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)

        canvas = Canvas(frame, highlightthickness=0)
        scrollbar = ttk.Scrollbar(
            frame,
            orient="vertical",
            command=canvas.yview,
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        content = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind(
            "<Configure>",
            lambda event: canvas.configure(
                scrollregion=(0, 0, event.width, event.height)
            ),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(window, width=event.width),
        )
        return content, canvas

    def on_mousewheel(self, event):
        canvas = self.page_scroll_canvases.get(self.notebook.select())
        widget = self.winfo_containing(event.x_root, event.y_root)
        current = widget
        while current is not None and current is not canvas:
            current = getattr(current, "master", None)
        if canvas is None or current is None or not event.delta:
            return

        units = int(-event.delta / 120)
        if units == 0:
            units = -1 if event.delta > 0 else 1
        canvas.yview_scroll(units, "units")
        return "break"

    def build_slots_page(self, parent):
        top = ttk.LabelFrame(parent, text="Input ZIP files")
        top.pack(fill="x", padx=8, pady=8)

        ttk.Label(top, text="Armor A / Normal:").grid(row=0, column=0, sticky="w", padx=6, pady=5)
        ttk.Entry(top, textvariable=self.zip_a, width=82).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(top, text="Browse...", command=self.choose_zip_a).grid(row=0, column=2, padx=6)

        ttk.Label(top, text="Armor B / Active:").grid(row=1, column=0, sticky="w", padx=6, pady=5)
        ttk.Entry(top, textvariable=self.zip_b, width=82).grid(row=1, column=1, sticky="ew", padx=6)
        ttk.Button(top, text="Browse...", command=self.choose_zip_b).grid(row=1, column=2, padx=6)
        top.columnconfigure(1, weight=1)

        table_frame = ttk.LabelFrame(parent, text="ARC details")
        table_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        columns = (
            "slot", "a_size", "a_path", "a_specs",
            "b_size", "b_path", "b_specs", "target",
        )
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings", height=5)
        headings = {
            "slot": "Slot",
            "a_size": "A size",
            "a_path": "A model path",
            "a_specs": "A specs",
            "b_size": "B size",
            "b_path": "B model path",
            "b_specs": "B specs",
            "target": "Move A model to",
        }
        widths = {
            "slot": 55, "a_size": 82, "a_path": 220, "a_specs": 150,
            "b_size": 82, "b_path": 220, "b_specs": 150, "target": 125,
        }
        for column in columns:
            self.table.heading(column, text=headings[column])
            self.table.column(column, width=widths[column], anchor="w")
        self.table.pack(side="left", fill="both", expand=True)

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        scrollbar.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scrollbar.set)

        mapping = ttk.LabelFrame(parent, text="Drag ARC data between Armor A and Armor B slots")
        mapping.pack(fill="x", padx=8, pady=(0, 8))
        self.slot_maps = {}
        for slot in SLOTS:
            target_var = StringVar(value=slot if slot == "helm" else KEEP_B)
            self.slot_maps[slot] = target_var
        self.b_slot_sources = {slot: slot for slot in SLOTS}
        self.mapping_canvas = Canvas(
            mapping,
            height=300,
            background="#f7f8fa",
            highlightthickness=0,
        )
        self.mapping_canvas.pack(fill="x", expand=True, padx=8, pady=(8, 2))
        self.mapping_canvas.bind("<Configure>", self.draw_slot_mapping)
        self.mapping_canvas.bind("<ButtonPress-1>", self.start_slot_drag)
        self.mapping_canvas.bind("<B1-Motion>", self.move_slot_drag)
        self.mapping_canvas.bind("<ButtonRelease-1>", self.finish_slot_drag)
        self.mapping_canvas.bind("<Double-Button-1>", self.clear_slot_mapping)
        ttk.Label(
            mapping,
            text=(
                "Drag Armor A to Armor B to replace the whole destination ARC. "
                "Drag between Armor B boxes to swap their complete ARC contents. "
                "Armor A assignments cannot overlap Armor B swaps. "
                "Double-click an Armor A box to keep its Armor B slot unchanged. "
                "Check 'Kabuto rig' on a model box to apply the selected canonical body rig. "
                "Mesh vertices remain unchanged; incompatible bone layouts are rejected."
            ),
            wraplength=1100,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(2, 8))

        align_row = ttk.Frame(mapping)
        align_row.pack(fill="x", padx=8, pady=(0, 4))
        ttk.Checkbutton(
            align_row,
            text=(
                "Retarget set skeleton "
                "(fixes shifted chest/torso)"
            ),
            variable=self.align_rig_to_b,
        ).pack(side="left")
        ttk.Label(align_row, text="Reference skeleton:").pack(
            side="left", padx=(12, 4)
        )
        ttk.Combobox(
            align_row,
            textvariable=self.align_reference_source,
            values=(
                ALIGN_REFERENCE_ARMOR_A,
                ALIGN_REFERENCE_KABUTO,
                ALIGN_REFERENCE_ARMOR_B,
                ALIGN_REFERENCE_KABUTO_REBASE,
            ),
            state="readonly",
            width=14,
        ).pack(side="left")
        ttk.Label(
            align_row,
            text="Strength (0 = keep Armor A, 1 = full):",
        ).pack(side="left", padx=(12, 4))
        ttk.Spinbox(
            align_row,
            textvariable=self.align_strength,
            from_=0.0,
            to=1.0,
            increment=0.05,
            width=5,
        ).pack(side="left")
        ttk.Label(
            align_row,
            text="Chest offset (+ lowers torso, - raises):",
        ).pack(side="left", padx=(12, 4))
        ttk.Spinbox(
            align_row,
            textvariable=self.align_chest_offset,
            from_=-30.0,
            to=30.0,
            increment=0.5,
            width=6,
        ).pack(side="left")
        ttk.Label(
            align_row,
            text="Chest Z (+ back, - forward):",
        ).pack(side="left", padx=(12, 4))
        ttk.Spinbox(
            align_row,
            textvariable=self.align_chest_offset_z,
            from_=-30.0,
            to=30.0,
            increment=0.5,
            width=6,
        ).pack(side="left")
        ttk.Label(
            align_row,
            text="Upper body Z (+ back, - forward):",
        ).pack(side="left", padx=(12, 4))
        ttk.Spinbox(
            align_row,
            textvariable=self.align_upper_body_z,
            from_=-30.0,
            to=30.0,
            increment=0.5,
            width=6,
        ).pack(side="left")
        ttk.Checkbutton(
            align_row,
            text="Whole set (Armor B parts too)",
            variable=self.align_whole_set,
        ).pack(side="left", padx=(12, 0))
        ttk.Checkbutton(
            align_row,
            text="Chest bone only",
            variable=self.align_chest_only,
        ).pack(side="left", padx=(12, 0))

        rig_source = ttk.Frame(mapping)
        rig_source.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Label(rig_source, text="Kabuto body rig ARC:").pack(side="left")
        ttk.Entry(rig_source, textvariable=self.kabuto_rig_arc).pack(
            side="left", fill="x", expand=True, padx=6
        )
        ttk.Button(
            rig_source,
            text="Browse...",
            command=self.choose_kabuto_rig_arc,
        ).pack(side="left")

        merge = ttk.LabelFrame(parent, text="Stage 1: export merged armor without a plugin")
        merge.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(merge, text="Target gender/set:").pack(side="left", padx=(8, 3))
        ttk.Combobox(
            merge, textvariable=self.armor_gender, values=("m", "f"),
            state="readonly", width=4,
        ).pack(side="left", padx=3)
        ttk.Entry(merge, textvariable=self.armor_code, width=6).pack(side="left", padx=3)
        ttk.Label(merge, text="Merged armor ZIP:").pack(side="left", padx=(8, 4))
        ttk.Entry(merge, textvariable=self.merge_output_zip).pack(
            side="left", fill="x", expand=True, padx=4
        )
        ttk.Button(merge, text="Browse...", command=self.choose_merge_output).pack(
            side="left", padx=4
        )
        ttk.Button(
            merge,
            text="Export merged armor ZIP",
            command=self.start_merge_export,
        ).pack(side="left", padx=8)

    def build_nro_page(self, parent):
        merged = ttk.LabelFrame(parent, text="Merged armor input")
        merged.pack(fill="x", padx=8, pady=8)
        ttk.Label(merged, text="Select the ZIP exported in Stage 1:").pack(
            side="left", padx=(8, 4)
        )
        ttk.Entry(merged, textvariable=self.merged_zip).pack(
            side="left", fill="x", expand=True, padx=4
        )
        ttk.Button(merged, text="Browse...", command=self.choose_merged_zip).pack(
            side="left", padx=4
        )
        ttk.Button(merged, text="Load merged ZIP", command=self.load_merged_zip).pack(
            side="left", padx=8
        )

        instructions = ttk.Label(
            parent,
            text=(
                "Pilih model dari set hasil merge di bawah. Saat Valor aktif, plugin "
                "akan menampilkan model pada slot Active; slot Normal tampil saat Valor tidak aktif."
            ),
            wraplength=1100,
            justify="left",
        )
        instructions.pack(anchor="w", padx=12)

        left = ttk.LabelFrame(parent, text="Plugin")
        left.pack(side="left", fill="y", padx=8, pady=8)

        grid = ttk.Frame(left)
        grid.pack(fill="x", padx=8, pady=8)

        labels = (
            ("Plugin name", self.plugin_name),
            ("Log prefix", self.plugin_prefix),
        )
        for row, (label, var) in enumerate(labels):
            ttk.Label(grid, text=label + ":").grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(grid, textvariable=var, width=38).grid(row=row, column=1, sticky="ew", pady=4)
        grid.columnconfigure(1, weight=1)

        version = ttk.Frame(left)
        version.pack(fill="x", padx=8, pady=4)
        ttk.Label(version, text="Version:").pack(side="left")
        ttk.Entry(version, textvariable=self.major, width=5).pack(side="left", padx=3)
        ttk.Entry(version, textvariable=self.minor, width=5).pack(side="left", padx=3)
        ttk.Entry(version, textvariable=self.patch, width=5).pack(side="left", padx=3)

        ttk.Label(left, text="Switch mode:").pack(anchor="w", padx=8, pady=(10, 2))
        ttk.Combobox(
            left,
            textvariable=self.nro_mode,
            values=("valor", "always_active", "always_normal"),
            state="readonly",
        ).pack(fill="x", padx=8)
        ttk.Label(left, text="Hidden model method:").pack(anchor="w", padx=8, pady=(10, 2))
        ttk.Combobox(
            left,
            textvariable=self.nro_hide_mode,
            values=("alpha", "zero_geometry"),
            state="readonly",
        ).pack(fill="x", padx=8)
        ttk.Label(
            left,
            text="zero_geometry is experimental and also uses alpha as a hide fallback.",
            wraplength=250,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(2, 0))

        slots = ttk.LabelFrame(parent, text="NRO model values")
        slots.pack(side="left", fill="both", expand=True, padx=8, pady=8)

        self.normal_form = self.make_form_panel(slots, "Normal model (merged ZIP)", self.normal_slot)
        self.active_form = self.make_form_panel(slots, "Valor-active model (merged ZIP)", self.active_slot)

        export = ttk.LabelFrame(parent, text="Export")
        export.pack(side="right", fill="y", padx=8, pady=8)

        ttk.Label(export, text="ARM GCC:").pack(anchor="w", padx=8, pady=(8, 2))
        compiler = ttk.Frame(export)
        compiler.pack(fill="x", padx=8)
        ttk.Entry(compiler, textvariable=self.cc, width=36).pack(side="left", fill="x", expand=True)
        ttk.Button(
            compiler,
            text="Browse",
            command=self.choose_arm_gcc,
        ).pack(side="right", padx=(4, 0))

        ttk.Label(export, text="Target gender / set code:").pack(anchor="w", padx=8, pady=(10, 2))
        target = ttk.Frame(export)
        target.pack(fill="x", padx=8)
        ttk.Combobox(
            target, textvariable=self.armor_gender, values=("m", "f"),
            state="readonly", width=5,
        ).pack(side="left", padx=(0, 5))
        ttk.Entry(target, textvariable=self.armor_code, width=7).pack(side="left")

        ttk.Label(export, text="Final installable ZIP:").pack(anchor="w", padx=8, pady=(10, 2))
        outzip = ttk.Frame(export)
        outzip.pack(fill="x", padx=8)
        ttk.Entry(outzip, textvariable=self.output_zip).pack(side="left", fill="x", expand=True)
        ttk.Button(outzip, text="...", width=3, command=self.choose_output_zip).pack(side="right")

        ttk.Label(export, text="Plugin filename in ZIP:").pack(anchor="w", padx=8, pady=(10, 2))
        ttk.Entry(export, textvariable=self.plugin_filename).pack(fill="x", padx=8)

        ttk.Button(
            export,
            text="Build NRO + final ZIP",
            command=self.start_plugin_build,
        ).pack(fill="x", padx=8, pady=16)

    def make_form_panel(self, parent, title, slot_var):
        frame = ttk.LabelFrame(parent, text=title)
        frame.pack(fill="x", padx=8, pady=8)
        ttk.Label(frame, text="Slot:").grid(row=0, column=0, sticky="w", padx=5, pady=4)
        combo = ttk.Combobox(
            frame,
            textvariable=slot_var,
            values=SLOTS,
            state="readonly",
            width=10,
        )
        combo.grid(row=0, column=1, sticky="w", padx=5)
        combo.bind("<<ComboboxSelected>>", lambda _e: self.update_nro_fields())

        fields = {}
        for row, (label, key) in enumerate((
            ("Internal path", "path"),
            ("Bones", "bones"),
            ("Vertices", "vertices"),
            ("Indices", "indices"),
            ("Vertex bytes", "vertex_bytes"),
        ), start=1):
            var = StringVar()
            fields[key] = var
            ttk.Label(frame, text=label + ":").grid(row=row, column=0, sticky="w", padx=5, pady=2)
            widget = ttk.Entry(frame, textvariable=var, width=30)
            widget.grid(row=row, column=1, sticky="ew", padx=5, pady=2)
        frame.columnconfigure(1, weight=1)
        return fields

    def choose_zip_a(self):
        path = filedialog.askopenfilename(
            title="Select Armor A ZIP",
            filetypes=[("Armor ZIP", "*.zip"), ("All files", "*.*")],
        )
        if path:
            self.zip_a.set(path)
            self.load_zips()

    def choose_zip_b(self):
        path = filedialog.askopenfilename(
            title="Select Armor B ZIP",
            filetypes=[("Armor ZIP", "*.zip"), ("All files", "*.*")],
        )
        if path:
            self.zip_b.set(path)
            self.load_zips()

    def choose_kabuto_rig_arc(self):
        path = filedialog.askopenfilename(
            title="Select Kabuto body rig ARC",
            filetypes=[("ARC files", "*.arc"), ("All files", "*.*")],
        )
        if path:
            self.kabuto_rig_arc.set(path)

    def choose_output_zip(self):
        path = filedialog.asksaveasfilename(
            title="Save final installable ZIP",
            defaultextension=".zip",
            filetypes=[("ZIP", "*.zip")],
        )
        if path:
            self.output_zip.set(path)

    def choose_merge_output(self):
        path = filedialog.asksaveasfilename(
            title="Save merged armor ZIP",
            defaultextension=".zip",
            filetypes=[("ZIP", "*.zip")],
        )
        if path:
            self.merge_output_zip.set(path)

    def choose_merged_zip(self):
        path = filedialog.askopenfilename(
            title="Select merged armor ZIP",
            filetypes=[("Armor ZIP", "*.zip"), ("All files", "*.*")],
        )
        if path:
            self.merged_zip.set(path)
            self.load_merged_zip()

    def load_merged_zip(self):
        try:
            path = Path(self.merged_zip.get())
            if not path.is_file():
                raise FileNotFoundError(path)
            self.merged_arcs = find_zip_arcs(path)
            identity = self.merged_arcs["helm"]["identity"]
            if identity:
                self.armor_gender.set(identity[0])
                self.armor_code.set(identity[1])
            manifest = self.read_merge_manifest(path)
            normal_slot = manifest.get("normal_slot") if manifest else None
            active_slot = manifest.get("active_slot") if manifest else None
            if (normal_slot in SLOTS and active_slot in SLOTS
                    and self.primary_model(self.merged_arcs, normal_slot)
                    and self.primary_model(self.merged_arcs, active_slot)):
                self.normal_slot.set(normal_slot)
                self.active_slot.set(active_slot)
            else:
                models = {
                    slot: self.primary_model(self.merged_arcs, slot)
                    for slot in SLOTS
                }
                populated = [
                    slot for slot in SLOTS
                    if models[slot] and models[slot]["vertices"] > 0
                ]
                if populated:
                    self.normal_slot.set(populated[0])
                    self.active_slot.set(populated[1] if len(populated) > 1 else populated[0])
            self.update_nro_fields()
            self.status.set(f"Merged armor loaded: {path.name}")
        except Exception as exc:
            messagebox.showerror("Merged ZIP inspection failed", str(exc))
            self.status.set("Failed to load merged armor ZIP.")

    def load_zips(self):
        if not self.zip_a.get() or not self.zip_b.get():
            return
        try:
            self.arc_a = find_zip_arcs(Path(self.zip_a.get()))
            self.arc_b = find_zip_arcs(Path(self.zip_b.get()))
            self.cache_slot_mapping_details()
            identity_a = self.arc_a["helm"]["identity"]
            identity_b = self.arc_b["helm"]["identity"]
            if identity_a and identity_b:
                self.armor_gender.set(identity_b[0])
                self.armor_code.set(identity_b[1])
                if identity_a != identity_b:
                    messagebox.showwarning(
                        "Armor set mismatch",
                        "Armor A dan Armor B berasal dari entry armor berbeda:\n\n"
                        f"Armor A: {identity_a[0]}/{identity_a[1]}\n"
                        f"Armor B: {identity_b[0]}/{identity_b[1]}\n\n"
                        "Ekspor akan menggunakan gender dan kode Armor B. "
                        "Pastikan memang ingin menggabungkan keduanya.",
                    )
            elif identity_a != identity_b:
                messagebox.showwarning(
                    "Armor set path not detected",
                    "Tidak dapat membaca gender/kode armor dari kedua path ZIP. "
                    "Pastikan gender dan kode armor pada panel ekspor sudah benar.",
                )
            self.configure_default_mapping()
            self.update_table()
            self.update_nro_fields()
            self.status.set("Both armor ZIP files loaded.")
        except Exception as exc:
            messagebox.showerror("ZIP inspection failed", str(exc))
            self.status.set("Failed to load armor ZIP files.")

    def draw_slot_mapping(self, event=None):
        if not hasattr(self, "mapping_canvas"):
            return

        canvas = self.mapping_canvas
        canvas.delete("all")
        self.mapping_box_rects = {"A": {}, "B": {}}
        width = max(event.width if event else canvas.winfo_width(), 760)
        card_width = min(400, int(width * 0.36))
        left_x = 10
        right_x = width - card_width - 10
        first_y = 40
        row_step = 49
        card_height = 43

        canvas.create_text(
            left_x,
            15,
            anchor="w",
            text="ARMOR A - SOURCE",
            fill="#1d4ed8",
            font=("TkDefaultFont", 9, "bold"),
        )
        canvas.create_text(
            right_x,
            15,
            anchor="w",
            text="ARMOR B - OUTPUT",
            fill="#157347",
            font=("TkDefaultFont", 9, "bold"),
        )

        for source_slot in SLOTS:
            target_slot = self.slot_maps[source_slot].get()
            if target_slot == KEEP_B:
                continue
            source_index = SLOTS.index(source_slot)
            target_index = SLOTS.index(target_slot)
            source_y = first_y + source_index * row_step + card_height / 2
            target_y = first_y + target_index * row_step + card_height / 2
            middle_x = (left_x + card_width + right_x) / 2
            canvas.create_line(
                left_x + card_width,
                source_y,
                middle_x,
                source_y,
                middle_x,
                target_y,
                right_x,
                target_y,
                fill="#4785d1",
                width=2,
                smooth=True,
                arrow="last",
            )

        for target_slot, source_slot in self.b_slot_sources.items():
            if source_slot == target_slot:
                continue
            reciprocal = self.b_slot_sources.get(source_slot) == target_slot
            if reciprocal and SLOTS.index(source_slot) > SLOTS.index(target_slot):
                continue
            source_y = (
                first_y
                + SLOTS.index(source_slot) * row_step
                + card_height / 2
            )
            target_y = (
                first_y
                + SLOTS.index(target_slot) * row_step
                + card_height / 2
            )
            canvas.create_line(
                right_x + card_width,
                source_y,
                width - 3,
                source_y,
                width - 3,
                target_y,
                right_x + card_width,
                target_y,
                fill="#4a9b70",
                width=2,
                smooth=True,
                arrow="both" if reciprocal else "last",
            )

        for side, x in (("A", left_x), ("B", right_x)):
            for index, slot in enumerate(SLOTS):
                y = first_y + index * row_step
                bounds = (x, y, x + card_width, y + card_height)
                self.mapping_box_rects[side][slot] = bounds

                if side == "B" and slot == self.mapping_hover_target:
                    fill, outline = "#e7f1ff", "#1d4ed8"
                elif side == "A":
                    fill, outline = "#ffffff", "#7aa7df"
                else:
                    fill, outline = "#ffffff", "#84b59a"
                canvas.create_rectangle(
                    *bounds,
                    fill=fill,
                    outline=outline,
                    width=2,
                )
                canvas.create_text(
                    x + 9,
                    y + 5,
                    anchor="nw",
                    text=f"{side} {slot}",
                    fill="#1d4ed8" if side == "A" else "#157347",
                    font=("TkDefaultFont", 9, "bold"),
                )

                detail = self.mapping_card_details[side].get(
                    slot,
                    "No ARC loaded",
                )
                if side == "B":
                    a_source = next(
                        (
                            source for source in SLOTS
                            if self.slot_maps[source].get() == slot
                        ),
                        None,
                    )
                    if a_source:
                        detail = f"replaced by Armor A {a_source}"
                    else:
                        b_source = self.b_slot_sources.get(slot, slot)
                        if b_source != slot:
                            detail = (
                                f"from Armor B {b_source} | "
                                f"{self.mapping_card_details['B'].get(b_source, '')}"
                            )
                max_chars = max(28, int((card_width - 18) / 6))
                if len(detail) > max_chars:
                    detail = "..." + detail[-(max_chars - 3):]
                canvas.create_text(
                    x + 9,
                    y + 25,
                    anchor="nw",
                    text=detail,
                    width=card_width - 18,
                    fill="#40464f",
                    font=("TkDefaultFont", 8),
                )
                check_key = (side, slot)
                checkbutton = self.rig_checkbuttons.get(check_key)
                if checkbutton is None:
                    checkbutton = ttk.Checkbutton(
                        canvas,
                        text="Kabuto rig",
                        variable=self.normalize_rig_vars[side][slot],
                    )
                    self.rig_checkbuttons[check_key] = checkbutton
                has_geometry = self.mapping_card_has_geometry[side].get(
                    slot,
                    False,
                )
                checkbutton.state(
                    ["!disabled"] if has_geometry else ["disabled"]
                )
                canvas.create_window(
                    x + card_width - 8,
                    y + 4,
                    anchor="ne",
                    window=checkbutton,
                )

        if self.mapping_drag_source and self.mapping_drag_position:
            source_y = (
                first_y
                + SLOTS.index(self.mapping_drag_source) * row_step
                + card_height / 2
            )
            x, y = self.mapping_drag_position
            if self.mapping_drag_side == "A":
                middle_x = (left_x + card_width + x) / 2
                canvas.create_line(
                    left_x + card_width,
                    source_y,
                    middle_x,
                    source_y,
                    middle_x,
                    y,
                    x,
                    y,
                    fill="#e28a2b",
                    width=3,
                    smooth=True,
                    arrow="last",
                )
            else:
                canvas.create_line(
                    right_x + card_width,
                    source_y,
                    width - 3,
                    source_y,
                    width - 3,
                    y,
                    x,
                    y,
                    fill="#e28a2b",
                    width=3,
                    smooth=True,
                    arrow="last",
                )

    def _mapping_slot_at(self, side, x, y):
        for slot, (left, top, right, bottom) in self.mapping_box_rects[side].items():
            if left <= x <= right and top <= y <= bottom:
                return slot
        return None

    def cache_slot_mapping_details(self):
        self.mapping_card_details = {"A": {}, "B": {}}
        self.mapping_card_has_geometry = {"A": {}, "B": {}}
        for side, records in (("A", self.arc_a), ("B", self.arc_b)):
            for slot in SLOTS:
                record = records.get(slot)
                models = read_arc_models(record["data"]) if record else []
                model = self.primary_model(records, slot) if record else None
                self.mapping_card_has_geometry[side][slot] = any(
                    current["vertices"] > 0 for current in models
                )
                if model:
                    detail = (
                        f'{model["path"]} | {model["bones"]} bones, '
                        f'{model["vertices"]:,} vertices'
                    )
                elif record:
                    detail = f'{len(record["data"]):,} bytes | no readable rModel'
                else:
                    detail = "No ARC loaded"
                self.mapping_card_details[side][slot] = detail

    def start_slot_drag(self, event):
        if not self.arc_a or not self.arc_b:
            return
        x = self.mapping_canvas.canvasx(event.x)
        y = self.mapping_canvas.canvasy(event.y)
        source_side = next(
            (side for side in ("A", "B") if self._mapping_slot_at(side, x, y)),
            None,
        )
        if source_side is None:
            return
        source = self._mapping_slot_at(source_side, x, y)
        self.mapping_drag_source = source
        self.mapping_drag_side = source_side
        self.mapping_drag_position = (x, y)
        self.mapping_hover_target = None
        self.draw_slot_mapping()

    def move_slot_drag(self, event):
        if not self.mapping_drag_source:
            return
        x = self.mapping_canvas.canvasx(event.x)
        y = self.mapping_canvas.canvasy(event.y)
        self.mapping_drag_position = (x, y)
        self.mapping_hover_target = self._mapping_slot_at("B", x, y)
        self.draw_slot_mapping()

    def finish_slot_drag(self, event):
        source = self.mapping_drag_source
        source_side = self.mapping_drag_side
        if source is None or source_side is None:
            return
        target = self._mapping_slot_at(
            "B",
            self.mapping_canvas.canvasx(event.x),
            self.mapping_canvas.canvasy(event.y),
        )
        self.mapping_drag_source = None
        self.mapping_drag_side = None
        self.mapping_drag_position = None
        self.mapping_hover_target = None

        if target and source_side == "A":
            slot_maps = {
                slot: variable.get()
                for slot, variable in self.slot_maps.items()
            }
            try:
                updated_maps, updated_b_sources = apply_arc_drag(
                    slot_maps,
                    self.b_slot_sources,
                    source_side,
                    source,
                    target,
                )
            except ValueError as exc:
                self.status.set(str(exc))
            else:
                for slot, destination in updated_maps.items():
                    self.slot_maps[slot].set(destination)
                self.b_slot_sources = updated_b_sources
                self.on_slot_mapping_changed(source)
                self.status.set(
                    f"Armor A {source} will replace the whole Armor B {target} ARC."
                )
        elif target and source_side == "B" and source != target:
            slot_maps = {
                slot: variable.get()
                for slot, variable in self.slot_maps.items()
            }
            try:
                updated_maps, updated_b_sources = apply_arc_drag(
                    slot_maps,
                    self.b_slot_sources,
                    source_side,
                    source,
                    target,
                )
            except ValueError as exc:
                self.status.set(str(exc))
            else:
                for slot, destination in updated_maps.items():
                    self.slot_maps[slot].set(destination)
                self.b_slot_sources = updated_b_sources
                self.update_table()
                self.update_nro_fields()
                self.status.set(
                    f"Armor B {source} and Armor B {target} ARC contents were swapped."
                )
        self.draw_slot_mapping()

    def clear_slot_mapping(self, event):
        if not self.arc_a or not self.arc_b:
            return
        source = self._mapping_slot_at(
            "A",
            self.mapping_canvas.canvasx(event.x),
            self.mapping_canvas.canvasy(event.y),
        )
        if source is not None:
            self.slot_maps[source].set(KEEP_B)
            self.on_slot_mapping_changed(source)
            self.status.set(f"Armor B {source} will be kept.")

    def primary_model(self, slot_arcs, slot):
        record = slot_arcs[slot]
        models = read_arc_models(record["data"])
        return models[0] if models else None

    @staticmethod
    def read_merge_manifest(zip_path):
        try:
            with ZipFile(zip_path) as bundle:
                return json.loads(bundle.read(MERGE_MANIFEST).decode("utf-8"))
        except KeyError:
            return None

    def configure_default_mapping(self):
        self.b_slot_sources = {slot: slot for slot in SLOTS}
        for source_slot in SLOTS:
            self.slot_maps[source_slot].set(KEEP_B)

        visible_sources = [
            slot for slot in SLOTS
            if (self.primary_model(self.arc_a, slot) or {}).get("vertices", 0) > 0
        ]
        for source_slot in visible_sources:
            target_model = self.primary_model(self.arc_b, source_slot)
            if not (target_model or {}).get("vertices", 0):
                self.slot_maps[source_slot].set(source_slot)

        mapped_sources = [
            slot for slot in visible_sources
            if self.slot_maps[slot].get() != KEEP_B
        ]
        if mapped_sources:
            mapped_sources.sort(
                key=lambda slot: (
                    self.primary_model(self.arc_a, slot) or {}
                ).get("vertices", 0),
                reverse=True,
            )
            self.normal_slot.set(mapped_sources[0])

        occupied_targets = {
            var.get() for var in self.slot_maps.values() if var.get() != KEEP_B
        }
        active_candidates = [
            slot for slot in SLOTS
            if slot not in occupied_targets
            and (self.primary_model(self.arc_b, slot) or {}).get("vertices", 0) > 0
        ]
        if active_candidates:
            active_candidates.sort(
                key=lambda slot: (self.primary_model(self.arc_b, slot) or {}).get("vertices", 0),
                reverse=True,
            )
            self.active_slot.set(active_candidates[0])
        else:
            available = [slot for slot in SLOTS if slot not in occupied_targets]
            if available:
                self.active_slot.set(available[0])

    def update_table(self):
        for item in self.table.get_children():
            self.table.delete(item)
        for slot in SLOTS:
            model_a = self.primary_model(self.arc_a, slot)
            model_b = self.primary_model(self.arc_b, slot)
            size_a = len(self.arc_a[slot]["data"])
            size_b = len(self.arc_b[slot]["data"])

            path_a = model_a["path"] if model_a else "-"
            path_b = model_b["path"] if model_b else "-"
            specs_a = (
                f'{model_a["bones"]}/{model_a["vertices"]}/{model_a["indices"]}/{model_a["vertex_bytes"]}'
                if model_a else "-"
            )
            specs_b = (
                f'{model_b["bones"]}/{model_b["vertices"]}/{model_b["indices"]}/{model_b["vertex_bytes"]}'
                if model_b else "-"
            )
            item = self.table.insert(
                "", "end", iid=slot,
                values=(slot, f"{size_a:,} B", path_a, specs_a,
                        f"{size_b:,} B", path_b, specs_b,
                        self.slot_maps[slot].get()),
            )
        self.draw_slot_mapping()

    def on_slot_mapping_changed(self, source_slot):
        if source_slot in self.table.get_children():
            self.table.set(source_slot, "target", self.slot_maps[source_slot].get())
        occupied_targets = {
            var.get() for var in self.slot_maps.values() if var.get() != KEEP_B
        }
        if self.active_slot.get() in occupied_targets:
            alternatives = [
                slot for slot in SLOTS
                if slot not in occupied_targets
                and (self.primary_model(self.arc_b, slot) or {}).get("vertices", 0) > 0
            ]
            if alternatives:
                alternatives.sort(
                    key=lambda slot: (self.primary_model(self.arc_b, slot) or {}).get("vertices", 0),
                    reverse=True,
                )
                self.active_slot.set(alternatives[0])
        self.update_nro_fields()
        self.draw_slot_mapping()

    def update_nro_fields(self):
        if not self.merged_arcs:
            return
        normal_slot = self.normal_slot.get()
        active_slot = self.active_slot.get()
        normal = self.primary_model(self.merged_arcs, normal_slot)
        active = self.primary_model(self.merged_arcs, active_slot)
        for fields, model in ((self.normal_form, normal), (self.active_form, active)):
            if not model:
                for var in fields.values():
                    var.set("")
                continue
            fields["path"].set(model["path"])
            fields["bones"].set(str(model["bones"]))
            fields["vertices"].set(str(model["vertices"]))
            fields["indices"].set(str(model["indices"]))
            fields["vertex_bytes"].set(str(model["vertex_bytes"]))

    def start_merge_export(self):
        thread = threading.Thread(target=self.export_merged_armor, daemon=True)
        thread.start()

    def export_merged_armor(self):
        try:
            output_zip = Path(self.merge_output_zip.get())
            source_zips = (Path(self.zip_a.get()), Path(self.zip_b.get()))
            if not all(path.is_file() for path in source_zips):
                raise ValueError("Load both Armor A and Armor B ZIP files first.")
            if not output_zip or output_zip.suffix.lower() != ".zip":
                raise ValueError("Choose a merged armor output path ending in .zip.")
            if output_zip.resolve() in tuple(path.resolve() for path in source_zips):
                raise ValueError("Merged output must not overwrite an input ZIP.")
            if any(
                variable.get()
                for slots in self.normalize_rig_vars.values()
                for variable in slots.values()
            ):
                rig_arc = Path(self.kabuto_rig_arc.get())
                if output_zip.resolve() == rig_arc.resolve():
                    raise ValueError(
                        "Merged output must not overwrite the Kabuto rig ARC."
                    )

            targets = [
                var.get() for var in self.slot_maps.values()
                if var.get() != KEEP_B
            ]
            if len(targets) != len(set(targets)):
                raise ValueError("Each Armor B slot can receive at most one Armor A ARC.")

            identity = self.arc_b["helm"]["identity"]
            gender = identity[0] if identity else self.armor_gender.get().lower()
            code = identity[1] if identity else self.armor_code.get()
            if gender not in ("m", "f") or not re.fullmatch(r"\d{3}", code):
                raise ValueError("Set a valid target gender (m/f) and three-digit set code.")

            output_zip.parent.mkdir(parents=True, exist_ok=True)
            self.write_merged_armor_zip(output_zip, gender, code)
            self.after(0, lambda: self.on_merge_exported(output_zip))
        except Exception as exc:
            self.after(0, lambda: (
                self.status.set("Armor merge failed."),
                messagebox.showerror("Armor merge failed", str(exc)),
            ))

    def on_merge_exported(self, output_zip):
        self.merged_zip.set(str(output_zip))
        self.load_merged_zip()
        self.status.set(f"Merged armor exported: {output_zip.name}")
        messagebox.showinfo(
            "Merge complete",
            f"Merged armor ZIP:\n{output_zip}\n\n"
            "The merged set is loaded in tab 2. Choose the Normal and "
            "Valor-active slots there, then build the final plugin ZIP.",
        )

    def write_merged_armor_zip(self, output_zip, gender, code):
        slot_maps = {
            slot: variable.get()
            for slot, variable in self.slot_maps.items()
        }
        output_sources = resolve_arc_sources(slot_maps, self.b_slot_sources)
        normalize_sources = {
            (source_side, source_slot)
            for source_side, source_slot in output_sources.values()
            if self.normalize_rig_vars[source_side][source_slot].get()
        }
        reference_mod = None
        if normalize_sources:
            reference_mod = load_kabuto_body_rig(
                Path(self.kabuto_rig_arc.get())
            )
        align_whole_set = bool(self.align_whole_set.get())
        needs_alignment = bool(self.align_rig_to_b.get()) and (
            align_whole_set
            or any(side == "A" for side, _ in output_sources.values())
        )
        rebase_reference = None
        if (
            needs_alignment
            and self.align_reference_source.get() == ALIGN_REFERENCE_KABUTO_REBASE
        ):
            rig_path = Path(self.kabuto_rig_arc.get())
            try:
                rebase_reference = rig_path.read_bytes()
            except OSError as exc:
                raise ValueError(
                    f"Cannot read the Kabuto body rig ARC: {rig_path}"
                ) from exc
        align_reference = None
        align_strength = 1.0
        align_chest_offset = 0.0
        align_chest_offset_z = 0.0
        align_upper_body_z = 0.0
        if rebase_reference is None and needs_alignment:
            try:
                align_strength = float(str(self.align_strength.get()).replace(",", "."))
            except ValueError as exc:
                raise ValueError("Alignment strength must be a number from 0 to 1.") from exc
            if not 0.0 <= align_strength <= 1.0:
                raise ValueError("Alignment strength must be a number from 0 to 1.")
            try:
                align_chest_offset = float(
                    str(self.align_chest_offset.get()).replace(",", ".")
                )
            except ValueError as exc:
                raise ValueError("Chest offset must be a number.") from exc
            try:
                align_chest_offset_z = float(
                    str(self.align_chest_offset_z.get()).replace(",", ".")
                )
            except ValueError as exc:
                raise ValueError("Chest Z offset must be a number.") from exc
            try:
                align_upper_body_z = float(
                    str(self.align_upper_body_z.get()).replace(",", ".")
                )
            except ValueError as exc:
                raise ValueError("Upper body Z offset must be a number.") from exc
            reference_options = {}
            if self.align_reference_source.get() == ALIGN_REFERENCE_ARMOR_A:
                reference_arcs = [
                    self.arc_a[slot]["data"]
                    for slot in ("body", "arm", "wst", "leg", "helm")
                ]
                reference_name = "Armor A"
                reference_options = {"skinned_first": True}
            elif self.align_reference_source.get() == ALIGN_REFERENCE_ARMOR_B:
                reference_arcs = [
                    self.arc_b[slot]["data"]
                    for slot in ("body", "arm", "wst", "leg", "helm")
                ]
                reference_name = "Armor B"
            else:
                rig_path = Path(self.kabuto_rig_arc.get())
                try:
                    reference_arcs = [rig_path.read_bytes()]
                except OSError as exc:
                    raise ValueError(
                        f"Cannot read the Kabuto body rig ARC: {rig_path}"
                    ) from exc
                reference_name = "Kabuto rig"
            try:
                align_reference = reference_rig_from_arcs(
                    reference_arcs, **reference_options
                )
            except ValueError as exc:
                raise ValueError(f"{reference_name} skeleton: {exc}") from exc
            if self.align_chest_only.get():
                try:
                    align_reference = restrict_reference_rig(
                        align_reference, CHEST_ONLY_BONE_IDS
                    )
                except ValueError as exc:
                    raise ValueError(f"{reference_name} skeleton: {exc}") from exc
        output_arcs = {}
        output_models = {}
        for target_slot, (source_side, source_slot) in output_sources.items():
            source_arcs = self.arc_a if source_side == "A" else self.arc_b
            source_record = source_arcs[source_slot]
            source_model = self.primary_model(source_arcs, source_slot)
            target_model = self.primary_model(self.arc_b, target_slot)
            source_data = source_record["data"]
            if (source_side, source_slot) in normalize_sources:
                try:
                    source_data = normalize_arc_rig(source_data, reference_mod)
                except ValueError as exc:
                    raise ValueError(
                        f"Armor {source_side} {source_slot}: {exc}"
                    ) from exc
            retarget_this = source_side == "A" or align_whole_set
            if retarget_this and rebase_reference is not None:
                try:
                    source_data = rebase_arc_to_reference(
                        source_data, rebase_reference
                    )
                except ValueError as exc:
                    raise ValueError(
                        f"Armor {source_side} {source_slot}: {exc}"
                    ) from exc
            if retarget_this and align_reference is not None:
                try:
                    source_data = align_arc_rig(
                        source_data,
                        align_reference,
                        align_strength,
                        align_chest_offset,
                        align_chest_offset_z,
                        align_upper_body_z,
                    )
                except ValueError as exc:
                    raise ValueError(
                        f"Armor {source_side} {source_slot}: {exc}"
                    ) from exc
            if source_model:
                target_path = model_path_for_transfer(
                    source_model["path"],
                    target_slot,
                    target_model,
                    gender,
                    code,
                )
                output_arcs[target_slot] = rewrite_arc(
                    source_data,
                    source_model["path"],
                    target_path,
                )
            elif source_slot != target_slot:
                raise ValueError(
                    f"Armor {source_side} {source_slot} has no readable rModel "
                    f"to move into Armor B {target_slot}."
                )
            else:
                output_arcs[target_slot] = source_data
            output_models[target_slot] = (source_side, source_model)

        output_zip.parent.mkdir(parents=True, exist_ok=True)
        arc_root = f"romfs/nativeNX/arc/player/com/{gender}/{code}"
        with ZipFile(output_zip, "w", ZIP_DEFLATED) as out:
            for slot in SLOTS:
                data = output_arcs[slot]
                if slot == "helm":
                    data = ensure_helm_xfs(
                        data,
                        self.arc_b["helm"]["data"],
                        self.arc_a["helm"]["data"],
                    )
                    data = rewrite_arc(
                        data,
                        hide_hunter_head_hair=True,
                    )
                out.writestr(f"{arc_root}/{slot}.arc", data)

            normal_candidates = []
            active_candidates = []
            for target_slot, (source_side, model) in output_models.items():
                if not model or model["vertices"] <= 0:
                    continue
                if source_side == "A":
                    normal_candidates.append((model["vertices"], target_slot))
                else:
                    active_candidates.append((model["vertices"], target_slot))
            normal_candidates.sort(reverse=True)
            active_candidates.sort(reverse=True)
            manifest = {
                "version": 1,
                "gender": gender,
                "set_code": code,
                "normal_slot": normal_candidates[0][1] if normal_candidates else None,
                "active_slot": active_candidates[0][1] if active_candidates else None,
            }
            out.writestr(
                MERGE_MANIFEST,
                json.dumps(manifest, indent=2).encode("utf-8"),
            )

    def start_plugin_build(self):
        thread = threading.Thread(target=self.build_plugin_and_package, daemon=True)
        thread.start()

    def build_plugin_and_package(self):
        try:
            merged_zip = Path(self.merged_zip.get())
            output_zip = Path(self.output_zip.get())
            if not merged_zip.is_file() or not self.merged_arcs:
                raise ValueError("Load a merged armor ZIP in this tab first.")
            if not output_zip or output_zip.suffix.lower() != ".zip":
                raise ValueError("Choose a final output path ending in .zip.")
            if output_zip.resolve() == merged_zip.resolve():
                raise ValueError("Final ZIP must be different from the merged armor ZIP.")

            plugin_name = Path(self.plugin_filename.get()).name
            if not plugin_name.lower().endswith(".nro"):
                raise ValueError("Plugin filename must end with .nro.")
            if not plugin_name or plugin_name != self.plugin_filename.get():
                raise ValueError("Plugin filename must be a filename, not a path.")

            normal = self.primary_model(self.merged_arcs, self.normal_slot.get())
            active = self.primary_model(self.merged_arcs, self.active_slot.get())
            if not normal or not active:
                raise ValueError("Both selected merged slots must contain an rModel.")
            normal_spec = self.form_values(self.normal_form)
            active_spec = self.form_values(self.active_form)
            if normal_spec == active_spec:
                raise ValueError(
                    "Normal and Valor-active selections resolve to the same model. "
                    "Choose two different model resources from the merged ZIP."
                )

            identity = self.merged_arcs["helm"]["identity"]
            gender = identity[0] if identity else self.armor_gender.get().lower()
            code = identity[1] if identity else self.armor_code.get()
            if gender not in ("m", "f") or not re.fullmatch(r"\d{3}", code):
                raise ValueError("Set a valid target gender (m/f) and three-digit set code.")

            config = {
                "plugin_name": self.plugin_name.get(),
                "log_prefix": self.plugin_prefix.get(),
                "major": int(self.major.get()),
                "minor": int(self.minor.get()),
                "patch": int(self.patch.get()),
                "mode": self.nro_mode.get(),
                "hide_mode": self.nro_hide_mode.get(),
                "normal": normal_spec,
                "active": active_spec,
            }
            cc_value = self.cc.get().strip()
            self.personalization["arm_gcc"] = cc_value
            save_personalization(self.personalization)
            cc = Path(cc_value)
            if not cc.is_file():
                raise FileNotFoundError(f"ARM GCC not found: {cc}")

            output_zip.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="dual-plugin-", dir=output_zip.parent) as temp:
                temp_dir = Path(temp)
                config_path = temp_dir / "plugin.json"
                nro_path = temp_dir / plugin_name
                config_path.write_text(
                    json.dumps(config, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                subprocess.run(
                    [
                        sys.executable,
                        str(TOOLS_DIR / "dual_nro_builder.py"),
                        str(config_path),
                        "--out",
                        str(nro_path),
                        "--cc",
                        str(cc),
                    ],
                    cwd=TOOLS_DIR,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.package_final_zip(output_zip, nro_path, gender, code)

            self.after(
                0,
                lambda: (
                    self.status.set(f"Final installable ZIP created: {output_zip.name}"),
                    messagebox.showinfo(
                        "NRO build complete",
                        f"Final ZIP:\n{output_zip}\n\n"
                        f"Plugin: romfs/nativeNX/plugins/{plugin_name}",
                    ),
                ),
            )
        except Exception as exc:
            text = str(exc)
            if hasattr(exc, "stderr") and exc.stderr:
                text += "\n\n" + exc.stderr
            self.after(0, lambda: (
                self.status.set("NRO build failed."),
                messagebox.showerror("NRO build failed", text),
            ))

    def form_values(self, fields):
        return {
            "path": self._required_text(fields["path"], "Internal path"),
            "bones": int(self._required_text(fields["bones"], "Bones")),
            "vertices": int(self._required_text(fields["vertices"], "Vertices")),
            "indices": int(self._required_text(fields["indices"], "Indices")),
            "vertex_bytes": int(self._required_text(fields["vertex_bytes"], "Vertex bytes")),
        }

    @staticmethod
    def _required_text(variable, label):
        value = variable.get().strip()
        if not value:
            raise ValueError(f"{label} is required.")
        return value

    def package_final_zip(self, output_zip, output_nro, gender, code):
        if not self.merged_arcs:
            raise ValueError("No merged armor has been loaded.")
        arc_root = f"romfs/nativeNX/arc/player/com/{gender}/{code}"
        with ZipFile(output_zip, "w", ZIP_DEFLATED) as out:
            for slot in SLOTS:
                out.writestr(
                    f"{arc_root}/{slot}.arc",
                    self.merged_arcs[slot]["data"],
                )
            out.writestr(
                f"romfs/nativeNX/plugins/{output_nro.name}",
                output_nro.read_bytes(),
            )


def main():
    app = DualModelGUI()
    app.mainloop()


if __name__ == "__main__":
    main()
