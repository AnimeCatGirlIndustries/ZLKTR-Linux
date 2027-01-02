# SPDX-License-Identifier: GPL-2.0-only
"""A USB stick's image: an MBR or a GPT with one partition, and on it an exFAT volume with its files
at the root. Made here so that no run needs the host's own tools."""
import struct
import zlib

SECTOR, CLUSTER = 512, 4096
START = 2048                                # the partition's first sector
FAT, HEAP = 128, 256                        # the volume's sectors: its allocation table, its first cluster


def summed(data, total=0, bits=32, without=()):
    """exFAT's checksum: rotated right by one, then the byte added."""
    top = (1 << bits) - 1
    for i, byte in enumerate(data):
        if i not in without:
            total = (((total << (bits - 1)) & top | total >> 1) + byte) & top
    return total


def upcase():
    """The table of capitals for the ASCII letters, every other character its own."""
    return struct.pack("<2H26H2H", 0xFFFF, 0x61, *range(0x41, 0x5B), 0xFFFF, 0x10000 - 0x7B)


def boot_region(sectors, clusters, root, used):
    boot = bytearray(SECTOR)
    boot[0:11] = b"\xeb\x76\x90EXFAT   "
    struct.pack_into("<QQIIIIIIHHBBBBB", boot, 64, START, sectors, FAT, HEAP - FAT, HEAP, clusters, root, 0x585A0001, 0x100, 0, 9, 3, 1, 0x80, used * 100 // clusters)
    boot[510:] = b"\x55\xaa"
    region = bytes(boot) + (bytes(SECTOR - 4) + b"\x00\x00\x55\xaa") * 8 + bytes(SECTOR) * 2
    return region + struct.pack("<I", summed(region, without=(106, 107, 112))) * (SECTOR // 4)


def file_entries(name, first, size):
    """A directory's three entries of a file whose clusters follow each other (no chain in the table)."""
    wide = name.encode("utf-16-le")
    if len(wide) > 30:
        raise ValueError(f"{name}: one entry holds 15 characters")
    date = (2027 - 1980) << 25 | 1 << 21 | 1 << 16
    entries = bytearray(struct.pack("<BBHHH3I", 0x85, 2, 0, 0x20, 0, date, date, date).ljust(32, b"\0"))
    entries += struct.pack("<BBBBHHQIIQ", 0xC0, 3, 0, len(name), summed(name.upper().encode("utf-16-le"), bits=16), 0, size, 0, first, size)
    entries += b"\xc1\x00" + wide.ljust(30, b"\0")
    struct.pack_into("<H", entries, 2, summed(entries, bits=16, without=(2, 3)))
    return bytes(entries)


def mbr(kind, first, sectors):
    out = bytearray(SECTOR)
    struct.pack_into("<B3sB3sII", out, 446, 0, b"\xfe\xff\xff", kind, b"\xfe\xff\xff", first, sectors)
    out[510:] = b"\x55\xaa"
    return bytes(out)


def gpt_table(total, sectors):
    """The two copies of the partition table: ({sector: bytes}) for a stick of `total` sectors."""
    basic_data = bytes.fromhex("a2a0d0ebe5b9334487c068b6b72699c7")
    entries = struct.pack("<16s16sQQQ72s", basic_data, bytes(range(1, 17)), START, START + sectors - 1, 0, "stick".encode("utf-16-le")).ljust(128 * 128, b"\0")

    def header(here, other, at):
        fields = [b"EFI PART", 0x10000, 92, 0, 0, here, other, 34, total - 34, bytes(range(17, 33)), at, 128, 128, zlib.crc32(entries)]
        fields[3] = zlib.crc32(struct.pack("<8sIIIIQQQQ16sQIII", *fields))
        return struct.pack("<8sIIIIQQQQ16sQIII", *fields)
    return {1: header(1, total - 1, 2), 2: entries, total - 33: entries, total - 1: header(total - 1, 1, total - 33)}


def image(files, size=64 << 20, gpt=False):
    """The whole stick, `size` bytes, holding `files` ({name: content})."""
    total = size // SECTOR
    sectors = total - START - (33 if gpt else 0)        # a GPT's second copy ends the stick
    clusters = (sectors - HEAP) * SECTOR // CLUSTER
    bitmap, capitals, root, free = 2, 3, 4, 5       # the clusters: one each, then the files'
    placed = []
    for name, content in files.items():
        placed.append((name, content, free))
        free += -(-len(content) // CLUSTER)
    used = free - 2
    if used > clusters or (clusters + 7) // 8 > CLUSTER or (clusters + 2) * 4 > (HEAP - FAT) * SECTOR:
        raise ValueError(f"{used} clusters do not fit a stick of {size}")
    table = upcase()
    directory = (struct.pack("<BB18xIQ", 0x81, 0, bitmap, (clusters + 7) // 8)
                 + struct.pack("<BB2xI12xIQ", 0x82, 0, summed(table), capitals, len(table))
                 + b"".join(file_entries(name, first, len(content)) for name, content, first in placed))
    out = bytearray(size)

    def put(sector, data):
        out[sector * SECTOR:sector * SECTOR + len(data)] = data

    def cluster(n, data):
        put(START + HEAP + (n - 2) * (CLUSTER // SECTOR), data)
    put(0, mbr(0xEE, 1, total - 1) if gpt else mbr(7, START, sectors))
    for sector, data in (gpt_table(total, sectors) if gpt else {}).items():
        put(sector, data)
    region = boot_region(sectors, clusters, root, used)
    put(START, region + region)
    put(START + FAT, struct.pack("<5I", 0xFFFFFFF8, 0xFFFFFFFF, *[0xFFFFFFFF] * 3))
    cluster(bitmap, ((1 << used) - 1).to_bytes((clusters + 7) // 8, "little"))
    cluster(capitals, table)
    cluster(root, directory)
    for _, content, first in placed:
        cluster(first, content)
    return bytes(out)
