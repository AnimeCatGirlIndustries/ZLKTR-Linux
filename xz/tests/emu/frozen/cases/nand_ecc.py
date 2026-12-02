# SPDX-License-Identifier: GPL-3.0-only
"""NAND with error correction, through the kernel's gpmi-nand driver and the machine's BCH
model: a blank page reads as erased; a page written with error correction is on the chip
where the layout puts it, with a parity after each block; bits flipped in the image file
come back corrected and counted, up to the code's strength of eight a block; nine in a block
is an uncorrectable page, counted by the kernel and handed over as read; UBI formats a partition, a UBIFS volume on it keeps a file across
a detach and an attach. The parity itself is checked against an independent implementation
in the host tests and against the unit's raw pages (xz-emu's docs, reference/nand/unit.md,
"Against the unit's raw pages"), not here."""
import nandimg
from cases import nand

PAGE = nandimg.PAGE_DATA
UBI_PART = "ubi"
UBI_START = 0x1900000
# changed in the copy: a utility image attaches the ubi partition at boot (5a9f3a9d); the case
# detaches it first so its own attach finds the partition free
DETACH = "for d in /sys/class/ubi/ubi[0-9]*; do [ -e $d ] && /tmp/ubi detach ${d##*ubi}; done; "


def stats(m):
    names = ("pages-decoded", "pages-encoded", "blocks-clean", "blocks-corrected", "bits-corrected",
             "blocks-uncorrectable", "blocks-erased")
    return {n: m.qmp.cmd("qom-get", path="/machine/gpmi", property="bch-stat-" + n) for n in names}


def ecc_page(m, dev, offset):
    """A page read with error correction: (exit status, its 2048 bytes)."""
    rc, hexed = m.ssh(f"nanddump -s {offset} -l {PAGE} -f - /dev/mtd{dev} 2>/dev/null | od -An -v -tx1")
    return rc, bytes.fromhex("".join(hexed.split()))


