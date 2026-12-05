import struct

PAGE = 0x4000
IMPORTS = {
    "libkernel": {"sceKernelIsTrinityMode": "tU5e3f9gSiU", "sceKernelUsleep": "1jfXLRVzisc"},
    "libSceVideoOut": {"sceVideoOutOpen": "Up36PTk687E", "sceVideoOutSetFlipRate": "CBiu4mCE1DA"},
}
PROCPARAM = struct.pack("<QIIII", 0x60, 0x4942524F, 5, 0x08050001, 0x02000009) + bytes(64) + struct.pack("<Q", 1)

SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR = 1, 2, 4


def elf_hash(name):
    value = 0
    for byte in name.encode("ascii"):
        value = ((value << 4) + byte) & 0xFFFFFFFF
        high = value & 0xF0000000
        if high:
            value ^= high >> 24
        value &= ~high & 0xFFFFFFFF
    return value


def sysv_hash(names):
    count = len(names)
    buckets = [0] * count
    chains = [0] * count
    for index in range(1, count):
        bucket = elf_hash(names[index]) % count
        chains[index] = buckets[bucket]
        buckets[bucket] = index
    return struct.pack(f"<II{count}I{count}I", count, count, *buckets, *chains)


def build_input(imports=None, extra_relocations=(), tls=False, defined_symbol=False, textrel=False,
                procparam=True, rodata_in_code=False, reloc_type_override=None, rela=True):
    imports = IMPORTS if imports is None else imports
    nids = [nid for symbols in imports.values() for nid in symbols.values()]
    strtab = bytearray(b"\0")

    def add(text):
        offset = len(strtab)
        strtab.extend(text.encode("ascii") + b"\0")
        return offset

    needed = [add(f"{module}.prx") for module in imports]
    names = [""] + nids + (["exported"] if defined_symbol else [])
    name_offsets = [0] + [add(name) for name in names[1:]]

    text = bytes([0xCC]) * 0x100
    plt = bytes([0x90]) * (16 * (len(nids) + 1))
    text_addr = 0
    plt_addr = 0x100
    code_end = plt_addr + len(plt)
    rodata = b"RODATA".ljust(0x20, b"\0")
    if rodata_in_code:
        rodata_addr = code_end
        code_end += len(rodata)
    gotplt_addr = (code_end + PAGE - 1) // PAGE * PAGE
    gotplt = bytes(8 * (3 + len(nids)))
    cursor = gotplt_addr + len(gotplt)
    if not rodata_in_code:
        rodata_addr = cursor
        cursor += len(rodata)
    procparam_addr = (cursor + 7) & ~7
    if procparam:
        cursor = procparam_addr + len(PROCPARAM)

    symbols = bytearray(24)
    for index in range(1, len(names)):
        if names[index] == "exported":
            symbols += struct.pack("<IBBHQQ", name_offsets[index], 0x12, 0, 1, text_addr + 0x10, 0)
        else:
            symbols += struct.pack("<IBBHQQ", name_offsets[index], 0x12, 0, 0, 0, 0)
    dynsym_addr = (cursor + 7) & ~7
    cursor = dynsym_addr + len(symbols)
    hash_table = sysv_hash(names)
    hash_addr = (cursor + 7) & ~7
    cursor = hash_addr + len(hash_table)
    dynstr_addr = cursor
    cursor += len(strtab)

    data_vaddr = (cursor + PAGE - 1) // PAGE * PAGE + PAGE
    data = bytes(0x20)
    relocations = [
        (data_vaddr, 8, 0, data_vaddr + 0x10),
        (data_vaddr + 8, reloc_type_override or 1, 1, 4),
        (data_vaddr + 0x10, 6, 2, 0),
        *extra_relocations,
    ] if rela else list(extra_relocations)
    rela = b"".join(struct.pack("<QQq", offset, (symbol << 32) | kind, addend) for offset, kind, symbol, addend in relocations)
    jmprel = b"".join(struct.pack("<QQq", gotplt_addr + 24 + 8 * index, ((index + 1) << 32) | 7, 0) for index in range(len(nids)))
    rela_addr = (cursor + 7) & ~7
    cursor = rela_addr + len(rela)
    jmprel_addr = cursor
    cursor += len(jmprel)
    dynamic_addr = (cursor + 7) & ~7

    entries = [(1, offset) for offset in needed]
    entries += [(0x6FFFFFFB, 0x08000000), (21, 0), (23, jmprel_addr), (2, len(jmprel)), (3, gotplt_addr), (20, 7),
                (6, dynsym_addr), (11, 24), (5, dynstr_addr), (10, len(strtab)), (4, hash_addr)]
    if rela:
        entries += [(7, rela_addr), (8, len(rela)), (9, 24)]
    if textrel:
        entries.append((22, 0))
    entries.append((0, 0))
    dynamic = b"".join(struct.pack("<qQ", tag, value) for tag, value in entries)
    data_segment_end = dynamic_addr + len(dynamic)

    image = {}

    def place(addr, blob):
        image[addr] = blob

    place(text_addr, text)
    place(plt_addr, plt)
    place(gotplt_addr, gotplt)
    place(rodata_addr, rodata)
    if procparam:
        place(procparam_addr, PROCPARAM)
    place(dynsym_addr, bytes(symbols))
    place(hash_addr, hash_table)
    place(dynstr_addr, bytes(strtab))
    if rela:
        place(rela_addr, rela)
    place(jmprel_addr, jmprel)
    place(dynamic_addr, dynamic)
    place(data_vaddr, data)

    code_vaddr, code_size = 0, code_end
    ro_vaddr, ro_size = gotplt_addr, data_segment_end - gotplt_addr
    data_size = len(data)
    loads = [(code_vaddr, code_size, code_size, 7), (ro_vaddr, ro_size, ro_size, 6), (data_vaddr, data_size, 0x1000, 6)]

    sections = [("", 0, 0, 0, 0, 0)]
    sections.append((".text", 1, SHF_ALLOC | SHF_EXECINSTR, text_addr, len(text), 0))
    sections.append((".plt", 1, SHF_ALLOC | SHF_EXECINSTR, plt_addr, len(plt), 0))
    sections.append((".got.plt", 1, SHF_ALLOC | SHF_WRITE, gotplt_addr, len(gotplt), 0))
    sections.append((".rodata", 1, SHF_ALLOC, rodata_addr, len(rodata), 0))
    if procparam:
        sections.append((".process_param", 1, SHF_ALLOC, procparam_addr, len(PROCPARAM), 0))
    sections.append((".dynsym", 11, SHF_ALLOC, dynsym_addr, len(symbols), 24))
    sections.append((".hash", 5, SHF_ALLOC, hash_addr, len(hash_table), 4))
    sections.append((".dynstr", 3, SHF_ALLOC, dynstr_addr, len(strtab), 0))
    if rela:
        sections.append((".rela.dyn", 4, SHF_ALLOC, rela_addr, len(rela), 24))
    sections.append((".rela.plt", 4, SHF_ALLOC, jmprel_addr, len(jmprel), 24))
    sections.append((".dynamic", 6, SHF_ALLOC | SHF_WRITE, dynamic_addr, len(dynamic), 16))
    sections.append((".data", 1, SHF_ALLOC | SHF_WRITE, data_vaddr, len(data), 0))

    phdr_count = len(loads) + 1 + (1 if tls else 0)
    offsets = []
    cursor = PAGE
    for vaddr, filesz, memsz, flags in loads:
        offset = cursor + ((vaddr - cursor) % PAGE)
        offsets.append(offset)
        cursor = offset + filesz
    shstrtab = bytearray(b"\0")
    shname = []
    for name, *_ in sections:
        shname.append(len(shstrtab) if name else 0)
        if name:
            shstrtab += name.encode("ascii") + b"\0"
    shname.append(len(shstrtab))
    shstrtab += b".shstrtab\0"
    shstrtab_offset = cursor
    shoff = (shstrtab_offset + len(shstrtab) + 7) & ~7
    total = shoff + 64 * (len(sections) + 1)

    out = bytearray(total)
    out[0:16] = b"\x7fELF\x02\x01\x01\x09\x02" + bytes(7)
    struct.pack_into("<HHIQQQIHHHHHH", out, 16, 3, 62, 1, text_addr + 0x20, 64, shoff, 0, 64, 56, phdr_count,
                     64, len(sections) + 1, len(sections))

    def file_offset(addr):
        for (vaddr, filesz, _, _), offset in zip(loads, offsets):
            if vaddr <= addr < vaddr + max(filesz, 1):
                return offset + addr - vaddr
        raise ValueError(hex(addr))

    for addr, blob in image.items():
        at = file_offset(addr)
        out[at:at + len(blob)] = blob
    at = 64
    for (vaddr, filesz, memsz, flags), offset in zip(loads, offsets):
        struct.pack_into("<IIQQQQQQ", out, at, 1, flags, offset, vaddr, vaddr, filesz, memsz, PAGE)
        at += 56
    struct.pack_into("<IIQQQQQQ", out, at, 2, 6, file_offset(dynamic_addr), dynamic_addr, dynamic_addr,
                     len(dynamic), len(dynamic), 8)
    at += 56
    if tls:
        struct.pack_into("<IIQQQQQQ", out, at, 7, 4, offsets[2], data_vaddr, data_vaddr, 0, 0x10, 16)
    out[shstrtab_offset:shstrtab_offset + len(shstrtab)] = shstrtab
    for index, (name, kind, flags, addr, size, entsize) in enumerate(sections):
        offset = file_offset(addr) if index and addr else 0
        struct.pack_into("<IIQQQQIIQQ", out, shoff + index * 64, shname[index], kind, flags, addr, offset, size,
                         0, 0, 8, entsize)
    struct.pack_into("<IIQQQQIIQQ", out, shoff + len(sections) * 64, shname[-1], 3, 0, 0, shstrtab_offset,
                     len(shstrtab), 0, 0, 1, 0)
    return bytes(out)


