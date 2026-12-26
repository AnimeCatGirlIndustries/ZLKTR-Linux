# SPDX-License-Identifier: GPL-2.0-only
"""NAND: the gpmi-nand driver on the machine's chip, its DMA engine and its BCH block, the
image's cells read and written from the host as the guest reads and writes them, and the chip's
faults (xz-emu's spec, NAND faults). The pages written are in `kernel_b`, which nothing of the
boot reads; `nand.fault-ubi-bad` leaves one block of `ubi` marked bad. The fault that needs a
reset (`nand.fault-busy`) is in resets.py."""
import base64
import time

from .. import nand, tree
from . import case

# Counters of the three models that move on a clean probe, and why.
EXPECTED = {
    ("gpmi", "count-empty-chip-select"): "the driver probes a second chip select, which is empty",
    ("gpmi", "chip-read-past-end"): "the driver reads eight ID bytes; the datasheet gives five",
    ("gpmi", "chip-feature-undefined"): "the driver asks for the block-protection feature, not valid with the chip's protection pin low",
}
APBH = ["count-" + n for n in ("no-register", "read-only", "no-device", "sense", "chain-too-long", "bus-error", "terminated")]
SCRATCH = "kernel_b"
FLAG_WRITEABLE = 0x400


def mtds(ctx):
    """name -> (number, offset, size, flags) of every MTD device."""
    out = ctx.m.out("for d in /sys/class/mtd/mtd[0-9]*; do case $d in *ro) continue;; esac; "
                    "echo ${d##*/mtd} $(cat $d/name $d/offset $d/size $d/flags); done")
    got = {}
    for line in out.splitlines():
        w = line.split()
        if len(w) == 5:
            got[w[1]] = (int(w[0]), int(w[2]), int(w[3]), int(w[4], 0))
    return got


def partitions(ctx):
    """The tree's NAND partitions: label -> (offset, size, read-only)."""
    out = {}
    for path, props in ctx.tree(ctx.boot):
        if "/partitions/partition@" in path and "label" in props:
            reg = tree.cells(props, "reg")
            out[tree.text(props, "label")] = (reg[0], reg[1], "read-only" in props)
    return out


def dump(ctx, number, offset, raw):
    """A page through the driver: raw with its spare bytes (-n -o), or corrected."""
    flags = "-n -o" if raw else ""
    out = ctx.m.out(f"nanddump {flags} -s {offset} -l {nand.PAGE} -f /tmp/page /dev/mtd{number} 2>/tmp/nanddump.err; base64 /tmp/page")
    return base64.b64decode(out)


def put(ctx, data, path="/tmp/page.in"):
    """A file of these bytes on the guest."""
    ctx.m.out(f"echo {base64.b64encode(data).decode()} | base64 -d > {path}")
    return path


def write_page(ctx, number, offset, data):
    put(ctx, data)
    return ctx.m.sh(f"nandwrite -s {offset} /dev/mtd{number} /tmp/page.in 2>&1")


def mtd_attr(ctx, number, name):
    return int(ctx.m.out(f"cat /sys/class/mtd/mtd{number}/{name}"))


def pattern(seed):
    return bytes((seed * 31 + i * 7 + (i >> 5)) & 0xFF for i in range(nand.PAGE))


def scratch(ctx, page):
    """(mtd number, offset in it, row on the chip) of a page of the scratch partition."""
    number, offset, _, _ = mtds(ctx)[SCRATCH]
    return number, page * nand.PAGE, offset // nand.PAGE + page


def flip(path, row, positions):
    raw = bytearray(nand.read_raw(path, row))
    for p in positions:
        raw[p] ^= 0x01
    nand.write_raw(path, row, bytes(raw))


@case("nand.identify")
def nand_identify(ctx):
    """gpmi-nand names the chip as the deck's part and sizes it."""
    log = ctx.m.console()
    ident = "Manufacturer ID: 0xc2, Chip ID: 0xda" in log and "nand: Macronix MX30LF2G18AC" in log
    size = "256 MiB, SLC, erase size: 128 KiB, page size: 2048, OOB size: 64" in log
    attrs = ctx.m.out("cd /sys/class/mtd/mtd0 && cat writesize oobsize erasesize ecc_strength ecc_step_size").split()
    ok = ident and size and attrs == ["2048", "64", "131072", "8", "512"]
    return ok, f"named the MX30LF2G18AC: {ident}; 256 MiB of 128 KiB blocks, 2048 + 64 pages: {size}; page, spare, block, strength, step: {attrs}"


@case("nand.partitions")
def nand_partitions(ctx):
    """The tree's partitions exist, at the tree's offsets and sizes, read-only where the tree
    says."""
    want, have = partitions(ctx), mtds(ctx)
    wrong = []
    for label, (offset, size, ro) in want.items():
        got = have.get(label)
        if got is None or got[1:3] != (offset, size) or bool(got[3] & FLAG_WRITEABLE) == ro:
            wrong.append(f"{label}: the tree {offset:#x}+{size:#x}{' ro' if ro else ''}, the kernel {got}")
    return not wrong and len(want) > 0, (f"{len(want)} partitions as the tree says: " + ", ".join(
        f"{k} {v[0]:#x}+{v[1]:#x}{' read-only' if v[2] else ''}" for k, v in want.items()) if not wrong else "; ".join(wrong))


