import struct

PAGE = 0x4000
ELF_HEADER_SIZE = 64
PHDR_SIZE = 56
SYMBOL_SIZE = 24
RELA_SIZE = 24
ET_PS5_EXEC = 0xFE10
ET_PS5_MODULE = 0xFE18
ELFOSABI_FREEBSD = 9
PS5_ABI_VERSION = 2
EM_X86_64 = 62
PT_LOAD = 1
PT_DYNAMIC = 2
PT_TLS = 7
PT_OS_PROCPARAM = 0x61000001
PF_X = 1
PF_W = 2
PF_R = 4
SHF_ALLOC = 2
SHF_EXECINSTR = 4
PROCESS_PARAM_SECTION = ".process_param"
PROCESS_PARAM_MAGIC = b"ORBI"
R_X86_64_64 = 1
R_X86_64_GLOB_DAT = 6
R_X86_64_JUMP_SLOT = 7
R_X86_64_RELATIVE = 8
SUPPORTED_RELOCATIONS = {R_X86_64_64, R_X86_64_GLOB_DAT, R_X86_64_JUMP_SLOT, R_X86_64_RELATIVE}
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-"
MODULE_VERSION = (1, 1)
LIBRARY_VERSION = 1
IMPORT_LIB_ATTR = 9

DT_NULL = 0
DT_NEEDED = 1
DT_PLTRELSZ = 2
DT_PLTGOT = 3
DT_HASH = 4
DT_STRTAB = 5
DT_SYMTAB = 6
DT_RELA = 7
DT_RELASZ = 8
DT_RELAENT = 9
DT_STRSZ = 10
DT_SYMENT = 11
DT_INIT = 12
DT_FINI = 13
DT_PLTREL = 20
DT_DEBUG = 21
DT_TEXTREL = 22
DT_JMPREL = 23
DT_INIT_ARRAY = 25
DT_FINI_ARRAY = 26
DT_INIT_ARRAYSZ = 27
DT_FINI_ARRAYSZ = 28
DT_PREINIT_ARRAY = 32
DT_PREINIT_ARRAYSZ = 33
DT_RELACOUNT = 0x6FFFFFF9
DT_OS_MODULE_INFO = 0x6100000D
DT_OS_NEEDED_MODULE = 0x6100000F
DT_OS_MODULE_ATTR = 0x61000011
DT_OS_IMPORT_LIB = 0x61000015
DT_OS_IMPORT_LIB_ATTR = 0x61000019
DT_OS_HASHSZ = 0x6100003D
DT_OS_SYMTABSZ = 0x6100003F
DT_OS_ORIGINAL_FILENAME_1 = 0x61000041
DT_OS_MODULE_INFO_1 = 0x61000043
DT_OS_NEEDED_MODULE_1 = 0x61000045
DT_OS_IMPORT_LIB_1 = 0x61000049
OS_TWINS = {
    "DT_STRTAB": (DT_STRTAB, 0x61000035),
    "DT_STRSZ": (DT_STRSZ, 0x61000037),
    "DT_SYMTAB": (DT_SYMTAB, 0x61000039),
    "DT_SYMENT": (DT_SYMENT, 0x6100003B),
    "DT_RELA": (DT_RELA, 0x6100002F),
    "DT_RELASZ": (DT_RELASZ, 0x61000031),
    "DT_RELAENT": (DT_RELAENT, 0x61000033),
    "DT_JMPREL": (DT_JMPREL, 0x61000029),
    "DT_PLTRELSZ": (DT_PLTRELSZ, 0x6100002D),
    "DT_PLTREL": (DT_PLTREL, 0x6100002B),
    "DT_HASH": (DT_HASH, 0x61000025),
}
COPIED_TAGS = (DT_INIT, DT_FINI, DT_PREINIT_ARRAY, DT_PREINIT_ARRAYSZ, DT_INIT_ARRAY, DT_INIT_ARRAYSZ,
               DT_FINI_ARRAY, DT_FINI_ARRAYSZ)


def encode_id(value):
    if value < 0x40:
        return ALPHABET[value]
    if value < 0x1000:
        return ALPHABET[value >> 6] + ALPHABET[value & 0x3F]
    return ALPHABET[(value >> 12) & 0x3F] + ALPHABET[(value >> 6) & 0x3F] + ALPHABET[value & 0x3F]


def decode_id(text):
    value = 0
    for character in text:
        index = ALPHABET.find(character)
        if index < 0:
            raise ValueError(text)
        value = value * 64 + index
    return value