class Image:
    def __init__(self, data):
        self.data = data
        self.ident = data[:16]
        (self.type, self.machine, self.version, self.entry, self.phoff, self.shoff, self.flags, _, self.phentsize,
         self.phnum, self.shentsize, self.shnum, self.shstrndx) = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
        self.phdrs = [struct.unpack_from("<IIQQQQQQ", data, self.phoff + index * 56) for index in range(self.phnum)]
        self.loads = [p for p in self.phdrs if p[0] == 1]
        dynamic = next(p for p in self.phdrs if p[0] == 2)
        self.dynamic = []
        for at in range(0, dynamic[5], 16):
            tag, value = struct.unpack_from("<qQ", self.read(dynamic[3] + at, 16))
            self.dynamic.append((tag, value))
            if tag == 0:
                break

    def read(self, vaddr, size):
        for _, _, offset, start, _, filesz, _, _ in self.loads:
            if start <= vaddr and vaddr + size <= start + filesz:
                return self.data[offset + vaddr - start:offset + vaddr - start + size]
        raise ValueError(f"0x{vaddr:x}+0x{size:x} is not file-backed")

    def values(self, tag):
        return [value for entry, value in self.dynamic if entry == tag]

    def value(self, tag):
        found = self.values(tag)
        return found[0] if found else None

    def string(self, offset):
        table = self.read(self.value(5), self.value(10))
        return table[offset:table.index(b"\0", offset)].decode("ascii")

    def symbols(self):
        count = self.value(0x6100003F) // 24 if self.value(0x6100003F) else None
        if count is None:
            count = struct.unpack_from("<II", self.read(self.value(4), 8))[1]
        table = self.read(self.value(6), count * 24)
        return [struct.unpack_from("<IBBHQQ", table, index * 24) for index in range(count)]

    def relocations(self, tag, size_tag):
        size = self.value(size_tag) or 0
        table = self.read(self.value(tag), size) if size else b""
        return [struct.unpack_from("<QQq", table, at) for at in range(0, size, 24)]
