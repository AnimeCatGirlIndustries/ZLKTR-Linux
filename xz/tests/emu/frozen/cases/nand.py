# SPDX-License-Identifier: GPL-3.0-only
"""NAND, without error correction: the kernel's gpmi-nand driver identifies the machine's chip
model as the deck's part and sizes it, finds the device tree's partitions, and finds the one
block the image marks bad; raw pages read through the driver are the image's bytes, in the
driver's arrangement of them (the image's marked pages and its bad block are in the
partition after `boot`, `bb1`: `boot` is a unit's own when the machine starts from the ROM); a page programmed raw is in the image file where the layout
puts it. Nothing the three models did was refused, bar what the
driver's probing is known to provoke. Error-corrected pages are the `nand_ecc` case's."""
from images.nand import nandimg

# counters that are not zero after a clean probe, and why
EXPECTED = {
    ("gpmi", "count-empty-chip-select"): "the driver probes a second chip select, which is empty",
    ("gpmi", "chip-read-past-end"): "the driver reads eight ID bytes; the datasheet gives five",
    ("gpmi", "chip-feature-undefined"): "the driver asks for the block-protection feature, not valid with the chip's protection pin low",
}
GPMI = ["count-" + n for n in ("no-register", "read-only", "cpu-driven", "run-while-held", "ecc-failed", "ecc-setup",
                               "read-and-compare", "word-length", "read-of-latch", "command-abandoned",
                               "data-without-command", "pio-beyond", "empty-chip-select")]
CHIP = ["chip-" + n for n in ("unknown-command", "unimplemented-command", "out-of-sequence", "command-while-busy",
                              "stray-address", "stray-write", "stray-read", "read-past-end", "write-past-end",
                              "address-reserved-bits", "address-out-of-range", "write-protected",
                              "program-out-of-order", "program-over-limit", "feature-undefined",
                              "no-reset-after-power-on")]
BCH = ["bch-" + n for n in ("no-register", "read-only", "memory-to-memory", "layout-refused", "run-while-held",
                            "short-page", "bus-error", "completion-pending")]
APBH = ["count-" + n for n in ("no-register", "read-only", "no-device", "sense", "chain-too-long", "bus-error", "terminated")]
# the partition the emulator's tree leaves writable for single pages, and where it starts
WRITABLE = "bb1"
WRITABLE_START = 0x300000


def mtd(m, label):
    """The number of the MTD partition with this label, or None."""
    _, text = m.ssh("cat /proc/mtd")
    for line in text.splitlines():
        if line.endswith(f'"{label}"'):
            return int(line.split(":")[0][3:])
    return None


def raw_page(m, dev, offset):
    """A page and its spare bytes, read through the driver with no error correction."""
    _, hexed = m.ssh(f"nanddump -n -o -s {offset} -l {nandimg.PAGE_DATA} -f - /dev/mtd{dev} 2>/dev/null | od -An -v -tx1")
    return bytes.fromhex("".join(hexed.split()))