def align(value, alignment):
    return (value + alignment - 1) // alignment * alignment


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


class _Elf:
    def __init__(self, data):
        if len(data) < ELF_HEADER_SIZE or data[:4] != b"\x7fELF":
            raise ValueError("not an ELF file")
        self.data = data
        self.ident = data[:16]
        (self.type, self.machine, self.version, self.entry, self.phoff, self.shoff, self.flags, _, self.phentsize,
         self.phnum, self.shentsize, self.shnum, self.shstrndx) = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
        self.phdrs = [struct.unpack_from("<IIQQQQQQ", data, self.phoff + index * PHDR_SIZE)
                      for index in range(self.phnum)] if self.phentsize == PHDR_SIZE else []
        self.loads = [phdr for phdr in self.phdrs if phdr[0] == PT_LOAD]

    def read(self, vaddr, size):
        for _, _, offset, start, _, filesz, _, _ in self.loads:
            if start <= vaddr and vaddr + size <= start + filesz:
                return self.data[offset + vaddr - start:offset + vaddr - start + size]
        raise ValueError(f"0x{vaddr:X}+0x{size:X} is not inside a loaded segment")

    def sections(self):
        found = {}
        if not self.shnum or self.shentsize != 64:
            return found
        names_offset = struct.unpack_from("<IIQQQQ", self.data, self.shoff + self.shstrndx * 64)[4]
        for index in range(self.shnum):
            name, kind, flags, addr, offset, size = struct.unpack_from("<IIQQQQ", self.data, self.shoff + index * 64)
            start = names_offset + name
            found[self.data[start:self.data.index(b"\0", start)].decode("ascii")] = (kind, flags, addr, offset, size)
        return found

    def dynamic(self):
        header = next((phdr for phdr in self.phdrs if phdr[0] == PT_DYNAMIC), None)
        if header is None:
            return None
        entries = []
        table = self.read(header[3], header[5])
        for at in range(0, len(table) - 15, 16):
            tag, value = struct.unpack_from("<qQ", table, at)
            if tag == DT_NULL:
                break
            entries.append((tag, value))
        return entries


def _values(entries, tag):
    return [value for entry, value in entries if entry == tag]


def _first(entries, *tags):
    for tag in tags:
        found = _values(entries, tag)
        if found:
            return found[0]
    return None


