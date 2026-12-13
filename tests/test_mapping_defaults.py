import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from dual_model_gui import (
    DualModelGUI,
    KEEP_B,
    MERGE_MANIFEST,
    SLOTS,
    apply_arc_drag,
    model_path_for_transfer,
    resolve_arc_sources,
)


class FakeVariable:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeCanvas:
    @staticmethod
    def canvasx(value):
        return value

    @staticmethod
    def canvasy(value):
        return value


class FakeGUI:
    configure_default_mapping = DualModelGUI.configure_default_mapping
    start_slot_drag = DualModelGUI.start_slot_drag
    finish_slot_drag = DualModelGUI.finish_slot_drag
    _mapping_slot_at = DualModelGUI._mapping_slot_at

    def __init__(self, arc_a, arc_b):
        self.arc_a = arc_a
        self.arc_b = arc_b
        self.slot_maps = {slot: FakeVariable(KEEP_B) for slot in SLOTS}
        self.b_slot_sources = {slot: slot for slot in SLOTS}
        self.normal_slot = FakeVariable("helm")
        self.active_slot = FakeVariable("helm")
        self.status = FakeVariable("")
        self.mapping_canvas = FakeCanvas()
        self.mapping_box_rects = {
            "A": {},
            "B": {
                "helm": (20, 0, 40, 20),
                "body": (20, 25, 40, 45),
            },
        }

    def draw_slot_mapping(self):
        pass

    def update_table(self):
        pass

    def update_nro_fields(self):
        pass

    @staticmethod
    def primary_model(slot_arcs, slot):
        return slot_arcs.get(slot)


class FakeExportGUI:
    write_merged_armor_zip = DualModelGUI.write_merged_armor_zip

    def __init__(self):
        self.arc_a = {}
        self.arc_b = {}
        self.slot_maps = {slot: FakeVariable(KEEP_B) for slot in SLOTS}
        self.normalize_rig_vars = {
            side: {slot: FakeVariable(False) for slot in SLOTS}
            for side in ("A", "B")
        }
        self.kabuto_rig_arc = FakeVariable("unused.arc")
        self.align_rig_to_b = FakeVariable(False)
        self.b_slot_sources = {slot: slot for slot in SLOTS}
        for slot in SLOTS:
            path = rf"player\mod\m\pl002\m_{slot}002"
            self.arc_a[slot] = {
                "data": f"A:{slot}".encode(),
                "model": {"path": path, "vertices": 50},
            }
            self.arc_b[slot] = {
                "data": f"B:{slot}".encode(),
                "model": {
                    "path": path,
                    "vertices": (SLOTS.index(slot) + 1) * 100,
                },
            }

    @staticmethod
    def primary_model(slot_arcs, slot):
        return slot_arcs[slot]["model"]


