import json
import struct
from pathlib import Path

PFS_MAGIC = 20130315
PFS_VERSION = 2
PFS_BLOCK = 0x10000
INNER_FLAT_MODE = 0x10
OUTER_PLAIN_MODE = 0x4
PLAIN_SEED = b"PPRPLAIN-NOAUTH!"
INODE_SIZE = 0xA8
INODE_POINTERS = 0x64
DIRECT_POINTERS = 12
INDIRECT_POINTERS = 5
DIRECTORY_MODE = 0x41ED
FILE_MODE = 0x81A4
DIRENT_FILE = 2
DIRENT_DIRECTORY = 3
DIRENT_SELF = 4
DIRENT_PARENT = 5
NAPS_BLOCK = 0x40000
NAPS_OUTER_BLOCK = 0x10000
NAPS_MOUNT = 0x40
FIH_MAGIC = b"\x7fFIH"
FIH_FORMAT_VERSION = 1
CNT_MAGIC = b"\x7fCNT"
CNT_HEADER_SIZE = 0x100
CNT_ENTRY_SIZE = 0x20
CNT_CONTENT_ID_SIZE = 0x24
CNT_ENTRY_NAMES = 0x0200
CNT_SCE_SYS_ENTRIES = {"icon0.png": 0x1200, "pic0.png": 0x1220, "param.json": 0x2000}


def align(value, alignment):
    return (value + alignment - 1) // alignment * alignment


def content_id_of(param_json):
    content_id = json.loads(param_json.decode("utf-8")).get("contentId")
    if not isinstance(content_id, str) or len(content_id) != CNT_CONTENT_ID_SIZE or not content_id.isascii():
        raise ValueError("param.json needs a 36-character ASCII contentId")
    return content_id


def directory_blocks(entries):
    data = bytearray()
    for name, kind, inode in entries:
        encoded = name.encode("utf-8")
        size = align(16 + len(encoded) + 1, 8)
        if len(data) % PFS_BLOCK + size > PFS_BLOCK:
            data += bytes(PFS_BLOCK - len(data) % PFS_BLOCK)
        data += struct.pack("<IIII", inode, kind, len(encoded), size) + encoded + bytes(size - 16 - len(encoded))
    return bytes(data) + bytes(align(len(data), PFS_BLOCK) - len(data))