def convert(elf, imports, module_name, original_filename):
    source = _Elf(elf)
    if source.ident[4] != 2 or source.ident[5] != 1 or source.machine != EM_X86_64:
        raise ValueError("the linker output is not a little-endian x86-64 ELF64 file")
    if any(phdr[0] == PT_TLS for phdr in source.phdrs):
        raise ValueError("thread-local storage is not supported")
    entries = source.dynamic()
    if entries is None:
        raise ValueError("the linker output has no PT_DYNAMIC")
    if _values(entries, DT_TEXTREL):
        raise ValueError("DT_TEXTREL is not allowed in a PS5 executable")
    if _first(entries, DT_PLTREL) not in (None, DT_RELA):
        raise ValueError("DT_PLTREL must be DT_RELA")

    sections = source.sections()
    for required in (".dynsym", ".dynstr", PROCESS_PARAM_SECTION, ".text"):
        if required not in sections:
            raise ValueError(f"the linker output has no {required} section")
    text_addr = sections[".text"][2]
    code = next((phdr for phdr in source.loads if phdr[3] <= text_addr < phdr[3] + phdr[6]), None)
    if code is None:
        raise ValueError(".text is not inside a PT_LOAD segment")
    for name, (_, flags, addr, _, size) in sections.items():
        if flags & SHF_ALLOC and not flags & SHF_EXECINSTR and size and code[3] <= addr < code[3] + code[6]:
            raise ValueError(f"the code segment also holds {name}; code needs a segment of its own")

    owner = {}
    for index, (module, symbols) in enumerate(imports.items()):
        for nid in symbols.values():
            owner[nid] = index

    dynstr = source.data[sections[".dynstr"][3]:sections[".dynstr"][3] + sections[".dynstr"][4]]
    dynsym = source.data[sections[".dynsym"][3]:sections[".dynsym"][3] + sections[".dynsym"][4]]
    input_symbols = [struct.unpack_from("<IBBHQQ", dynsym, at) for at in range(0, len(dynsym), SYMBOL_SIZE)]
    names = [""]
    for st_name, info, other, shndx, value, size in input_symbols[1:]:
        name = dynstr[st_name:dynstr.index(b"\0", st_name)].decode("ascii")
        if shndx != 0 or value != 0:
            raise ValueError(f"dynamic symbol {name} is defined; a PS5 executable exports nothing")
        if name not in owner:
            raise ValueError(f"import {name} is not declared in the import table")
        names.append(name)

    def relocations(name):
        if name not in sections:
            return []
        _, _, _, offset, size = sections[name]
        table = source.data[offset:offset + size]
        return [struct.unpack_from("<QQq", table, at) for at in range(0, len(table), RELA_SIZE)]

    rela = relocations(".rela.dyn")
    jmprel = relocations(".rela.plt")
    for offset, info, addend in rela + jmprel:
        if info & 0xFFFFFFFF not in SUPPORTED_RELOCATIONS:
            raise ValueError(f"relocation type {info & 0xFFFFFFFF} at 0x{offset:X} is not supported")
    if any(info & 0xFFFFFFFF != R_X86_64_JUMP_SLOT for _, info, _ in jmprel):
        raise ValueError(".rela.plt may only hold R_X86_64_JUMP_SLOT relocations")
    rela.sort(key=lambda entry: entry[1] & 0xFFFFFFFF != R_X86_64_RELATIVE)
    relative_count = sum(1 for _, info, _ in rela if info & 0xFFFFFFFF == R_X86_64_RELATIVE)

    strtab = bytearray(b"\0")

    def add(text):
        offset = len(strtab)
        strtab.extend(text.encode("ascii") + b"\0")
        return offset

    module_strings = [(add(f"{module}.prx"), add(module)) for module in imports]
    module_name_offset = add(module_name)
    original_filename_offset = add(original_filename)
    decorated_names = [""]
    symtab = bytearray(SYMBOL_SIZE)
    for (st_name, info, other, shndx, value, size), name in zip(input_symbols[1:], names[1:]):
        index = owner[name]
        decorated_name = f"{name}#{encode_id(index)}#{encode_id(index + 1)}"
        decorated_names.append(decorated_name)
        symtab += struct.pack("<IBBHQQ", add(decorated_name), info, 0, 0, 0, 0)
    hash_table = sysv_hash(decorated_names)
    rela_bytes = b"".join(struct.pack("<QQq", *entry) for entry in rela)
    jmprel_bytes = b"".join(struct.pack("<QQq", *entry) for entry in jmprel)

    base = align(max(phdr[3] + phdr[6] for phdr in source.loads), PAGE)
    blobs = []
    cursor = base

    def place(blob):
        nonlocal cursor
        cursor = align(cursor, 8)
        address = cursor
        blobs.append((address, blob))
        cursor += len(blob)
        return address

    strtab_addr = place(bytes(strtab))
    symtab_addr = place(bytes(symtab))
    jmprel_addr = place(jmprel_bytes)
    rela_addr = place(rela_bytes)
    hash_addr = place(hash_table)

    dynamic = []
    major, minor = MODULE_VERSION
    for index, (needed_offset, name_offset) in enumerate(module_strings):
        dynamic.append((DT_NEEDED, needed_offset))
        dynamic.append((DT_OS_NEEDED_MODULE_1, name_offset | (minor << 32) | (major << 40) | ((index + 1) << 48)))
        dynamic.append((DT_OS_IMPORT_LIB_1, name_offset | (LIBRARY_VERSION << 32) | (index << 48)))
        dynamic.append((DT_OS_IMPORT_LIB_ATTR, (index << 48) | IMPORT_LIB_ATTR))
    dynamic += [
        (DT_OS_MODULE_INFO_1, module_name_offset | (minor << 32) | (major << 40)),
        (DT_OS_MODULE_ATTR, 0),
        (DT_OS_ORIGINAL_FILENAME_1, original_filename_offset),
        (DT_DEBUG, 0),
        (DT_RELA, rela_addr),
        (DT_RELASZ, len(rela_bytes)),
        (DT_RELAENT, RELA_SIZE),
        (DT_RELACOUNT, relative_count),
        (DT_JMPREL, jmprel_addr),
        (DT_PLTRELSZ, len(jmprel_bytes)),
        (DT_PLTGOT, _first(entries, DT_PLTGOT) or (sections[".got.plt"][2] if ".got.plt" in sections else 0)),
        (DT_PLTREL, DT_RELA),
        (DT_SYMTAB, symtab_addr),
        (DT_SYMENT, SYMBOL_SIZE),
        (DT_STRTAB, strtab_addr),
        (DT_STRSZ, len(strtab)),
        (DT_HASH, hash_addr),
    ]
    dynamic += [(tag, value) for tag, value in entries if tag in COPIED_TAGS]
    dynamic += [(DT_OS_SYMTABSZ, len(symtab)), (DT_OS_HASHSZ, len(hash_table)), (DT_NULL, 0)]
    dynamic_bytes = b"".join(struct.pack("<qQ", tag, value) for tag, value in dynamic)
    dynamic_addr = place(dynamic_bytes)
    final_size = cursor - base

    procparam_addr, procparam_size = sections[PROCESS_PARAM_SECTION][2], sections[PROCESS_PARAM_SECTION][4]
    loads = []
    for _, flags, offset, vaddr, _, filesz, memsz, _ in source.loads:
        loads.append((PF_X if vaddr == code[3] else flags, vaddr, filesz, memsz, source.data[offset:offset + filesz]))
    final = bytearray(final_size)
    for address, blob in blobs:
        final[address - base:address - base + len(blob)] = blob
    loads.append((0, base, final_size, final_size, bytes(final)))

    phnum = len(loads) + 2
    cursor = align(ELF_HEADER_SIZE + phnum * PHDR_SIZE, PAGE)
    placed = []
    for flags, vaddr, filesz, memsz, blob in loads:
        offset = cursor + ((vaddr - cursor) % PAGE)
        placed.append((flags, vaddr, filesz, memsz, blob, offset))
        cursor = offset + filesz

    def file_offset(vaddr):
        for _, start, filesz, _, _, offset in placed:
            if start <= vaddr < start + filesz:
                return offset + vaddr - start
        raise ValueError(f"0x{vaddr:X} is not file-backed")

    out = bytearray(cursor)
    out[0:16] = b"\x7fELF\x02\x01\x01" + bytes([ELFOSABI_FREEBSD, PS5_ABI_VERSION]) + bytes(7)
    struct.pack_into("<HHIQQQIHHHHHH", out, 16, ET_PS5_EXEC, EM_X86_64, 1, source.entry, ELF_HEADER_SIZE, 0, 0,
                     ELF_HEADER_SIZE, PHDR_SIZE, phnum, 64, 0, 0)
    at = ELF_HEADER_SIZE
    for flags, vaddr, filesz, memsz, blob, offset in placed[:-1]:
        struct.pack_into("<IIQQQQQQ", out, at, PT_LOAD, flags, offset, vaddr, vaddr, filesz, memsz, PAGE)
        out[offset:offset + filesz] = blob
        at += PHDR_SIZE
    struct.pack_into("<IIQQQQQQ", out, at, PT_OS_PROCPARAM, PF_R, file_offset(procparam_addr), procparam_addr,
                     procparam_addr, procparam_size, procparam_size, 8)
    at += PHDR_SIZE
    struct.pack_into("<IIQQQQQQ", out, at, PT_DYNAMIC, PF_R | PF_W, file_offset(dynamic_addr), dynamic_addr,
                     dynamic_addr, len(dynamic_bytes), len(dynamic_bytes), 8)
    at += PHDR_SIZE
    flags, vaddr, filesz, memsz, blob, offset = placed[-1]
    struct.pack_into("<IIQQQQQQ", out, at, PT_LOAD, flags, offset, vaddr, vaddr, filesz, memsz, PAGE)
    out[offset:offset + filesz] = blob
    return bytes(out)