@case("nand.bad-block")
def nand_bad_block(ctx):
    """The block the image marks bad is found bad."""
    number = mtds(ctx)["bb1"][0]
    bad = mtd_attr(ctx, number, "bad_blocks")
    at = nand.BAD_BLOCK * nand.BLOCK_BYTES
    said = f"Bad eraseblock {nand.BAD_BLOCK} at 0x{at:012x}" in ctx.m.console()
    return bad == 1 and said, f"bb1's bad blocks: {bad}; the driver says block {nand.BAD_BLOCK} is bad: {said}"


@case("nand.raw")
def nand_raw(ctx):
    """Raw pages read are the image's bytes in the driver's arrangement; a blank page is all
    ones."""
    number = mtds(ctx)["bb1"][0]
    seen = []
    ok = True
    for block, in_block in nand.MARKED:
        row = nand.row_of(block, in_block)
        got = dump(ctx, number, row * nand.PAGE - nand.MARKS_AT, raw=True)
        good = got == nand.driver_view(nand.page_bytes(row) + nand.spare_bytes(row))
        seen.append(f"block {block} page {in_block}: {good}")
        ok &= good
    blank = dump(ctx, number, 0, raw=True)
    ok &= blank == b"\xff" * nand.RAW
    return ok, "; ".join(seen) + f"; a blank page all ones: {blank == b'\xff' * nand.RAW}"


@case("nand.dma")
def nand_dma(ctx):
    """mxs-dma binds to the APBH model, which refuses nothing, and its interrupt has fired."""
    driver = ctx.m.out("basename $(readlink /sys/bus/platform/devices/110000.dma-controller/driver)")
    refused = {n: v for n in APBH if (v := ctx.m.qmp.get("/machine/apbh", n))}
    irq = ctx.m.out("grep mxs-dma /proc/interrupts").split()
    fired = len(irq) > 1 and irq[1].isdigit() and int(irq[1]) > 0
    return driver == "mxs-dma" and not refused and fired, f"bound to {driver}; refused {refused or 'nothing'}; interrupts {irq[1] if len(irq) > 1 else '-'}"


@case("nand.ecc-erased")
def nand_ecc_erased(ctx):
    """A blank page reads as erased: all ones, nothing corrected, no failure."""
    number, offset, _ = scratch(ctx, 60)
    before = (mtd_attr(ctx, number, "corrected_bits"), mtd_attr(ctx, number, "ecc_failures"))
    got = dump(ctx, number, offset, raw=False)
    after = (mtd_attr(ctx, number, "corrected_bits"), mtd_attr(ctx, number, "ecc_failures"))
    ok = got == b"\xff" * nand.PAGE and before == after
    return ok, f"all ones: {got == b'\xff' * nand.PAGE}; corrected bits and failures {before} then {after}"


@case("nand.ecc-layout")
def nand_ecc_layout(ctx):
    """A page written with correction is where the layout puts it: ten bytes of metadata,
    then each 512-byte block followed by its 13 bytes of parity."""
    number, offset, row = scratch(ctx, 1)
    data = pattern(1)
    rc, out = write_page(ctx, number, offset, data)
    raw = nand.read_raw(ctx.m.nand, row)
    placed = nand.data_of(raw) == data
    parities = [raw[nand.chunk_at(k) + nand.CHUNK:nand.chunk_at(k) + nand.CHUNK + nand.PARITY] for k in range(nand.CHUNKS)]
    parity_written = all(p != b"\xff" * nand.PARITY for p in parities)
    back = dump(ctx, number, offset, raw=False)
    ok = rc == 0 and placed and parity_written and back == data
    return ok, (f"written{'' if rc == 0 else ' (' + out + ')'}; in the image each block where the layout puts it: {placed}; "
                f"a parity written after each: {parity_written}; read back corrected: {back == data}")


def corrected_read(ctx, page, seed, flips_per_block, blocks):
    number, offset, row = scratch(ctx, page)
    data = pattern(seed)
    write_page(ctx, number, offset, data)
    positions = [nand.data_position(k * nand.CHUNK + 37 * i + 3) for k in blocks for i in range(flips_per_block)]
    flip(ctx.m.nand, row, positions)
    before = (mtd_attr(ctx, number, "corrected_bits"), mtd_attr(ctx, number, "ecc_failures"))
    got = dump(ctx, number, offset, raw=False)
    after = (mtd_attr(ctx, number, "corrected_bits"), mtd_attr(ctx, number, "ecc_failures"))
    return data, got, before, after, len(positions)


@case("nand.ecc-corrects")
def nand_ecc_corrects(ctx):
    """Up to eight flipped bits a block come back corrected and counted."""
    data, got, before, after, n = corrected_read(ctx, 2, 2, 8, range(nand.CHUNKS))
    ok = got == data and after[0] - before[0] == n and after[1] == before[1]
    return ok, f"{n} bits flipped in the cells, 8 in each block: read back whole {got == data}; corrected bits {before[0]} to {after[0]}, failures {before[1]} to {after[1]}"