class MappingDefaultTests(unittest.TestCase):
    def test_cross_slot_transfer_uses_destination_slot_in_model_path(self):
        path = model_path_for_transfer(
            r"player\mod\m\pl001\m_helm001",
            "body",
            {"path": r"player\mod\m\pl002\m_body002"},
            "m",
            "002",
        )

        self.assertEqual(path, r"player\mod\m\pl002\m_body002")

    def test_same_slot_transfer_uses_destination_model_path(self):
        path = model_path_for_transfer(
            r"player\mod\m\pl001\m_body001",
            "body",
            {"path": r"player\mod\m\pl002\m_body002"},
            "m",
            "002",
        )

        self.assertEqual(path, r"player\mod\m\pl002\m_body002")

    def test_body_arc_is_not_automatically_mapped_into_empty_helm_slot(self):
        arc_a = {slot: None for slot in SLOTS}
        arc_b = {slot: None for slot in SLOTS}
        arc_a["body"] = {"vertices": 13098}
        arc_b["body"] = {"vertices": 29175}

        gui = FakeGUI(arc_a, arc_b)
        gui.configure_default_mapping()

        self.assertEqual(gui.slot_maps["body"].get(), KEEP_B)
        self.assertTrue(
            all(target.get() == KEEP_B for target in gui.slot_maps.values())
        )

    def test_empty_matching_body_slot_receives_body_arc(self):
        arc_a = {slot: None for slot in SLOTS}
        arc_b = {slot: None for slot in SLOTS}
        arc_a["body"] = {"vertices": 13098}

        gui = FakeGUI(arc_a, arc_b)
        gui.configure_default_mapping()

        self.assertEqual(gui.slot_maps["body"].get(), "body")
        self.assertTrue(
            all(
                gui.slot_maps[slot].get() == KEEP_B
                for slot in SLOTS
                if slot != "body"
            )
        )

    def test_dragging_between_armor_b_slots_swaps_whole_arc_sources(self):
        maps = {slot: KEEP_B for slot in SLOTS}
        b_sources = {slot: slot for slot in SLOTS}

        updated_maps, updated_sources = apply_arc_drag(
            maps,
            b_sources,
            "B",
            "helm",
            "body",
        )

        self.assertEqual(updated_maps, maps)
        self.assertEqual(updated_sources["helm"], "body")
        self.assertEqual(updated_sources["body"], "helm")
        self.assertEqual(set(updated_sources.values()), set(SLOTS))

    def test_b_to_b_drag_handler_applies_the_swap(self):
        gui = FakeGUI(
            {slot: {} for slot in SLOTS},
            {slot: {} for slot in SLOTS},
        )
        gui.start_slot_drag(type("Event", (), {"x": 25, "y": 5})())

        self.assertEqual(gui.mapping_drag_side, "B")
        self.assertEqual(gui.mapping_drag_source, "helm")

        gui.finish_slot_drag(type("Event", (), {"x": 25, "y": 30})())

        self.assertEqual(gui.b_slot_sources["helm"], "body")
        self.assertEqual(gui.b_slot_sources["body"], "helm")
        self.assertIn("swapped", gui.status.get())

    def test_armor_b_swap_rejects_slots_already_assigned_from_armor_a(self):
        maps = {slot: KEEP_B for slot in SLOTS}
        maps["arm"] = "body"
        b_sources = {slot: slot for slot in SLOTS}

        with self.assertRaisesRegex(ValueError, "Clear the Armor A mapping"):
            apply_arc_drag(maps, b_sources, "B", "helm", "body")

    def test_armor_a_drop_rejects_a_slot_already_changed_by_b_swap(self):
        maps = {slot: KEEP_B for slot in SLOTS}
        b_sources = {slot: slot for slot in SLOTS}
        b_sources["helm"], b_sources["body"] = "body", "helm"

        with self.assertRaisesRegex(ValueError, "already part of a B-to-B swap"):
            apply_arc_drag(maps, b_sources, "A", "leg", "helm")

    def test_resolved_outputs_keep_b_swap_and_armor_a_replacement_distinct(self):
        maps = {slot: KEEP_B for slot in SLOTS}
        maps["leg"] = "arm"
        b_sources = {slot: slot for slot in SLOTS}
        b_sources["helm"], b_sources["body"] = "body", "helm"

        outputs = resolve_arc_sources(maps, b_sources)

        self.assertEqual(outputs["helm"], ("B", "body"))
        self.assertEqual(outputs["body"], ("B", "helm"))
        self.assertEqual(outputs["arm"], ("A", "leg"))
        self.assertEqual(outputs["leg"], ("B", "leg"))

    def test_export_overwrites_whole_slots_from_b_swap_and_a_transfer(self):
        gui = FakeExportGUI()
        gui.b_slot_sources["helm"], gui.b_slot_sources["body"] = "body", "helm"
        gui.slot_maps["leg"].set("arm")

        def fake_rewrite(
            data,
            source_path=None,
            target_path=None,
            hide_hunter_head_hair=False,
        ):
            if hide_hunter_head_hair:
                return data
            if source_path and target_path:
                return data + b"->" + target_path.encode("ascii")
            return data

        def keep_helm_xfs(data, *references):
            if len(references) != 2:
                raise AssertionError("expected Armor A and Armor B helm references")
            return data

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "merged.zip"
            with patch("dual_model_gui.rewrite_arc", side_effect=fake_rewrite):
                with patch("dual_model_gui.ensure_helm_xfs", side_effect=keep_helm_xfs):
                    gui.write_merged_armor_zip(output, "m", "002")

            with ZipFile(output) as archive:
                root = "romfs/nativeNX/arc/player/com/m/002"
                self.assertEqual(
                    archive.read(f"{root}/helm.arc"),
                    b"B:body->player\\mod\\m\\pl002\\m_helm002",
                )
                self.assertEqual(
                    archive.read(f"{root}/body.arc"),
                    b"B:helm->player\\mod\\m\\pl002\\m_body002",
                )
                self.assertEqual(
                    archive.read(f"{root}/arm.arc"),
                    b"A:leg->player\\mod\\m\\pl002\\m_arm002",
                )
                manifest = json.loads(archive.read(MERGE_MANIFEST))
                self.assertEqual(manifest["normal_slot"], "arm")
                self.assertEqual(manifest["active_slot"], "leg")

    def test_export_normalizes_the_selected_source_arc_before_transfer(self):
        gui = FakeExportGUI()
        gui.slot_maps["helm"].set("body")
        gui.normalize_rig_vars["A"]["helm"].set(True)

        def fake_rewrite(
            data,
            source_path=None,
            target_path=None,
            hide_hunter_head_hair=False,
        ):
            if hide_hunter_head_hair:
                return data
            if source_path and target_path:
                return data + b"->" + target_path.encode("ascii")
            return data

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "merged.zip"
            with patch("dual_model_gui.load_kabuto_body_rig", return_value=b"rig"):
                with patch(
                    "dual_model_gui.normalize_arc_rig",
                    return_value=b"A:helm:normalized",
                ) as normalize:
                    with patch("dual_model_gui.rewrite_arc", side_effect=fake_rewrite):
                        with patch(
                            "dual_model_gui.ensure_helm_xfs",
                            return_value=b"B:helm",
                        ):
                            gui.write_merged_armor_zip(output, "m", "002")

            normalize.assert_called_once_with(b"A:helm", b"rig")
            with ZipFile(output) as archive:
                self.assertEqual(
                    archive.read(
                        "romfs/nativeNX/arc/player/com/m/002/body.arc"
                    ),
                    b"A:helm:normalized->player\\mod\\m\\pl002\\m_body002",
                )


    def test_export_aligns_moved_armor_a_skeleton_to_armor_b(self):
        gui = FakeExportGUI()
        gui.align_rig_to_b.set(True)
        gui.slot_maps["helm"].set("body")

        def fake_rewrite(
            data,
            source_path=None,
            target_path=None,
            hide_hunter_head_hair=False,
        ):
            if source_path and target_path:
                return data + b"->" + target_path.encode("ascii")
            return data

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "merged.zip"
            with patch(
                "dual_model_gui.reference_rig_from_arcs",
                return_value={2: (0.0, 24.0, 0.0)},
            ) as reference:
                with patch(
                    "dual_model_gui.align_arc_rig",
                    return_value=b"A:helm:aligned",
                ) as align:
                    with patch("dual_model_gui.rewrite_arc", side_effect=fake_rewrite):
                        with patch(
                            "dual_model_gui.ensure_helm_xfs",
                            return_value=b"B:helm",
                        ):
                            gui.write_merged_armor_zip(output, "m", "002")

            reference.assert_called_once_with([
                b"B:body", b"B:arm", b"B:wst", b"B:leg", b"B:helm",
            ])
            align.assert_called_once_with(b"A:helm", {2: (0.0, 24.0, 0.0)})
            with ZipFile(output) as archive:
                self.assertEqual(
                    archive.read(
                        "romfs/nativeNX/arc/player/com/m/002/body.arc"
                    ),
                    b"A:helm:aligned->player\\mod\\m\\pl002\\m_body002",
                )

    def test_export_skips_alignment_when_disabled_or_nothing_moves_from_a(self):
        for enabled, moved in ((False, True), (True, False)):
            with self.subTest(enabled=enabled, moved=moved):
                gui = FakeExportGUI()
                gui.align_rig_to_b.set(enabled)
                if moved:
                    gui.slot_maps["helm"].set("body")
                with tempfile.TemporaryDirectory() as directory:
                    output = Path(directory) / "merged.zip"
                    with patch("dual_model_gui.reference_rig_from_arcs") as reference:
                        with patch("dual_model_gui.align_arc_rig") as align:
                            with patch(
                                "dual_model_gui.rewrite_arc",
                                side_effect=lambda data, *a, **k: data,
                            ):
                                with patch(
                                    "dual_model_gui.ensure_helm_xfs",
                                    return_value=b"B:helm",
                                ):
                                    gui.write_merged_armor_zip(output, "m", "002")
                    reference.assert_not_called()
                    align.assert_not_called()


if __name__ == "__main__":
    unittest.main()