def flip(path, row, bits):
    """Flip bits of a page in the image file: `bits` are bit numbers within its 2112 bytes."""
    with open(path, "r+b") as f:
        for bit in bits:
            f.seek(row * nandimg.PAGE_RAW + bit // 8)
            byte = f.read(1)[0]
            f.seek(-1, 1)
            f.write(bytes([byte ^ (1 << (bit % 8))]))


def mtd_stat(m, dev, name):
    return int(m.ssh(f"cat /sys/class/mtd/mtd{dev}/{name}")[1])


def run(m):
    image = m.path("nand.img")
    dev = nand.mtd(m, nand.WRITABLE)
    ubi_dev = nand.mtd(m, UBI_PART)
    m.check(f"nand ecc: the two writable partitions are there (mtd{dev}, mtd{ubi_dev})", None not in (dev, ubi_dev))
    if None in (dev, ubi_dev):
        return
    first_row = nand.WRITABLE_START // PAGE

    # a page never programmed
    before = stats(m)
    rc, got = ecc_page(m, dev, 20 * PAGE)
    after = stats(m)
    m.check("nand ecc: a blank page reads as all ones, its four blocks reported erased",
            rc == 0 and got == b"\xff" * PAGE and after["blocks-erased"] - before["blocks-erased"] >= 4)

    # written with error correction: where the layout puts it
    row = first_row + 10
    data = bytes((i * 29 + (i >> 5) + 7) & 0xFF for i in range(PAGE))
    rc, out = m.ssh(f"cat > /tmp/eccpage && nandwrite -s {10 * PAGE} /dev/mtd{dev} /tmp/eccpage 2>&1", stdin=nand.send(m, data))
    cells = nandimg.read_raw(image, row)
    placed = all(cells[nandimg.META + k * (nandimg.CHUNK + nandimg.PARITY):][:nandimg.CHUNK] ==
                 bytes(_swapped(data))[k * nandimg.CHUNK:(k + 1) * nandimg.CHUNK] for k in range(nandimg.CHUNKS))
    parities = [cells[nandimg.META + k * (nandimg.CHUNK + nandimg.PARITY) + nandimg.CHUNK:][:nandimg.PARITY]
                for k in range(nandimg.CHUNKS)]
    m.check(f"nand ecc: a page written with error correction is on the chip in four blocks, each followed by 13 parity bytes{'' if rc == 0 else ' (' + out + ')'}",
            rc == 0 and placed and all(p != b"\xff" * nandimg.PARITY for p in parities) and len(set(parities)) == 4
            and cells[2110:] == b"\xff\xff")
    rc, got = ecc_page(m, dev, 10 * PAGE)
    m.check("nand ecc: it reads back", rc == 0 and got == data)

    # wrong bits, put there from outside: corrected and counted
    corrected = mtd_stat(m, dev, "corrected_bits")
    before = stats(m)
    block1 = (nandimg.META + nandimg.CHUNK + nandimg.PARITY) * 8
    flip(image, row, [block1 + 11, block1 + 1900, block1 + 4100])          # three in the second block, one in its parity
    flip(image, row, [nandimg.META * 8 + 5])                                # one in the first
    rc, got = ecc_page(m, dev, 10 * PAGE)
    after = stats(m)
    m.check(f"nand ecc: four wrong bits in the cells come back corrected and the kernel counts them "
            f"(corrected_bits {corrected} to {mtd_stat(m, dev, 'corrected_bits')})",
            rc == 0 and got == data and after["bits-corrected"] - before["bits-corrected"] == 4
            and mtd_stat(m, dev, "corrected_bits") - corrected == 4)

    # the code's limit: eight in a block still corrected
    block3 = (nandimg.META + 3 * (nandimg.CHUNK + nandimg.PARITY)) * 8
    flip(image, row, [block3 + 97 * i + 3 for i in range(8)])
    rc, got = ecc_page(m, dev, 10 * PAGE)
    m.check("nand ecc: eight wrong bits in one block are corrected", rc == 0 and got == data)
    # a ninth: the page cannot be corrected, and the kernel says so
    failures = mtd_stat(m, dev, "ecc_failures")
    flip(image, row, [block3 + 3001])
    rc, got = ecc_page(m, dev, 10 * PAGE)
    wrong = sum(bin(a ^ b).count("1") for a, b in zip(got, data))
    # the kernel's MTD character device hands the page over as read and counts the failure
    m.check(f"nand ecc: nine in one block is an uncorrectable page: ecc_failures rises ({failures} to "
            f"{mtd_stat(m, dev, 'ecc_failures')}) and the block comes back as read, {wrong} data bits wrong",
            mtd_stat(m, dev, "ecc_failures") > failures and len(got) == PAGE and 0 < wrong <= 9
            and got[:3 * nandimg.CHUNK] == data[:3 * nandimg.CHUNK])

    # UBI on a blank partition, a volume, a file system, a file; then all of it again
    text = "the deck's storage plan, on the emulated chip\n" * 400
    # the device number is whatever UBI gives
    rc, out = m.ssh(f"{DETACH}n=$(/tmp/ubi attach {ubi_dev}) && /tmp/ubi mkvol $n check 16777216 && mkdir -p /mnt/ubi && "
                    f"mount -t ubifs ubi$n:check /mnt/ubi && cat > /mnt/ubi/file && sync && umount /mnt/ubi && /tmp/ubi detach $n 2>&1",
                    stdin=nand.send(m, text.encode()))
    m.check(f"nand ecc: UBI attaches the blank partition, a volume is made, UBIFS mounts and takes a file{'' if rc == 0 else ' (' + out[-300:] + ')'}", rc == 0)
    head = nandimg.read_raw(image, UBI_START // PAGE)
    m.check("nand ecc: the partition's first block now starts with UBI's header, in the image file",
            head[nandimg.META:nandimg.META + 4] == b"UBI#")
    rc, out = m.ssh(f"{DETACH}n=$(/tmp/ubi attach {ubi_dev}) && mount -t ubifs ubi$n:check /mnt/ubi && cat /mnt/ubi/file; "
                    f"r=$?; umount /mnt/ubi; /tmp/ubi detach $n; exit $r")
    m.check("nand ecc: detached and attached again, the file is there whole", rc == 0 and out.strip() == text.strip())
    _, log = m.ssh("dmesg | grep -E 'ubi[0-9]+ (error|warning)|UBIFS (error|warning)' | head -5")
    m.check("nand ecc: UBI and UBIFS logged no error" + (f": {log}" if log else ""), not log)

    counts, surprises = nand.refusals(m)
    s = stats(m)
    m.check(f"nand ecc: the models refused nothing ({s['pages-decoded']} pages decoded, {s['pages-encoded']} encoded, "
            f"{s['bits-corrected']} bits corrected, {s['blocks-uncorrectable']} blocks uncorrectable)" + (f": {surprises}" if surprises else ""),
            not surprises)


def _swapped(data):
    """The data as the driver arranges it before it is encoded: its byte 1999 goes to the
    first metadata byte (which nandwrite leaves as ones) so that the physical byte 2048,
    the bad-block mark, stays ones. So on the chip that data byte reads 0xff."""
    out = bytearray(data)
    out[1999] = 0xFF
    return out
