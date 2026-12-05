import struct
import unittest
from collections import Counter

import elf_fixture
import ps5_elf
from elf_fixture import IMPORTS, Image, build_input, elf_hash

MODULE_NAME = "SharpEmuDemo"
ORIGINAL_FILENAME = "eboot.elf"
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-"


def convert(data, imports=IMPORTS):
    return ps5_elf.convert(data, imports, MODULE_NAME, ORIGINAL_FILENAME)


def decode_id(text):
    value = 0
    for character in text:
        value = value * 64 + ALPHABET.index(character)
    return value


def section(data, name):
    shoff, = struct.unpack_from("<Q", data, 40)
    shnum, shstrndx = struct.unpack_from("<HH", data, 60)
    names = struct.unpack_from("<IIQQQQ", data, shoff + shstrndx * 64)
    for index in range(shnum):
        sh_name, _, _, addr, offset, size = struct.unpack_from("<IIQQQQ", data, shoff + index * 64)
        start = names[4] + sh_name
        if data[start:data.index(b"\0", start)].decode() == name:
            return addr, size
    return None


class EncodeIdTests(unittest.TestCase):
    def test_uses_one_two_or_three_characters(self):
        self.assertEqual(ps5_elf.encode_id(0), "A")
        self.assertEqual(ps5_elf.encode_id(19), "T")
        self.assertEqual(ps5_elf.encode_id(63), "-")
        self.assertEqual(ps5_elf.encode_id(64), "BA")
        self.assertEqual(ps5_elf.encode_id(0xFFF), "--")
        self.assertEqual(ps5_elf.encode_id(0x1000), "BAA")


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.source = build_input()
        self.output = convert(self.source)
        self.image = Image(self.output)

    def test_output_passes_verify_and_retail_header(self):
        self.assertEqual(ps5_elf.verify(self.output), [])
        self.assertEqual(self.image.type, 0xFE10)
        self.assertEqual(self.image.ident[7], 9)
        self.assertEqual(self.image.ident[8], 2)
        self.assertEqual(self.image.shnum, 0)
        self.assertEqual(self.image.shentsize, 64)
        self.assertEqual(self.image.entry, Image(self.source).entry)

    def test_segments_keep_vaddrs_and_bytes(self):
        source = Image(self.source)
        loads = self.image.loads
        for _, flags, offset, vaddr, _, filesz, memsz, _ in source.loads:
            self.assertEqual(self.image.read(vaddr, filesz), self.source[offset:offset + filesz])
        code = next(p for p in loads if p[3] == 0)
        self.assertEqual(code[1], 1)
        last = loads[-1]
        self.assertEqual(last[1], 0)
        self.assertEqual(last[3] % 0x4000, 0)
        self.assertTrue(all(last[3] >= p[3] + p[6] for p in loads[:-1]))
        dynamic = next(p for p in self.image.phdrs if p[0] == 2)
        self.assertTrue(last[3] <= dynamic[3] and dynamic[3] + dynamic[5] <= last[3] + last[5])
        procparam = next(p for p in self.image.phdrs if p[0] == 0x61000001)
        self.assertEqual((procparam[3], procparam[5]), section(self.source, ".process_param"))
        self.assertEqual(self.image.read(procparam[3], procparam[5]), elf_fixture.PROCPARAM)
        for _, _, offset, vaddr, _, _, _, align in loads:
            self.assertEqual(offset % 0x4000, vaddr % 0x4000)
            self.assertEqual(align, 0x4000)

    def test_imports_resolve_through_module_and_library_tags(self):
        libraries = {value >> 48: (self.image.string(value & 0xFFFFFFFF), (value >> 32) & 0xFFFF)
                     for value in self.image.values(0x61000049)}
        modules = {value >> 48: (self.image.string(value & 0xFFFFFFFF), (value >> 40) & 0xFF, (value >> 32) & 0xFF)
                   for value in self.image.values(0x61000045)}
        self.assertEqual(sorted(libraries), list(range(len(IMPORTS))))
        self.assertEqual(sorted(modules), list(range(1, len(IMPORTS) + 1)))
        self.assertEqual([self.image.string(value) for value in self.image.values(1)], [f"{m}.prx" for m in IMPORTS])
        self.assertEqual(sorted(self.image.values(0x61000019)), [(index << 48) | 9 for index in range(len(IMPORTS))])
        info = self.image.value(0x61000043)
        self.assertEqual((self.image.string(info & 0xFFFFFFFF), info >> 48, (info >> 40) & 0xFF, (info >> 32) & 0xFF),
                         (MODULE_NAME, 0, 1, 1))
        self.assertEqual(self.image.value(0x61000011), 0)
        self.assertEqual(self.image.string(self.image.value(0x61000041)), ORIGINAL_FILENAME)
        owners = {nid: module for module, symbols in IMPORTS.items() for nid in symbols.values()}
        symbols = self.image.symbols()
        self.assertEqual(symbols[0], (0, 0, 0, 0, 0, 0))
        for st_name, info, other, shndx, value, size in symbols[1:]:
            nid, library, module = self.image.string(st_name).split("#")
            self.assertEqual((info, shndx, value), (0x12, 0, 0))
            self.assertEqual(libraries[decode_id(library)], (owners[nid], 1))
            self.assertEqual(modules[decode_id(module)], (owners[nid], 1, 1))

    def test_relocations_preserved(self):
        source = Image(self.source)

        def described(image, tag, size_tag):
            names = [image.string(symbol[0]).split("#")[0] if symbol[0] else "" for symbol in image.symbols()]
            return Counter((offset, info & 0xFFFFFFFF, addend, names[info >> 32])
                           for offset, info, addend in image.relocations(tag, size_tag))

        self.assertEqual(described(self.image, 7, 8), described(source, 7, 8))
        self.assertEqual(described(self.image, 23, 2), described(source, 23, 2))
        rela = self.image.relocations(7, 8)
        relative = sum(1 for _, info, _ in rela if info & 0xFFFFFFFF == 8)
        self.assertTrue(all(info & 0xFFFFFFFF == 8 for _, info, _ in rela[:relative]))
        self.assertEqual(self.image.value(0x6FFFFFF9), relative)
        self.assertEqual(self.image.value(20), 7)
        self.assertEqual(self.image.value(9), 24)
        self.assertEqual(self.image.value(11), 24)
        self.assertEqual(self.image.value(21), 0)
        self.assertEqual(self.image.value(0x6100003F), 24 * len(self.image.symbols()))
        nbucket, nchain = struct.unpack("<II", self.image.read(self.image.value(4), 8))
        self.assertEqual(self.image.value(0x6100003D), 4 * (2 + nbucket + nchain))
        self.assertIsNone(self.image.value(0x6FFFFFFB))

    def test_empty_rela_is_still_declared(self):
        data = convert(build_input(rela=False))
        output = Image(data)
        self.assertEqual(ps5_elf.verify(data), [])
        self.assertIsNotNone(output.value(7))
        self.assertEqual(output.value(8), 0)
        self.assertEqual(output.value(0x6FFFFFF9), 0)

    def test_hash_finds_every_symbol(self):
        symbols = self.image.symbols()
        nbucket, nchain = struct.unpack("<II", self.image.read(self.image.value(4), 8))
        self.assertEqual(nbucket, len(symbols))
        self.assertEqual(nchain, len(symbols))
        table = self.image.read(self.image.value(4), 4 * (2 + nbucket + nchain))
        buckets = struct.unpack_from(f"<{nbucket}I", table, 8)
        chains = struct.unpack_from(f"<{nchain}I", table, 8 + 4 * nbucket)
        for index in range(1, len(symbols)):
            name = self.image.string(symbols[index][0])
            cursor = buckets[elf_hash(name) % nbucket]
            seen = []
            while cursor and cursor != index:
                seen.append(cursor)
                cursor = chains[cursor]
                self.assertLess(len(seen), len(symbols))
            self.assertEqual(cursor, index, name)


