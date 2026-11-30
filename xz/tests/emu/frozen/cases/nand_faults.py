# SPDX-License-Identifier: GPL-3.0-only
"""NAND faults, armed on the machine's chip model over QMP and met by the kernel's gpmi-nand
driver, UBI and UBIFS: a program that fails part way leaves a page the kernel cannot correct
and an error for the writer; a chip that stays busy is a timed-out read, and after a reset
of the machine the chip answers again; a block whose program and then erase fail under UBI is
marked bad on the chip and the file being written is whole; a power cut in the middle of a
UBIFS write (the machine resets, the chip keeps the torn page) costs nothing that was
synced before it. This case reboots the machine and leaves the models' counters moved, so
it is the last in the table."""
import time

from images.nand import nandimg
from tests.e2e.emulator.cases import nand, nand_ecc

PAGE = nandimg.PAGE_DATA
BLOCK = nandimg.PAGES_PER_BLOCK
REBOOT_TIMEOUT_S = 180


def arm(m, text):
    m.qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=text)


def armed(m):
    return m.qmp.cmd("qom-get", path="/machine/gpmi", property="fault")


def fired(m, kind):
    return m.qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-" + kind)


def run(m):
    image = m.path("nand.img")
    dev = nand.mtd(m, nand.WRITABLE)
    ubi_dev = nand.mtd(m, nand_ecc.UBI_PART)
    m.check(f"nand faults: the two writable partitions are there (mtd{dev}, mtd{ubi_dev})", None not in (dev, ubi_dev))
    if None in (dev, ubi_dev):
        return
    first = nand.WRITABLE_START // PAGE
    _, size = m.ssh(f"cat /sys/class/mtd/mtd{ubi_dev}/size")
    ubi_first = nand_ecc.UBI_START // PAGE
    ubi_last = ubi_first + int(size) // PAGE - 1
    data = bytes((i * 31 + (i >> 4) + 3) & 0xFF for i in range(PAGE))

    try:
        arm(m, "fail read 0")
        refused = False
    except RuntimeError:
        refused = True
    m.check("nand faults: a fault the model has not (a failed read) is refused, and nothing is armed", refused and armed(m) == "")

    # a program that fails with 300 bytes of the page in the cells
    row = first + 5 * BLOCK
    before = fired(m, "fail")
    failures = nand_ecc.mtd_stat(m, dev, "ecc_failures")
    arm(m, f"fail program {row} keep=300")
    rc, out = m.ssh(f"cat > /tmp/faultpage && nandwrite -s {5 * BLOCK * PAGE} /dev/mtd{dev} /tmp/faultpage 2>&1", stdin=nand.send(m, data))
    cells = nandimg.read_raw(image, row)
    m.check(f"nand faults: a program the chip fails is an error for the writer, with the part that was done in the cells ({out[-60:]!r})",
            rc != 0 and fired(m, "fail") == before + 1 and cells[300:] == b"\xff" * (nandimg.PAGE_RAW - 300)
            and cells[nandimg.META:300] == data[:300 - nandimg.META] and armed(m) == "")
    rc, got = nand_ecc.ecc_page(m, dev, 5 * BLOCK * PAGE)
    m.check(f"nand faults: read back, that page is uncorrectable (ecc_failures {failures} to {nand_ecc.mtd_stat(m, dev, 'ecc_failures')})",
            nand_ecc.mtd_stat(m, dev, "ecc_failures") > failures)

    # a chip that never comes back from one read. The driver gives up after a second and
    # leaves its DMA chain where it stopped; nothing ends that chain but a reset, because the
    # machine has no model of the controller's own busy time-out. So the chip is not let go
    # under the running kernel (the chain would then finish into a buffer the driver has
    # freed): the machine is reset, as a deck with a dead chip would be switched off and on.
    # docs/components/emulator/spec/README.md#nand-faults.
    row = first + 6 * BLOCK
    before = fired(m, "stuck")
    arm(m, f"stuck read {row}")
    start = time.time()
    _, timeouts = m.ssh("dmesg | grep -c 'DMA timeout'")
    rc, out = m.ssh(f"dd if=/dev/mtd{dev} of=/dev/null bs={PAGE} skip={6 * BLOCK} count=1 2>&1")
    _, log = m.ssh("dmesg | grep -c 'DMA timeout'")
    m.check(f"nand faults: a read the chip does not come back from times out in the driver and is an error for the reader "
            f"({time.time() - start:.1f} s, {out.splitlines()[0] if out else ''!r})",
            rc != 0 and fired(m, "stuck") == before + 1 and int(log or 0) > int(timeouts or 0))
    boots = m.boots()
    m.qmp.cmd("system_reset")
    up = m.wait_boot(boots, time.time() + REBOOT_TIMEOUT_S)
    if up:
        m.install_tools()
    rc, got = nand_ecc.ecc_page(m, dev, (6 * BLOCK + 1) * PAGE) if up else (1, b"")
    m.check("nand faults: after the machine is reset the chip answers and the driver reads", up and rc == 0 and got == b"\xff" * PAGE)
    if not up:
        return

    # under UBI: a program fails, then the erase of that block fails; UBI moves the data and
    # marks the block bad
    text = ("a file written while a block went bad under it\n" * 5000).encode()
    bad = nand_ecc.mtd_stat(m, ubi_dev, "bad_blocks")
    before = fired(m, "fail")
    # the device number is whatever UBI gives
    rc, n = m.ssh(f"/tmp/ubi attach {ubi_dev}")
    rc, out = m.ssh(f"{{ /tmp/ubi mkvol {n} faults 16777216 >/dev/null 2>&1; true; }} && mkdir -p /mnt/faults && "
                    f"mount -t ubifs ubi{n}:faults /mnt/faults 2>&1") if rc == 0 else (rc, n)
    m.check(f"nand faults: UBI attaches and a UBIFS volume mounts{'' if rc == 0 else ' (' + out[-200:] + ')'}", rc == 0)
    if rc != 0:
        return
    arm(m, f"fail program {ubi_first}-{ubi_last} skip=6; fail erase {ubi_first}-{ubi_last}")
    rc, out = m.ssh("cat > /mnt/faults/moved && sync && cat /mnt/faults/moved | cksum", stdin=nand.send(m, text))
    _, want = m.ssh("cksum", stdin=nand.send(m, text))
    deadline = time.time() + 20
    while time.time() < deadline and nand_ecc.mtd_stat(m, ubi_dev, "bad_blocks") == bad:
        time.sleep(1)
    now_bad = nand_ecc.mtd_stat(m, ubi_dev, "bad_blocks")
    m.check(f"nand faults: a program and then an erase fail under UBI: the file is whole and one more block is bad ({bad} to {now_bad})",
            rc == 0 and out.split()[:2] == want.split()[:2] and now_bad == bad + 1 and fired(m, "fail") == before + 2)
    marks = [b for b in range(ubi_first // BLOCK, (ubi_last + 1) // BLOCK)
             if nandimg.read_raw(image, b * BLOCK)[PAGE] != 0xFF]
    m.check(f"nand faults: the bad block is marked on the chip, in its first page's mark byte (block {marks})", len(marks) == now_bad)

    # power cut in the middle of a UBIFS write
    kept = ("synced before the power went\n" * 3000).encode()
    rc, _ = m.ssh("cat > /mnt/faults/kept && sync", stdin=nand.send(m, kept))
    _, want = m.ssh("cksum", stdin=nand.send(m, kept))
    boots = m.boots()
    before = fired(m, "cut")
    arm(m, "clear")
    # the environment goes too, as the stock U-Boot loses it when a save is interrupted:
    # the cells of its first sector, blanked in the image file under the running machine
    with open(image, "r+b") as f:
        f.seek(nandimg.ENV_AT // PAGE * nandimg.PAGE_RAW)
        f.write(b"\xff" * (nandimg.ENV_SECTOR // PAGE * nandimg.PAGE_RAW))
    arm(m, f"cut program {ubi_first}-{ubi_last} skip=8 keep=1000")
    m.ssh("dd if=/dev/urandom of=/mnt/faults/torn bs=65536 count=16 2>/dev/null; sync")
    up = m.wait_boot(boots, time.time() + REBOOT_TIMEOUT_S)
    m.check(f"nand faults: a power cut at a page program resets the machine and it boots again (fired {fired(m, 'cut') - before})",
            rc == 0 and up and fired(m, "cut") == before + 1 and armed(m) == "")
    if not up:
        return
    m.install_tools()
    rc, out = m.ssh(f"n=$(/tmp/ubi attach {ubi_dev}) && mkdir -p /mnt/faults && mount -t ubifs ubi$n:faults /mnt/faults && "
                    f"cat /mnt/faults/kept | cksum; r=$?; cat /mnt/faults/moved | cksum; umount /mnt/faults; /tmp/ubi detach $n; exit $r")
    sums = [l.split()[:2] for l in out.splitlines()]
    _, moved = m.ssh("cksum", stdin=nand.send(m, text))
    _, log = m.ssh("dmesg | grep -c -i 'UBIFS.*recovery'")
    m.check(f"nand faults: after it UBI attaches, UBIFS recovers ({log} recovery lines) and both files synced before the cut are whole",
            rc == 0 and sums == [want.split()[:2], moved.split()[:2]])
    _, address = m.ssh("cat /sys/class/net/eth0/address")
    _, record = m.ssh("cat /run/deck.identity")
    m.check(f"nand faults: with the environment gone the supervisor's record says so and it makes nothing up "
            f"({record.splitlines()}, eth0 {address})",
            record.splitlines() == ["missing no-environment"] and address != nandimg.IDENTITY["ethaddr"])
    m.check("nand faults: the program is up again with its links open", m.wait_program_links(20))
