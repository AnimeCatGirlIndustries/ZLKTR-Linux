# SPDX-License-Identifier: GPL-2.0-only
"""The emulator harness's own parts that need no machine: the frame check, the test root's
archive, the NAND page layout, the case table."""
import gzip
import io

import pytest
from xzemu import cli, guest, nand
from xzemu.cases import CASES
from xzemu.cases.links import crc16_x25, stamp


def test_check_matches_the_replies_the_emulator_documents():
    # xz-emu's interface document: the power controller's reply, switch on and off
    on = bytes.fromhex("0000000000000000000000000000000000000000000000000000000100000000c6340000")
    off = bytes.fromhex("0000000000000000000000000000000000000000000000000000000000000000cd700000")
    assert stamp(on[:32] + bytes(4)) == on
    assert stamp(off[:32] + bytes(4)) == off
    assert crc16_x25(b"123456789") == 0x906E  # the X-25 check value


def test_cpio_entries_are_newc_and_aligned():
    c = guest.Cpio()
    c.dir("bin")
    c.file("bin/x", b"abc")
    c.char("dev/console", 5, 1)
    data = c.bytes()
    assert data.startswith(b"070701") and len(data) % 4 == 0
    names = []
    at = 0
    while True:
        head = data[at:at + 110]
        size, namesize = int(head[54:62], 16), int(head[94:102], 16)
        name = data[at + 110:at + 110 + namesize - 1].decode()
        names.append(name)
        at += 110 + namesize
        at += -at % 4
        at += size + (-size % 4)
        if name == "TRAILER!!!":
            break
    assert names == ["bin", "bin/x", "dev/console", "TRAILER!!!"]
    assert gzip.decompress(gzip.compress(data, mtime=0)) == data
    assert io.BytesIO(data).read(6) == b"070701"


def test_page_layout_places_every_data_byte_once():
    positions = [nand.data_position(i) for i in range(nand.PAGE)]
    assert len(set(positions)) == nand.PAGE
    physical = bytearray(b"\xff" * nand.RAW)
    data = bytes(i & 0xFF for i in range(nand.PAGE))
    for i, p in enumerate(positions):
        physical[p] = data[i]
    assert nand.data_of(bytes(physical)) == data
    assert nand.driver_view(bytes(physical))[:nand.PAGE] == data


def test_cases_are_named_once_with_their_property():
    assert CASES and all(c.doc for c in CASES.values())
    assert cli.chosen(["link"]) == [n for n in CASES if n.startswith("link.")]
    with pytest.raises(SystemExit):
        cli.chosen(["no.such.case"])