def build_inner_image(files):
    tree = {}
    for path, data in files:
        node = tree
        parts = path.split("/")
        for name in parts[:-1]:
            node = node.setdefault(name, {})
        node[parts[-1]] = data

    inodes = [None, None]
    directories = [(0, [(".", DIRENT_SELF, 0), ("..", DIRENT_PARENT, 0), ("uroot", DIRENT_DIRECTORY, 1)])]
    placed = []
    end = 0

    def place_directory(node, inode, parent):
        nonlocal end
        entries = [(".", DIRENT_SELF, inode), ("..", DIRENT_PARENT, parent)]
        for name in sorted(node):
            child = node[name]
            child_inode = len(inodes)
            inodes.append(None)
            if isinstance(child, dict):
                place_directory(child, child_inode, inode)
                entries.append((name, DIRENT_DIRECTORY, child_inode))
                continue
            logical = 0
            if child:
                logical = end
                placed.append((logical, child))
                end = align(logical + len(child), PFS_BLOCK)
            inodes[child_inode] = (FILE_MODE, len(child), logical)
            entries.append((name, DIRENT_FILE, child_inode))
        directories.append((inode, entries))

    place_directory(tree, 1, 0)
    if not placed:
        raise ValueError("a package needs at least one non-empty file")

    metadata_base = end
    per_block = PFS_BLOCK // INODE_SIZE
    table_blocks = (len(inodes) + per_block - 1) // per_block
    cursor = metadata_base + (1 + table_blocks) * PFS_BLOCK
    directory_data = []
    for inode, entries in sorted(directories):
        data = directory_blocks(entries)
        inodes[inode] = (DIRECTORY_MODE, len(data), cursor)
        directory_data.append((cursor, data))
        cursor += len(data)
    mount = cursor

    image = bytearray(mount)
    for logical, data in placed + directory_data:
        image[logical:logical + len(data)] = data
    struct.pack_into("<QQ", image, metadata_base, PFS_VERSION, PFS_MAGIC)
    struct.pack_into("<H", image, metadata_base + 0x1C, INNER_FLAT_MODE)
    struct.pack_into("<I", image, metadata_base + 0x20, PFS_BLOCK)
    struct.pack_into("<QQQ", image, metadata_base + 0x30, len(inodes), mount // PFS_BLOCK, table_blocks)
    struct.pack_into("<Q", image, metadata_base + 0xD8, metadata_base // PFS_BLOCK + 1)
    table = metadata_base + PFS_BLOCK
    for index, (mode, size, logical) in enumerate(inodes):
        at = table + index // per_block * PFS_BLOCK + index % per_block * INODE_SIZE
        struct.pack_into("<H", image, at, mode)
        struct.pack_into("<Q", image, at + 0x08, size)
        struct.pack_into("<Q", image, at + 0x60, logical)

    starts = [logical for logical, _ in placed] + [metadata_base]
    return bytes(image), starts, mount


def build_naps_layout(image, starts, mount):
    edges = starts + [mount]
    blocks = []
    for start, stop in zip(edges, edges[1:]):
        for at in range(start, stop, NAPS_BLOCK):
            blocks.append(min(NAPS_BLOCK, stop - at))

    records = bytearray()
    stored = 0
    for length in blocks + [0]:
        records += struct.pack("<QB", stored % NAPS_BLOCK, 0)
        stored += length

    offsets = [(start, 0) for start in starts] + [(mount, NAPS_MOUNT)]
    outer_blocks = (len(image) + NAPS_OUTER_BLOCK - 1) // NAPS_OUTER_BLOCK
    layout = bytearray(struct.pack(
        "<QQ",
        (len(offsets) - 1) | (len(blocks) << 32),
        outer_blocks | ((len(blocks) - 1) << 24)))
    layout += bytes(8 * outer_blocks)
    for offset, kind in offsets:
        layout += offset.to_bytes(5, "little") + bytes([kind])
    layout += bytes(10 * ((len(blocks) + 8) >> 3))
    layout += bytes(align(len(layout), 8) - len(layout))
    return bytes(layout + records)


def build_outer_pfs(files):
    per_block = PFS_BLOCK // INODE_SIZE
    pointers_per_block = PFS_BLOCK // 4
    table_blocks = (len(files) + 1 + per_block - 1) // per_block
    root_block = 1 + table_blocks
    next_block = root_block + 1
    plans = []
    for name, data in files:
        count = (len(data) + PFS_BLOCK - 1) // PFS_BLOCK
        blocks = list(range(next_block, next_block + count))
        next_block += count
        indirect = [0] * INDIRECT_POINTERS
        if count > DIRECT_POINTERS:
            if count - DIRECT_POINTERS > pointers_per_block:
                raise ValueError(f"{name} is too large for one indirect block")
            indirect[0] = next_block
            next_block += 1
        plans.append((name, data, blocks, indirect))

    image = bytearray(next_block * PFS_BLOCK)
    struct.pack_into("<QQ", image, 0, PFS_VERSION, PFS_MAGIC)
    struct.pack_into("<H", image, 0x1C, OUTER_PLAIN_MODE)
    struct.pack_into("<I", image, 0x20, PFS_BLOCK)
    struct.pack_into("<QQQ", image, 0x30, len(files) + 1, next_block, table_blocks)
    struct.pack_into("<Q", image, 0xD8, 1)
    image[0x370:0x370 + len(PLAIN_SEED)] = PLAIN_SEED

    def write_inode(index, mode, size, direct, indirect):
        at = PFS_BLOCK + index // per_block * PFS_BLOCK + index % per_block * INODE_SIZE
        pointers = (direct + [0] * DIRECT_POINTERS)[:DIRECT_POINTERS] + indirect
        struct.pack_into("<H", image, at, mode)
        struct.pack_into("<Q", image, at + 0x08, size)
        struct.pack_into(f"<{len(pointers)}I", image, at + INODE_POINTERS, *pointers)

    entries = [(".", DIRENT_SELF, 0), ("..", DIRENT_PARENT, 0)]
    for index, (name, data, blocks, indirect) in enumerate(plans, start=1):
        write_inode(index, FILE_MODE, len(data), blocks[:DIRECT_POINTERS], indirect)
        entries.append((name, DIRENT_FILE, index))
        for position, block in enumerate(blocks):
            chunk = data[position * PFS_BLOCK:(position + 1) * PFS_BLOCK]
            image[block * PFS_BLOCK:block * PFS_BLOCK + len(chunk)] = chunk
        if indirect[0]:
            rest = blocks[DIRECT_POINTERS:]
            struct.pack_into(f"<{len(rest)}I", image, indirect[0] * PFS_BLOCK, *rest)
    root = directory_blocks(entries)
    if len(root) != PFS_BLOCK:
        raise ValueError("the outer root directory does not fit one block")
    write_inode(0, DIRECTORY_MODE, len(root), [root_block], [0] * INDIRECT_POINTERS)
    image[root_block * PFS_BLOCK:(root_block + 1) * PFS_BLOCK] = root
    return bytes(image)


def build_cnt(content_id, sce_sys):
    names = bytearray(b"\0")
    entries = []
    for name, entry_id in CNT_SCE_SYS_ENTRIES.items():
        entries.append((entry_id, len(names), sce_sys[name]))
        names += name.encode("ascii") + b"\0"
    entries.append((CNT_ENTRY_NAMES, 0, bytes(names)))
    entries.sort(key=lambda entry: entry[0])

    cursor = align(CNT_HEADER_SIZE + len(entries) * CNT_ENTRY_SIZE, 0x10)
    rows = []
    for entry_id, name_offset, data in entries:
        rows.append((entry_id, name_offset, cursor, data))
        cursor = align(cursor + len(data), 0x10)

    cnt = bytearray(cursor)
    cnt[0:4] = CNT_MAGIC
    struct.pack_into(">I", cnt, 0x10, len(rows))
    struct.pack_into(">I", cnt, 0x18, CNT_HEADER_SIZE)
    struct.pack_into(">QQ", cnt, 0x20, CNT_HEADER_SIZE, cursor - CNT_HEADER_SIZE)
    cnt[0x40:0x40 + CNT_CONTENT_ID_SIZE] = content_id.encode("ascii")
    for index, (entry_id, name_offset, offset, data) in enumerate(rows):
        struct.pack_into(">IIIIII", cnt, CNT_HEADER_SIZE + index * CNT_ENTRY_SIZE,
                         entry_id, name_offset, 0, 0, offset, len(data))
        cnt[offset:offset + len(data)] = data
    return bytes(cnt)


def build_package(files):
    contents = dict(files)
    sce_sys = {name: contents[f"sce_sys/{name}"] for name in CNT_SCE_SYS_ENTRIES}
    content_id = content_id_of(sce_sys["param.json"])
    image, starts, mount = build_inner_image(files)
    layout = build_naps_layout(image, starts, mount)
    pfs = build_outer_pfs([("pfs_image.dat", image), ("naps_pkg_layout.dat", layout)])
    cnt = build_cnt(content_id, sce_sys)

    pfs_offset = PFS_BLOCK
    header = bytearray(pfs_offset)
    header[0:4] = FIH_MAGIC
    struct.pack_into("<H", header, 6, FIH_FORMAT_VERSION)
    struct.pack_into("<QQQ", header, 0x10, pfs_offset, len(pfs), pfs_offset)
    struct.pack_into("<Q", header, 0x58, pfs_offset + len(pfs))
    struct.pack_into("<Q", header, 0xA0, len(cnt))
    return bytes(header) + pfs + cnt


def write_package(path: Path, files):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_package(files))
