import contextlib
import io
import json
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build
import elf_fixture
import pkg
import ps5_elf

SELF_PREFIX = 32


def read_dirents(data):
    entries = []
    position = 0
    while position + 16 <= len(data):
        inode, kind, length, size = struct.unpack_from("<IIII", data, position)
        if size == 0:
            position = (position // pkg.PFS_BLOCK + 1) * pkg.PFS_BLOCK
            continue
        entries.append((data[position + 16:position + 16 + length].decode("utf-8"), kind, inode))
        position += size
    return entries


def read_outer_pfs(pfs):
    assert struct.unpack_from("<QQ", pfs, 0) == (pkg.PFS_VERSION, pkg.PFS_MAGIC)
    assert struct.unpack_from("<H", pfs, 0x1C)[0] == pkg.OUTER_PLAIN_MODE
    assert pfs[0x370:0x380] == pkg.PLAIN_SEED
    block = struct.unpack_from("<I", pfs, 0x20)[0]

    def read_inode(index):
        at = block + index * pkg.INODE_SIZE
        size = struct.unpack_from("<Q", pfs, at + 8)[0]
        pointers = struct.unpack_from("<17I", pfs, at + pkg.INODE_POINTERS)
        count = (size + block - 1) // block
        blocks = list(pointers[:pkg.DIRECT_POINTERS])
        if count > pkg.DIRECT_POINTERS:
            blocks += struct.unpack_from(f"<{count - pkg.DIRECT_POINTERS}I", pfs, pointers[pkg.DIRECT_POINTERS] * block)
        return b"".join(pfs[number * block:(number + 1) * block] for number in blocks[:count])[:size]

    return {name: read_inode(inode) for name, kind, inode in read_dirents(read_inode(0)) if kind == pkg.DIRENT_FILE}


def read_inner_image(image, layout):
    header0, header1 = struct.unpack_from("<QQ", layout, 0)
    outer_blocks = header1 & 0xFFFFFF
    at = 16 + outer_blocks * 8
    offsets = [(int.from_bytes(layout[at + i * 6:at + i * 6 + 5], "little"), layout[at + i * 6 + 5])
               for i in range((header0 & 0xFFFFFF) + 1)]
    mount = max(offset for offset, kind in offsets if kind == pkg.NAPS_MOUNT)
    metadata_base = max(offset for offset, kind in offsets if kind == 0)
    assert outer_blocks * pkg.NAPS_OUTER_BLOCK >= len(image) == mount

    records = (header1 >> 24) + 2
    marks = [struct.unpack_from("<Q", layout, len(layout) - records * 9 + i * 9)[0] & 0x3FFFF for i in range(records)]
    lengths = [(after - before) % pkg.NAPS_BLOCK or pkg.NAPS_BLOCK for before, after in zip(marks, marks[1:])]
    assert sum(lengths) == mount and len(lengths) == header0 >> 32

    assert struct.unpack_from("<QQ", image, metadata_base) == (pkg.PFS_VERSION, pkg.PFS_MAGIC)
    block = struct.unpack_from("<I", image, metadata_base + 0x20)[0]
    assert struct.unpack_from("<Q", image, metadata_base + 0x38)[0] * block == mount
    per_block = block // pkg.INODE_SIZE

    def read_inode(index):
        at = metadata_base + block + index // per_block * block + index % per_block * pkg.INODE_SIZE
        size, = struct.unpack_from("<Q", image, at + 8)
        logical, = struct.unpack_from("<Q", image, at + 0x60)
        return image[logical:logical + size]

    files = {}

    def walk(index, prefix):
        for name, kind, child in read_dirents(read_inode(index)):
            if kind == pkg.DIRENT_DIRECTORY:
                walk(child, f"{prefix}{name}/")
            elif kind == pkg.DIRENT_FILE:
                files[prefix + name] = read_inode(child)

    root = {name: child for name, kind, child in read_dirents(read_inode(0))}
    walk(root["uroot"], "")
    return files


def read_package(data):
    assert data[:4] == pkg.FIH_MAGIC and data[5] == 0
    pfs_offset, pfs_size, superblock = struct.unpack_from("<QQQ", data, 0x10)
    assert superblock == pfs_offset
    cnt = data[struct.unpack_from("<Q", data, 0x58)[0]:]
    assert cnt[:4] == pkg.CNT_MAGIC
    entries = {}
    for index in range(struct.unpack_from(">I", cnt, 0x10)[0]):
        entry_id, _, _, _, offset, size = struct.unpack_from(">IIIIII", cnt, pkg.CNT_HEADER_SIZE + index * pkg.CNT_ENTRY_SIZE)
        entries[entry_id] = cnt[offset:offset + size]
    outer = read_outer_pfs(data[pfs_offset:pfs_offset + pfs_size])
    files = read_inner_image(outer["pfs_image.dat"], outer["naps_pkg_layout.dat"])
    return cnt[0x40:0x40 + pkg.CNT_CONTENT_ID_SIZE].decode("ascii"), entries, files


def fake_sdk(root, with_make_fself=True):
    sdk = root / "sdk"
    clang = build.compiler(sdk)
    clang.parent.mkdir(parents=True)
    clang.touch()
    if with_make_fself:
        script = build.make_fself_path(sdk)
        script.parent.mkdir(parents=True)
        script.touch()
    return sdk


def fake_toolchain(test, linked):
    def run(command):
        if str(command[1]).endswith("make_fself.py"):
            test.assertEqual(command[2:4], ["--ptype", "fake"])
            Path(command[5]).write_bytes(build.SELF_MAGIC + bytes(SELF_PREFIX - 4) + Path(command[4]).read_bytes())
            return subprocess.CompletedProcess(command, 0)
        if "-shared" in command:
            assembly = next(Path(argument) for argument in command if argument.endswith(".S"))
            text = assembly.read_text(encoding="ascii")
            for nid in build.IMPORTS[assembly.stem].values():
                test.assertIn(f'.global "{nid}"', text)
            test.assertIn(f"-Wl,-soname,{assembly.stem}.prx", command)
            Path(command[command.index("-o") + 1]).write_bytes(b"stub")
        else:
            aliases = Path(command[command.index("-include") + 1]).read_text(encoding="ascii")
            for symbols in build.IMPORTS.values():
                for name, nid in symbols.items():
                    test.assertIn(f'.set {name}, \\"{nid}\\"', aliases)
            test.assertEqual(sum(argument.endswith(".so") for argument in command), len(build.IMPORTS))
            for flag in build.LINK_FLAGS:
                test.assertIn(flag, command)
            Path(command[command.index("-o") + 1]).write_bytes(linked)
        return subprocess.CompletedProcess(command, 0)

    return run


class BuildTests(unittest.TestCase):
    def test_ps5_header_and_invalid_compiler_outputs(self):
        valid = elf_fixture.build_input(imports=build.IMPORTS)
        fixtures = [
            (valid, 0),
            (valid[:63], 1),
            (b"SELF" + valid[4:], 1),
            (valid[:4] + b"\x01" + valid[5:], 1),
            (valid[:5] + b"\x02" + valid[6:], 1),
            (valid[:18] + b"\xb7\x00" + valid[20:], 1),
        ]
        for linked, expected_result in fixtures:
            with self.subTest(header=linked[:20]), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                sdk = fake_sdk(root)
                output = root / "app"
                with patch("sys.argv", ["build.py", str(output), "--sdk", str(sdk)]), \
                        patch("build.subprocess.run", side_effect=fake_toolchain(self, linked)), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), expected_result)

                eboot = output / "eboot.bin"
                self.assertEqual(eboot.exists(), expected_result == 0)
                if expected_result == 0:
                    data = eboot.read_bytes()
                    self.assertTrue(data.startswith(build.SELF_MAGIC))
                    embedded = data[SELF_PREFIX:]
                    self.assertEqual(ps5_elf.verify(embedded), [])
                    self.assertEqual(elf_fixture.Image(embedded).type, 0xFE10)
                for name in build.STATIC_FILES:
                    self.assertEqual((output / "sce_sys" / name).exists(), expected_result == 0)
                    if expected_result == 0:
                        self.assertEqual((output / "sce_sys" / name).read_bytes(), (build.ROOT / "static" / name).read_bytes())
                if expected_result == 0:
                    self.assertEqual({file.name for file in (output / "sce_sys").iterdir()},
                                     {"param.json", "icon0.png", "pic0.png"})

    def test_missing_make_fself_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sdk = fake_sdk(root, with_make_fself=False)
            errors = io.StringIO()
            with patch("sys.argv", ["build.py", str(root / "app"), "--sdk", str(sdk)]), \
                    patch("build.subprocess.run") as run, contextlib.redirect_stderr(errors):
                self.assertEqual(build.main(), 1)
            run.assert_not_called()
            self.assertIn(str(build.make_fself_path(sdk.resolve())), errors.getvalue())

    def test_link_failure_is_returned(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sdk = fake_sdk(root)
            output = root / "app"
            with patch("sys.argv", ["build.py", str(output), "--sdk", str(sdk)]), \
                    patch("build.subprocess.run", side_effect=[subprocess.CompletedProcess([], 7)]) as run:
                self.assertEqual(build.main(), 7)
                self.assertEqual(run.call_count, 1)
                self.assertFalse((output / "eboot.bin").exists())

    def test_package_round_trip(self):
        content_id = "IV0000-TEST00001_00-ROUNDTRIP0000000"
        files = {
            "eboot.bin": bytes((index * 31 + (index >> 8)) & 0xFF for index in range(0xD0123)),
            "sce_sys/param.json": json.dumps({"contentId": content_id}).encode("utf-8"),
            "sce_sys/icon0.png": b"icon",
            "sce_sys/pic0.png": bytes(range(16)),
            "sce_sys/about/empty.dat": b"",
        }
        read_id, entries, read_files = read_package(pkg.build_package(list(files.items())))
        self.assertEqual(read_id, content_id)
        self.assertEqual(read_files, files)
        for name, entry_id in pkg.CNT_SCE_SYS_ENTRIES.items():
            self.assertEqual(entries[entry_id], files[f"sce_sys/{name}"])

    def test_package_needs_a_content_id(self):
        files = [("eboot.bin", b"elf"), ("sce_sys/param.json", b"{}"), ("sce_sys/icon0.png", b""), ("sce_sys/pic0.png", b"")]
        with self.assertRaises(ValueError):
            pkg.build_package(files)

    def test_build_writes_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sdk = fake_sdk(root)
            output = root / "app"
            package = root / "sharpemu-demo.pkg"

            for rejected in (output / "demo.pkg", build.ROOT / "demo.pkg"):
                with self.subTest(package=rejected), \
                        patch("sys.argv", ["build.py", str(output), "--sdk", str(sdk), "--pkg", str(rejected)]), \
                        contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    build.main()

            linked = elf_fixture.build_input(imports=build.IMPORTS)
            with patch("sys.argv", ["build.py", str(output), "--sdk", str(sdk), "--pkg", str(package)]), \
                    patch("build.subprocess.run", side_effect=fake_toolchain(self, linked)), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(build.main(), 0)

            param = (build.ROOT / "static" / "param.json").read_bytes()
            content_id, _, files = read_package(package.read_bytes())
            self.assertEqual(content_id, json.loads(param)["contentId"])
            self.assertEqual(files["eboot.bin"], (output / "eboot.bin").read_bytes())
            for name in build.STATIC_FILES:
                self.assertEqual(files[f"sce_sys/{name}"], (build.ROOT / "static" / name).read_bytes())

    def test_param_marks_ps5_pro_support(self):
        param = json.loads((build.ROOT / "static" / "param.json").read_text(encoding="utf-8"))
        self.assertTrue(param["attribute3"] & 0x00400000)


if __name__ == "__main__":
    unittest.main()
