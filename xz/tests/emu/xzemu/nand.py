# SPDX-License-Identifier: GPL-2.0-only
"""The NAND chip's cells as the machine maps them (xz-emu's `--nand`, read and written as the
machine runs): every page its 2048 data bytes then its 64 spare bytes, 64 pages a block, 2048
blocks, 276,824,064 bytes. The cases' image is a blank chip with a few pages of known bytes and
one block marked bad the way the chip's maker marks one, all in `bb1` (3 MiB to 4 MiB), which
nothing of the boot touches; the `ubi` partition is blank, and the utility image formats it
when it attaches it at boot."""

PAGE = 2048
SPARE = 64
RAW = PAGE + SPARE
PER_BLOCK = 64
BLOCKS = 2048
SIZE = BLOCKS * PER_BLOCK * RAW
BLOCK_BYTES = PER_BLOCK * PAGE

MARKS_AT = 0x300000  # bb1, by the tree
MARKS_BLOCK = MARKS_AT // BLOCK_BYTES
# pages with known bytes: (block, page in block)
MARKED = [(MARKS_BLOCK + 2, 5), (MARKS_BLOCK + 3, 63)]
# a factory bad block: 00h in the first spare byte of its first and second page (the datasheet)
BAD_BLOCK = MARKS_BLOCK + 1

# The page layout every client uses with this chip (gpmi-nand's for 2048 + 64, BCH 8 over 512):
# 10 metadata bytes, then four blocks of 512 data bytes each followed by its 13 parity bytes,
# then two unused bytes; physical byte 2048 (the bad-block mark) is swapped with the first
# metadata byte.
META = 10
CHUNK = 512
PARITY = 13
CHUNKS = 4


def row_of(block, page):
    return block * PER_BLOCK + page


def page_bytes(row):
    return bytes((row * 7 + i * 13 + (i >> 8)) & 0xFF for i in range(PAGE))


def spare_bytes(row):
    return b"\xff" + bytes((row + i * 3) & 0xFF for i in range(1, SPARE))


def make(path):
    blank = b"\xff" * (PER_BLOCK * RAW)
    with open(path, "wb") as f:
        for _ in range(BLOCKS):
            f.write(blank)
        for block, in_block in MARKED:
            row = row_of(block, in_block)
            f.seek(row * RAW)
            f.write(page_bytes(row) + spare_bytes(row))
        for in_block in (0, 1):
            f.seek(row_of(BAD_BLOCK, in_block) * RAW + PAGE)
            f.write(b"\x00")


def read_raw(path, row):
    with open(path, "rb") as f:
        f.seek(row * RAW)
        return f.read(RAW)


def write_raw(path, row, data):
    with open(path, "r+b") as f:
        f.seek(row * RAW)
        f.write(data)


def chunk_at(k):
    """Where data block k starts in a physical page."""
    return META + k * (CHUNK + PARITY)


def driver_view(physical):
    """A page as gpmi-nand hands it over raw (nanddump -n -o): the data picked out from
    between the parities, then the metadata, the four parities and the two unused bytes, the
    mark swap undone."""
    p = bytearray(physical)
    p[0], p[PAGE] = p[PAGE], p[0]
    data = b"".join(p[chunk_at(k):chunk_at(k) + CHUNK] for k in range(CHUNKS))
    parity = b"".join(p[chunk_at(k) + CHUNK:chunk_at(k) + CHUNK + PARITY] for k in range(CHUNKS))
    return bytes(data + p[:META] + parity + p[chunk_at(CHUNKS):])


def data_of(physical):
    """The data bytes of a page written with correction, where the layout puts them."""
    p = bytearray(physical)
    p[0], p[PAGE] = p[PAGE], p[0]
    return b"".join(p[chunk_at(k):chunk_at(k) + CHUNK] for k in range(CHUNKS))


def data_position(i):
    """The physical byte that holds data byte i, the swap included."""
    at = chunk_at(i // CHUNK) + i % CHUNK
    return 0 if at == PAGE else at