class RefusalTests(unittest.TestCase):
    def test_refusals(self):
        cases = {
            "tls": build_input(tls=True),
            "defined_symbol": build_input(defined_symbol=True),
            "textrel": build_input(textrel=True),
            "tls_relocation": build_input(reloc_type_override=18),
            "missing_procparam": build_input(procparam=False),
            "code_segment_with_data": build_input(rodata_in_code=True),
        }
        for name, data in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    convert(data)
        with self.subTest("undeclared_nid"):
            imports = {module: dict(symbols) for module, symbols in IMPORTS.items()}
            imports["libkernel"].pop("sceKernelUsleep")
            with self.assertRaises(ValueError):
                convert(build_input(), imports)


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.output = bytearray(convert(build_input()))
        self.image = Image(bytes(self.output))

    def dynamic_slot(self, tag):
        dynamic = next(p for p in self.image.phdrs if p[0] == 2)
        for at in range(0, dynamic[5], 16):
            if struct.unpack_from("<q", self.image.read(dynamic[3] + at, 8))[0] == tag:
                return dynamic[2] + at
        raise KeyError(tag)

    def assert_reports(self, field):
        problems = ps5_elf.verify(bytes(self.output))
        self.assertTrue(any(field in problem for problem in problems), problems)

    def test_e_type(self):
        struct.pack_into("<H", self.output, 16, 3)
        self.assert_reports("e_type")

    def test_pltrel(self):
        struct.pack_into("<Q", self.output, self.dynamic_slot(20) + 8, 17)
        self.assert_reports("DT_PLTREL")

    def test_debug(self):
        struct.pack_into("<Q", self.output, self.dynamic_slot(21) + 8, 1)
        self.assert_reports("DT_DEBUG")

    def test_syment(self):
        struct.pack_into("<Q", self.output, self.dynamic_slot(11) + 8, 16)
        self.assert_reports("DT_SYMENT")

    def test_missing_jmprel(self):
        struct.pack_into("<q", self.output, self.dynamic_slot(23), 0x6FFFFFF0)
        self.assert_reports("DT_JMPREL")

    def test_bare_nid_symbol(self):
        symbols = self.image.symbols()
        name = self.image.string(symbols[1][0])
        strtab = self.image.value(5)
        start = next(p for p in self.image.loads if p[3] <= strtab < p[3] + p[5])
        at = start[2] + strtab - start[3] + symbols[1][0]
        self.output[at + name.index("#")] = 0
        self.assert_reports("symbol")

    def test_unaligned_segment(self):
        phoff = self.image.phoff
        index = next(i for i, p in enumerate(self.image.phdrs) if p[0] == 1 and p[3] != 0)
        vaddr = self.image.phdrs[index][3]
        struct.pack_into("<Q", self.output, phoff + index * 56 + 16, vaddr + 0x1000)
        self.assert_reports("PT_LOAD")


if __name__ == "__main__":
    unittest.main()
