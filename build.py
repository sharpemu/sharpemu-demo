#!/usr/bin/env python3
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pkg
import ps5_elf

ROOT = Path(__file__).resolve().parent
SOURCES = ["src/main.c", "src/game.c"]
STATIC_FILES = ["param.json", "icon0.png", "pic0.png"]
FLAGS = [
    "-O2",
    "-ffreestanding",
    "-fno-math-errno",
    "-funwind-tables",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-Wno-unused-command-line-argument",
    "-nostartfiles",
    "-nodefaultlibs",
]
LINK_FLAGS = [
    "-fplt",
    "-Wl,--hash-style=sysv",
    "-Wl,-z,max-page-size=0x4000",
    "-Wl,-z,common-page-size=0x4000",
]
MODULE_NAME = "SharpEmuDemo"
ORIGINAL_FILENAME = "eboot.elf"
SELF_MAGIC = b"\x4f\x15\x3d\x1d"
IMPORTS = {
    "libkernel": {
        "sceKernelAllocateMainDirectMemory": "B+vc2AO2Zrc",
        "sceKernelMapDirectMemory": "L-Q3LEjIbgA",
        "sceKernelUsleep": "1jfXLRVzisc",
        "sceKernelGetProcessTime": "4J2sUJmuHZQ",
        "sceKernelCreateEqueue": "D0OdFMjp46I",
        "sceKernelWaitEqueue": "fzyMKs9kim0",
        "sceKernelIsTrinityMode": "tU5e3f9gSiU",
    },
    "libSceVideoOut": {
        "sceVideoOutOpen": "Up36PTk687E",
        "sceVideoOutSetFlipRate": "CBiu4mCE1DA",
        "sceVideoOutAddFlipEvent": "HXzjK9yI30k",
        "sceVideoOutSubmitFlip": "U46NwOiJpys",
        "sceVideoOutSetBufferAttribute2": "PjS5uASwcV8",
        "sceVideoOutRegisterBuffers2": "rKBUtgRrtbk",
        "sceVideoOutInitializeOutputOptions": "+I4K03i3EL0",
        "sceVideoOutIsOutputSupported": "Nv8c-Kb+DUM",
        "sceVideoOutConfigureOutput": "w0hLuNarQxY",
    },
    "libSceSystemService": {"sceSystemServiceHideSplashScreen": "Vo5V8KAwCmk"},
    "libSceUserService": {
        "sceUserServiceInitialize": "j3YMu1MVNNo",
        "sceUserServiceGetInitialUser": "CdWp0oHWGr0",
    },
    "libScePad": {
        "scePadInit": "hv1luiJrqQM",
        "scePadOpen": "xk0AcarP3V4",
        "scePadReadState": "YndgXqQVV7c",
        "scePadSetLightBar": "RR4novUEENY",
    },
}


def compiler(sdk: Path) -> Path:
    if os.name == "nt":
        return sdk / "win" / "prospero-clang.cmd"
    return sdk / "bin" / "prospero-clang"