@case("nand.ecc-uncorrectable")
def nand_ecc_uncorrectable(ctx):
    """Nine flipped bits in a block is an uncorrectable page, counted."""
    data, got, before, after, n = corrected_read(ctx, 3, 3, 9, [0])
    ok = got != data and after[1] == before[1] + 1
    return ok, f"9 bits flipped in the first block: the data not made up whole {got != data}; failures {before[1]} to {after[1]}"


@case("nand.fault-program")
def nand_fault_program(ctx):
    """A program that fails part way gives the writer an error."""
    m = ctx.m
    number, offset, row = scratch(ctx, 4)
    m.qmp.set("/machine/gpmi", "fault", f"fail program {row} keep=1000")
    fired = m.qmp.get("/machine/gpmi", "fault-fired-fail")
    rc, out = write_page(ctx, number, offset, pattern(4))
    now = m.qmp.get("/machine/gpmi", "fault-fired-fail")
    m.qmp.set("/machine/gpmi", "fault", "clear")
    ok = rc != 0 and now == fired + 1
    return ok, f"nandwrite exit {rc} ({' '.join(out.split())[:120]}); the fault fired {now - fired} times"


@case("nand.fault-ubi-bad")
def nand_fault_ubi_bad(ctx):
    """A block whose program and erase fail under UBI is marked bad, and UBI keeps the data:
    the faults persist on that block, so the result does not depend on UBI's pending work."""
    m = ctx.m
    parts = mtds(ctx)
    number, part_offset = parts["ubi"][0], parts["ubi"][1]
    vol = m.out("xzt ubi mkvol /dev/ubi0 xzemu 1048576")
    if not vol.startswith("vol "):
        return False, f"no volume made: {vol}"
    vid = int(vol.split()[1])
    dev = f"/dev/ubi0_{vid}"
    m.out(f"xzt ubi direct {dev}; xzt ubi write {dev} 0 0x5a 2048")
    # the block UBI put the volume's first LEB on: its VID header, page 1, names the volume and LEB 0
    first = part_offset // nand.BLOCK_BYTES
    block = None
    for b in range(first, nand.BLOCKS):
        raw = nand.read_raw(m.nand, nand.row_of(b, 1))
        hdr = nand.data_of(raw)[:16]
        if hdr[:4] == b"UBI!" and int.from_bytes(hdr[8:12], "big") == vid and int.from_bytes(hdr[12:16], "big") == 0:
            block = b
            break
    if block is None:
        m.out(f"xzt ubi rmvol /dev/ubi0 {vid}")
        return False, "the volume's LEB 0 is on no block of the image"
    # the erase fails on the whole block, the program on the page the next write goes to
    # (LEB offset 2048: the PEB's data starts two pages in), so the bad-block mark can still
    # be written: a block gone bad, not a dead chip
    rows = f"{nand.row_of(block, 0)}-{nand.row_of(block, nand.PER_BLOCK - 1)}"
    page = nand.row_of(block, 3)
    bad_before = (int(m.out("cat /sys/class/ubi/ubi0/bad_peb_count")), mtd_attr(ctx, number, "bad_blocks"))
    fired = m.qmp.get("/machine/gpmi", "fault-fired-fail")
    m.qmp.set("/machine/gpmi", "fault", f"fail program {page} times=always;fail erase {rows} times=always")
    wrote = m.out(f"xzt ubi write {dev} 2048 0xa5 2048")
    deadline = time.time() + 30
    while time.time() < deadline and int(m.out("cat /sys/class/ubi/ubi0/bad_peb_count")) == bad_before[0]:
        ctx.m.passes(0.5)
    bad_after = (int(m.out("cat /sys/class/ubi/ubi0/bad_peb_count")), mtd_attr(ctx, number, "bad_blocks"))
    now = m.qmp.get("/machine/gpmi", "fault-fired-fail")
    m.qmp.set("/machine/gpmi", "fault", "clear")
    data = base64.b64decode(m.out(f"dd if={dev} bs=2048 count=2 2>/dev/null | base64"))
    kept = data == b"\x5a" * 2048 + b"\xa5" * 2048
    log = m.out("dmesg | grep ubi0 | tail -12")
    m.out(f"xzt ubi rmvol /dev/ubi0 {vid}")
    marked = f"mark PEB {block - first} as bad" in log and "cannot mark" not in log and "read-only" not in log
    ok = wrote == "ok" and bad_after[0] == bad_before[0] + 1 and bad_after[1] == bad_before[1] + 1 and kept and marked
    return ok, (f"LEB 0 on block {block} (PEB {block - first}); a program and an erase there fail always; the second page's "
                f"write {wrote}; UBI's bad PEBs {bad_before[0]} to {bad_after[0]}, ubi's bad blocks {bad_before[1]} to {bad_after[1]}; "
                f"faults fired {now - fired}; the data kept whole {kept}; the log names the PEB bad: {marked}")
