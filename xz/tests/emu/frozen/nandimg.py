# SPDX-License-Identifier: GPL-3.0-only
"""The emulated NAND chip's cells as a file: what the machine's chip model maps
(emulator/machine/gpmi_dev.c, property "image"). Every page is its 2048 data bytes followed
by its 64 spare bytes, pages in address order: 2048 blocks of 64 pages, 276,824,064 bytes.

    uv run --project xz xz/tests/emu/frozen/nandimg.py <path>     # write the check's image

The check's image is a blank chip with a few pages of known bytes, one block marked bad the
way the chip's maker marks one, the `settings` partition as a deck has it: UBI with an
empty volume named `settings` (ubiimg.py), and in the `env` partition a U-Boot environment
holding the machine's identity (IDENTITY: an Ethernet address and a serial number that are
no deck's); both written error-corrected (nandpack.py). The
marked pages are not error-corrected data: they are for the raw paths. `page(row)` and
`spare(row)` give what a marked page holds on the chip; `driver_view` gives what the
kernel's driver shows of a page read raw."""
import os, struct, sys, zlib

import nandpack, ubiimg

PAGE_DATA = 2048
PAGE_SPARE = 64
PAGE_RAW = PAGE_DATA + PAGE_SPARE
PAGES_PER_BLOCK = 64
BLOCKS = 2048
SIZE = BLOCKS * PAGES_PER_BLOCK * PAGE_RAW

# The partition the image's own marks are in: the second of the stock table, 1 MiB after the
# 3 MiB of `boot`. Not `boot`: on a machine started from the boot ROM that partition holds
# a unit's own pages (docs/components/emulator/spec/README.md, "The check").
MARKS_PARTITION = "bb1"
MARKS_AT = 0x300000
MARKS_BLOCK = MARKS_AT // (PAGES_PER_BLOCK * PAGE_DATA)
# Pages with known bytes: (block, page in block). The first two are in the marks' partition;
# the last is the chip's last page.
MARKED = [(MARKS_BLOCK + 2, 5), (MARKS_BLOCK + 3, 63), (BLOCKS - 1, PAGES_PER_BLOCK - 1)]
# A block marked bad as the datasheet says a factory bad block is: 00h in the first spare
# byte of its first and second page. In the marks' partition.
BAD_BLOCK = MARKS_BLOCK + 1
# The deck's `settings` partition (the stock table's seventh): where it starts, its blocks.
SETTINGS_AT = 0x3700000
SETTINGS_BLOCKS = 80
# The `env` partition (the third): one 128 KiB sector of U-Boot environment at its start.
ENV_AT = 0x400000
ENV_SECTOR = 0x20000
# The emulated machine's identity: a locally administered address, and a serial no deck has.
# docs/components/supervisor/spec/README.md#identity.
IDENTITY = {"ethaddr": "02:58:5a:45:4d:55", "serial_num": "EMULATOR0001"}


def environment(values):
    """One U-Boot environment sector holding `values`: a little-endian CRC-32 of the rest,
    then name=value strings, each ended by a zero byte."""
    body = (b"".join(f"{k}={v}\0".encode() for k, v in values.items()) + b"\0").ljust(ENV_SECTOR - 4, b"\0")
    return struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF) + body


def row_of(block, page):
    return block * PAGES_PER_BLOCK + page


def page(row):
    """The 2048 data bytes of a marked page: a pattern that names the page."""
    return bytes((row * 7 + i * 13 + (i >> 8)) & 0xFF for i in range(PAGE_DATA))


def spare(row):
    """Its 64 spare bytes. The first is 0xff: the block is good."""
    return b"\xff" + bytes((row + i * 3) & 0xFF for i in range(1, PAGE_SPARE))


def make(path, variables=None):
    """The emulator's chip. `variables` is the environment its `env` partition holds; without it,
    the identity alone."""
    blank_block = b"\xff" * (PAGES_PER_BLOCK * PAGE_RAW)
    with open(path, "wb") as f:
        for _ in range(BLOCKS):
            f.write(blank_block)
        for block, in_block in MARKED:
            row = row_of(block, in_block)
            f.seek(row * PAGE_RAW)
            f.write(page(row) + spare(row))
        for in_block in (0, 1):
            f.seek(row_of(BAD_BLOCK, in_block) * PAGE_RAW + PAGE_DATA)
            f.write(b"\x00")
    nandpack.pack(path, SETTINGS_AT, ubiimg.image(SETTINGS_BLOCKS, "settings"))
    nandpack.pack(path, ENV_AT, environment(variables or dict(bootdelay="0", **IDENTITY)))


# The page layout the deck's chip is used with, by every client (the unit's boot control
# block states it): 10 metadata bytes, then four blocks of 512 data bytes each followed by
# 13 parity bytes (BCH strength 8), then two unused bytes. The bad-block mark, physical
# byte 2048, falls inside the last block's data, so the drivers swap it with the first
# metadata byte.
META = 10
CHUNK = 512
PARITY = 13
CHUNKS = 4


def driver_view(physical):
    """A page as mainline's gpmi-nand hands it over for a raw read (nanddump -n -o): the
    2048 data bytes picked out from between the parity, then 64 spare bytes that are the
    metadata, the four parities and the two unused bytes; with the mark swap undone."""
    p = bytearray(physical)
    p[0], p[PAGE_DATA] = p[PAGE_DATA], p[0]
    data, parity = b"", b""
    for k in range(CHUNKS):
        at = META + k * (CHUNK + PARITY)
        data += p[at:at + CHUNK]
        parity += p[at + CHUNK:at + CHUNK + PARITY]
    return bytes(data + p[:META] + parity + p[META + CHUNKS * (CHUNK + PARITY):])


def physical_of(data, spare_view):
    """The inverse: the bytes on the chip after a raw write of this data and spare view
    (nandwrite -n writes the data with a spare view of all ones)."""
    p = bytearray(PAGE_RAW)
    p[:META] = spare_view[:META]
    for k in range(CHUNKS):
        at = META + k * (CHUNK + PARITY)
        p[at:at + CHUNK] = data[k * CHUNK:(k + 1) * CHUNK]
        p[at + CHUNK:at + CHUNK + PARITY] = spare_view[META + k * PARITY:META + (k + 1) * PARITY]
    p[META + CHUNKS * (CHUNK + PARITY):] = spare_view[META + CHUNKS * PARITY:]
    p[0], p[PAGE_DATA] = p[PAGE_DATA], p[0]
    return bytes(p)


def read_raw(path, row):
    """The 2112 bytes of a page as the file holds them now."""
    with open(path, "rb") as f:
        f.seek(row * PAGE_RAW)
        return f.read(PAGE_RAW)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    make(sys.argv[1])
    print(f"{sys.argv[1]}: {SIZE} bytes")