def verify(elf):
    problems = []
    try:
        image = _Elf(elf)
    except ValueError as error:
        return [f"ELF header: {error}"]
    checks = [
        (image.ident[4] == 2, "EI_CLASS must be ELFCLASS64"),
        (image.ident[5] == 1, "EI_DATA must be little-endian"),
        (image.ident[6] == 1, "EI_VERSION must be 1"),
        (image.ident[7] == ELFOSABI_FREEBSD, f"EI_OSABI is {image.ident[7]}, PS5 images use 9"),
        (image.ident[8] in (0, PS5_ABI_VERSION), f"EI_ABIVERSION is {image.ident[8]}, PS5 images use 0 or 2"),
        (image.type in (ET_PS5_EXEC, ET_PS5_MODULE), f"e_type is 0x{image.type:04X}, PS5 images use 0xFE10 or 0xFE18"),
        (image.machine == EM_X86_64, f"e_machine is {image.machine}, PS5 images use 62"),
        (image.version == 1, "e_version must be 1"),
        (image.phentsize == PHDR_SIZE, "e_phentsize must be 56"),
        (image.shentsize in (0, 64), "e_shentsize must be 0 or 64"),
    ]
    problems += [message for ok, message in checks if not ok]
    for _, _, offset, vaddr, _, _, _, alignment in image.loads:
        if vaddr % PAGE or offset % PAGE != vaddr % PAGE or alignment != PAGE:
            problems.append(f"PT_LOAD at 0x{vaddr:X} is not aligned to 16 KiB pages")
    try:
        entries = image.dynamic()
    except ValueError as error:
        return problems + [f"PT_DYNAMIC: {error}"]
    if entries is None:
        return problems + ["PT_DYNAMIC is missing"]

    for name, (standard, offset_tag) in OS_TWINS.items():
        if _values(entries, standard) and _values(entries, offset_tag):
            problems.append(f"{name} is given by both its standard and its offset tag")
        if _values(entries, offset_tag):
            problems.append(f"{name} uses the PS4 offset tag; PS5 images use the standard tag")
    if _first(entries, DT_PLTREL) != DT_RELA:
        problems.append("DT_PLTREL must be DT_RELA")
    if any(value != 0 for value in _values(entries, DT_DEBUG)):
        problems.append("DT_DEBUG must be 0")
    if _values(entries, DT_TEXTREL):
        problems.append("DT_TEXTREL is not allowed")
    if _first(entries, DT_SYMENT) != SYMBOL_SIZE:
        problems.append("DT_SYMENT must be 24")
    if _first(entries, DT_RELAENT) != RELA_SIZE:
        problems.append("DT_RELAENT must be 24")
    for name, tag in (("DT_SYMTAB", DT_SYMTAB), ("DT_STRTAB", DT_STRTAB), ("DT_STRSZ", DT_STRSZ), ("DT_RELA", DT_RELA),
                      ("DT_RELASZ", DT_RELASZ), ("DT_JMPREL", DT_JMPREL), ("DT_PLTRELSZ", DT_PLTRELSZ),
                      ("DT_HASH", DT_HASH), ("DT_OS_SYMTABSZ", DT_OS_SYMTABSZ), ("DT_OS_HASHSZ", DT_OS_HASHSZ)):
        if not _values(entries, tag):
            problems.append(f"{name} is missing")
    if problems:
        return problems

    try:
        strtab = image.read(_first(entries, DT_STRTAB), _first(entries, DT_STRSZ))
        symtab = image.read(_first(entries, DT_SYMTAB), _first(entries, DT_OS_SYMTABSZ))
        nbucket, nchain = struct.unpack("<II", image.read(_first(entries, DT_HASH), 8))
    except ValueError as error:
        return [f"dynamic tables: {error}"]
    if _first(entries, DT_OS_HASHSZ) != 4 * (2 + nbucket + nchain):
        problems.append("DT_OS_HASHSZ does not match the hash table")

    def string(offset):
        end = strtab.find(b"\0", offset)
        return strtab[offset:end].decode("ascii", "replace") if 0 <= offset < len(strtab) and end >= 0 else None

    libraries = {value >> 48 for value in _values(entries, DT_OS_IMPORT_LIB_1) + _values(entries, DT_OS_IMPORT_LIB)}
    modules = {value >> 48 for value in _values(entries, DT_OS_NEEDED_MODULE_1) + _values(entries, DT_OS_NEEDED_MODULE)}
    modules |= {value >> 48 for value in _values(entries, DT_OS_MODULE_INFO_1) + _values(entries, DT_OS_MODULE_INFO)}
    for at in range(SYMBOL_SIZE, len(symtab) - SYMBOL_SIZE + 1, SYMBOL_SIZE):
        st_name, info, other, shndx, value, size = struct.unpack_from("<IBBHQQ", symtab, at)
        if shndx != 0:
            continue
        name = string(st_name)
        parts = name.split("#") if name is not None else []
        try:
            valid = (len(parts) == 3 and all(parts) and decode_id(parts[1]) in libraries
                     and decode_id(parts[2]) in modules)
        except ValueError:
            valid = False
        if not valid:
            problems.append(f"symbol '{name}' is not NID#library#module with a declared library and module")

    procparam = next((phdr for phdr in image.phdrs if phdr[0] == PT_OS_PROCPARAM), None)
    if procparam is None:
        problems.append("PT_OS_PROCPARAM is missing")
    else:
        try:
            body = image.read(procparam[3], procparam[5])
            if struct.unpack_from("<Q", body)[0] != procparam[5] or body[8:12] != PROCESS_PARAM_MAGIC:
                problems.append("PT_OS_PROCPARAM does not hold a process parameter (size, ORBI)")
        except (ValueError, struct.error) as error:
            problems.append(f"PT_OS_PROCPARAM: {error}")
    return problems