def run(m):
    log = m.console()
    m.check("nand: the driver identifies the chip as the deck's part (Macronix MX30LF2G18AC)",
            "Manufacturer ID: 0xc2, Chip ID: 0xda" in log and "nand: Macronix MX30LF2G18AC" in log)
    m.check("nand: 256 MiB, 128 KiB blocks, 2048-byte pages, 64 spare bytes",
            "256 MiB, SLC, erase size: 128 KiB, page size: 2048, OOB size: 64" in log)
    # the image's marked pages and its bad block are in one partition
    marks = nandimg.MARKS_PARTITION
    marked, writable, last = mtd(m, marks), mtd(m, WRITABLE), mtd(m, "bbt")
    m.check(f"nand: the device tree's partitions are there (boot is mtd{mtd(m, 'boot')}, {marks} mtd{marked}, {WRITABLE} mtd{writable}, bbt mtd{last})",
            None not in (mtd(m, "boot"), marked, writable, last))
    if None in (marked, writable, last):
        return
    _, attrs = m.ssh(f"cd /sys/class/mtd/mtd{marked} && cat writesize oobsize erasesize ecc_strength ecc_step_size bad_blocks")
    m.check(f"nand: page 2048, spare 64, block 131072, the layout's strength 8 over 512 bytes, one bad block in {marks} ({attrs.split()})",
            attrs.split() == ["2048", "64", "131072", "8", "512", "1"])

    # raw pages through the driver are the image's bytes
    for block, in_block in nandimg.MARKED[:2]:
        row = nandimg.row_of(block, in_block)
        got = raw_page(m, marked, row * nandimg.PAGE_DATA - nandimg.MARKS_AT)
        m.check(f"nand: block {block} page {in_block} read raw is the image's page and spare bytes, as the driver arranges them",
                got == nandimg.driver_view(nandimg.page(row) + nandimg.spare(row)))
    block, in_block = nandimg.MARKED[2]
    row = nandimg.row_of(block, in_block)
    got = raw_page(m, last, 0x100000 - nandimg.PAGE_DATA)
    m.check("nand: so is the chip's last page", got == nandimg.driver_view(nandimg.page(row) + nandimg.spare(row)))
    got = raw_page(m, marked, 0)
    m.check("nand: a blank page reads all ones", got == b"\xff" * nandimg.PAGE_RAW)

    # a raw program lands in the image file; the spare bytes it did not write stay
    row = (WRITABLE_START // nandimg.PAGE_DATA) + 3
    before = nandimg.read_raw(m.path("nand.img"), row)
    data = bytes((i * 11 + 5) & 0xFF for i in range(nandimg.PAGE_DATA))
    rc, out = m.ssh(f"cat > /tmp/nandpage && nandwrite -n -s {3 * nandimg.PAGE_DATA} /dev/mtd{writable} /tmp/nandpage 2>&1", stdin=_bytes(m, data))
    after = nandimg.read_raw(m.path("nand.img"), row)
    m.check(f"nand: a page programmed raw is in the image file, each block of it where the layout puts it{'' if rc == 0 else ' (' + out + ')'}",
            rc == 0 and before == b"\xff" * nandimg.PAGE_RAW and after == nandimg.physical_of(data, b"\xff" * nandimg.PAGE_SPARE))
    m.check("nand: and reads back the same through the driver",
            raw_page(m, writable, 3 * nandimg.PAGE_DATA) == data + b"\xff" * nandimg.PAGE_SPARE)

    counts, surprises = refusals(m)
    m.check("nand: the models refused nothing" + (f": {surprises}" if surprises else
            f" (noted: {counts[('gpmi', 'count-empty-chip-select')]} commands to the empty chip select, "
            f"{counts[('gpmi', 'chip-read-past-end')]} reads past the ID's last byte, "
            f"{counts[('gpmi', 'chip-feature-undefined')]} get of the block-protection feature)"), not surprises)
    _, irqs = m.ssh("grep mxs-dma /proc/interrupts")
    m.check("nand: the DMA engine's interrupt is the driver's and has fired", "mxs-dma" in irqs and int(irqs.split()[1]) > 0)


def refusals(m):
    """Every counter of the three models, and those that moved without a known reason."""
    counts = {}
    for dev, names in (("gpmi", GPMI + CHIP + BCH), ("apbh", APBH)):
        for n in names:
            counts[(dev, n)] = m.qmp.cmd("qom-get", path="/machine/" + dev, property=n)
    surprises = {f"{d}.{n}": v for (d, n), v in counts.items() if v and (d, n) not in EXPECTED}
    return counts, surprises


def send(m, data):
    """`data` as a file open for reading: what m.ssh takes as stdin."""
    return _bytes(m, data)


def _bytes(m, data):
    """A file holding `data`, open for reading: what m.ssh takes as stdin."""
    path = m.path("nandpage.bin")
    with open(path, "wb") as f:
        f.write(data)
    return open(path, "rb")
