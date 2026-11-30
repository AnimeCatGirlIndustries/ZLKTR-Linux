# SPDX-License-Identifier: GPL-3.0-only
"""An empty UBI device with one volume, as the bytes of an MTD partition: what `ubinize`
makes, for a partition of the deck's chip (128 KiB blocks, 2048-byte pages, no sub-pages).
The emulator's NAND image gets its `settings` partition from here, so that the deck's own
storage plan (UBI attached by the command line, the volume mounted as UBIFS) finds what it
finds on a deck: a volume that is there. UBIFS makes its file system in an empty volume the
first time it is mounted.

    image(blocks, name) -> bytes     # blocks * 131072 bytes, to be written with error correction

The format is the Linux kernel's drivers/mtd/ubi/ubi-media.h: an erase-counter header in
the first page of every block; the volume table, twice, in a two-block internal volume
whose blocks carry a volume-identifier header in their second page. The volume is marked
to grow to the space there is when UBI first attaches (ubinize's autoresize)."""
import struct, zlib

BLOCK = 131072
PAGE = 2048
VID_OFFSET = PAGE
DATA_OFFSET = 2 * PAGE
LAYOUT_VOLUME = 0x7FFFEFFF
COMPAT_REJECT = 5
DYNAMIC = 1
AUTORESIZE = 1
VOLUMES = 128
RECORD = 172
# the smallest volume UBIFS takes is 17 blocks; the kernel grows it from here
FIRST_SIZE = 20
IMAGE_SEQ = 0x585A4E44


def _crc(data):
    """UBI's checksum: CRC-32 from all ones with no final inversion."""
    return ~zlib.crc32(data) & 0xFFFFFFFF


def _ec_header():
    head = struct.pack(">IB3xQIII32x", 0x55424923, 1, 0, VID_OFFSET, DATA_OFFSET, IMAGE_SEQ)
    return head + struct.pack(">I", _crc(head))


def _vid_header(volume, block_number, sequence):
    head = struct.pack(">IBBBBII4xIIII4xQ12x", 0x55424921, 1, DYNAMIC, 0, COMPAT_REJECT, volume, block_number,
                       0, 0, 0, 0, sequence)
    return head + struct.pack(">I", _crc(head))


def _record(blocks=0, name=b"", flags=0):
    body = struct.pack(">IIIBBH128sB23x", blocks, 1 if name else 0, 0, DYNAMIC if name else 0, 0, len(name), name, flags)
    return body + struct.pack(">I", _crc(body))


def image(blocks, name):
    """The partition: `blocks` erase blocks holding an empty UBI with the volume `name`."""
    name = name.encode()
    if not 0 < len(name) < 128 or blocks < FIRST_SIZE + 4:
        raise ValueError("a volume name of 1 to 127 bytes, and room for the volume")
    table = _record(FIRST_SIZE, name, AUTORESIZE) + _record() * (VOLUMES - 1)
    table += b"\xff" * (-len(table) % PAGE)
    out = bytearray(b"\xff" * (blocks * BLOCK))
    for b in range(blocks):
        out[b * BLOCK:b * BLOCK + 64] = _ec_header()
    for copy in (0, 1):
        at = copy * BLOCK
        out[at + VID_OFFSET:at + VID_OFFSET + 64] = _vid_header(LAYOUT_VOLUME, copy, copy)
        out[at + DATA_OFFSET:at + DATA_OFFSET + len(table)] = table
    return bytes(out)