def make_fself_path(sdk: Path) -> Path:
    return sdk / "samples" / "install_app" / "make_fself.py"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the SharpEmu demo as an app folder with eboot.bin and sce_sys/.")
    parser.add_argument("output", type=Path, help="folder that receives eboot.bin and sce_sys/, outside the repository")
    parser.add_argument("--sdk", type=Path, default=os.environ.get("PS5_PAYLOAD_SDK"),
                        help="ps5-payload-sdk folder (default: $PS5_PAYLOAD_SDK)")
    parser.add_argument("--pkg", type=Path, help="also pack the app folder into this PS5 fake package")
    args = parser.parse_args()

    if args.sdk is None:
        parser.error("set PS5_PAYLOAD_SDK or pass --sdk")
    clang = compiler(args.sdk.resolve())
    if not clang.exists():
        parser.error(f"{clang} does not exist")
    make_fself = make_fself_path(args.sdk.resolve())
    if not make_fself.exists():
        print(f"{make_fself} does not exist; it writes eboot.bin as a fake SELF.", file=sys.stderr)
        return 1

    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("the output folder must be outside the repository")
    package = args.pkg.resolve() if args.pkg is not None else None
    if package is not None and (package == ROOT or ROOT in package.parents or package == output or output in package.parents):
        parser.error("the package must be outside the repository and the output folder")

    sce_sys = output / "sce_sys"
    shutil.rmtree(sce_sys, ignore_errors=True)
    sce_sys.mkdir(parents=True)
    eboot = output / "eboot.bin"
    eboot.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="sharpemu-demo-") as temporary:
        directory = Path(temporary)
        aliases = directory / "imports.h"
        aliases.write_text("\n".join(
            f'__asm__(".set {name}, \\"{nid}\\"");'
            for symbols in IMPORTS.values() for name, nid in symbols.items()
        ), encoding="ascii")
        libraries = []
        for module, symbols in IMPORTS.items():
            assembly = directory / f"{module}.S"
            assembly.write_text(".text\n" + "\n".join(
                f'.global "{nid}"\n.type "{nid}", @function\n"{nid}":\n    ret'
                for nid in symbols.values()
            ) + '\n.section .note.GNU-stack,"",@progbits\n', encoding="ascii")
            library = directory / f"{module}.so"
            # The Windows SDK linker forces PIE, which is incompatible with shared stubs.
            result = subprocess.run([
                str(clang), *FLAGS, "--target=x86_64-unknown-freebsd", "-fuse-ld=lld", "-shared",
                f"-Wl,-soname,{module}.prx", str(assembly), "-o", str(library),
            ])
            if result.returncode != 0:
                return result.returncode
            libraries.append(str(library))

        linked = directory / "eboot.linked"
        command = [str(clang), *FLAGS, *LINK_FLAGS, "-include", str(aliases), "-o", str(linked),
                   *(str(ROOT / source) for source in SOURCES), *libraries]
        result = subprocess.run(command)
        if result.returncode != 0:
            return result.returncode

        data = linked.read_bytes()
        if len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01" or int.from_bytes(data[18:20], "little") != 62:
            print("Compiler output is not a little-endian x86-64 ELF64 executable.", file=sys.stderr)
            return 1
        try:
            converted = ps5_elf.convert(data, IMPORTS, MODULE_NAME, ORIGINAL_FILENAME)
        except ValueError as error:
            print(f"Cannot write a PS5 executable: {error}", file=sys.stderr)
            return 1
        problems = ps5_elf.verify(converted)
        for problem in problems:
            print(f"PS5 executable check failed: {problem}", file=sys.stderr)
        if problems:
            return 1

        elf = directory / ORIGINAL_FILENAME
        elf.write_bytes(converted)
        result = subprocess.run([sys.executable, str(make_fself), "--ptype", "fake", str(elf), str(eboot)])
        if result.returncode != 0:
            eboot.unlink(missing_ok=True)
            return result.returncode
        phnum = int.from_bytes(converted[56:58], "little")
        headers = converted[:ps5_elf.ELF_HEADER_SIZE + phnum * ps5_elf.PHDR_SIZE]
        written = eboot.read_bytes() if eboot.exists() else b""
        if not written.startswith(SELF_MAGIC) or headers not in written:
            print("make_fself.py did not write a fake SELF around the PS5 executable.", file=sys.stderr)
            eboot.unlink(missing_ok=True)
            return 1

    for name in STATIC_FILES:
        shutil.copy2(ROOT / "static" / name, sce_sys / name)

    print(f"{eboot}")
    print(f"{sce_sys}")
    if package is not None:
        files = [("eboot.bin", eboot.read_bytes())]
        files += [(f"sce_sys/{name}", (sce_sys / name).read_bytes()) for name in STATIC_FILES]
        pkg.write_package(package, files)
        print(f"{package}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
