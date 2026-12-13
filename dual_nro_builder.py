#!/usr/bin/env python3
"""Generate a custom dual-form Forge NRO from the Unicorn template."""

import argparse
import json
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from dual_nro_template import UNICORN_TEMPLATE

SOURCE_DIR = Path(__file__).resolve().parent
NRO_WRAPPER = SOURCE_DIR / "template" / "nro.py"
START_FILE = SOURCE_DIR / "template" / "start.S"
LINKER_FILE = SOURCE_DIR / "template" / "plugin.ld"


def c_string(value):
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def make_source(config):
    source = UNICORN_TEMPLATE

    source = source.replace(
        'const char name[] = "Unicorn Gundam - Valor";',
        f'const char name[] = {c_string(config["plugin_name"])};',
    )
    source = source.replace(
        "p->major=1; p->minor=5; p->patch=1;",
        (
            f'p->major={int(config.get("major", 1))}; '
            f'p->minor={int(config.get("minor", 0))}; '
            f'p->patch={int(config.get("patch", 0))};'
        ),
    )

    normal = config["normal"]
    active = config["active"]
    hide_mode = str(config.get("hide_mode", "alpha")).lower()
    if hide_mode not in ("alpha", "zero_geometry"):
        raise ValueError("hide_mode must be alpha or zero_geometry")
    source = source.replace(
        "static const bool zero_geometry_mode = false;",
        f"static const bool zero_geometry_mode = {str(hide_mode == 'zero_geometry').lower()};",
    )

    normal_block = (
        "static const FormSpec normal_form = {\n"
        f"    {c_string(normal['path'])},\n"
        f"    {int(normal['bones'])}, {int(normal['vertices'])}, "
        f"{int(normal['indices'])}, {int(normal['vertex_bytes'])}\n"
        "};"
    )
    active_block = (
        "static const FormSpec active_form = {\n"
        f"    {c_string(active['path'])},\n"
        f"    {int(active['bones'])}, {int(active['vertices'])}, "
        f"{int(active['indices'])}, {int(active['vertex_bytes'])}\n"
        "};"
    )
    old_normal = (
        'static const FormSpec normal_form = {\n'
        '    "player\\\\mod\\\\m\\\\pl002\\\\m_helm002",\n'
        '    19, 91332, 322254, 2557296\n'
        '};'
    )
    old_active = (
        'static const FormSpec active_form = {\n'
        '    "player\\\\mod\\\\m\\\\pl002\\\\m_body002",\n'
        '    19, 91332, 322254, 2557296\n'
        '};'
    )
    if old_normal not in source or old_active not in source:
        raise ValueError("Could not locate model specifications in the NRO template.")
    source = source.replace(old_normal, normal_block)
    source = source.replace(old_active, active_block)

    mode = str(config.get("mode", "valor")).lower()
    if mode == "always_active":
        source = source.replace("bool next=valor && paired;", "bool next=paired;")
    elif mode == "always_normal":
        source = source.replace("bool next=valor && paired;", "bool next=false;")
    elif mode == "valor":
        pass
    else:
        raise ValueError("mode must be valor, always_active, or always_normal")

    prefix = str(config.get("log_prefix", "dual"))
    source = source.replace('["unicorn"]', f'[{prefix}]')
    source = source.replace("[unicorn]", f"[{prefix}]")
    return source


def load_nro_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("dual_nro_wrapper", NRO_WRAPPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(config_path, out, cc):
    config = json.loads(config_path.read_text(encoding="utf-8"))
    cc = Path(cc)
    if not cc.is_file():
        raise FileNotFoundError(cc)
    out = out.resolve()
    if out.suffix.lower() != ".nro":
        raise ValueError("--out must end with .nro")
    out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="dual-nro-", dir=out.parent) as folder:
        stage = Path(folder)
        (stage / "dual.c").write_text(make_source(config), encoding="utf-8")
        shutil.copyfile(START_FILE, stage / "start.S")
        shutil.copyfile(LINKER_FILE, stage / "plugin.ld")

        subprocess.run([
            str(cc),
            "-std=c11", "-march=armv7ve", "-marm", "-mfpu=neon",
            "-mfloat-abi=softfp", "-O2", "-fPIC", "-ffreestanding",
            "-fno-stack-protector", "-fno-unwind-tables",
            "-fno-asynchronous-unwind-tables", "-fvisibility=hidden",
            "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-nostdlib",
            "-shared", "-Wl,-T,plugin.ld",
            "-Wl,--build-id=none,--hash-style=sysv,-z,noexecstack",
            "dual.c", "start.S", "-o", "dual.elf",
        ], cwd=stage, check=True)

        wrapper = load_nro_module()
        nro = wrapper.to_nro((stage / "dual.elf").read_bytes())
        out.write_bytes(nro)
    print(f"{out}\n{len(nro)} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--cc",
        type=Path,
        default=Path(r"D:\devkitPro\devkitARM\bin\arm-none-eabi-gcc.exe"),
    )
    args = parser.parse_args()
    build(args.config.resolve(), args.out, args.cc)


if __name__ == "__main__":
    main()
