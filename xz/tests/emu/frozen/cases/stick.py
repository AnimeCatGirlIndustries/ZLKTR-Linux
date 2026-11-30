# SPDX-License-Identifier: GPL-3.0-only
"""A USB stick on the host port, through the kernel's own USB, storage and exFAT drivers:
plugged in while the program runs, read where a file says it is, slowed, written and ejected,
pulled in the middle of a write; and the image afterwards, checked on the host, is never
left damaged. This is the kernel's side: the stick is mounted by hand here, beside the
program's own mount of it; the program's mounting and pulling are the `disk` case's."""
import os, shutil, time
import stick

MOUNT = "/tmp/stick"
# what the deck writes: a few kilobytes at a time, by writing a new file and renaming it
ANALYSIS = bytes((i * 7 + 3) & 0xFF for i in range(4096))


def guest_frames(m, index, count=2):
    """`count` frames of position.wav starting at frame `index`, as the guest reads them."""
    _, out = m.ssh(f"dd if={MOUNT}/{stick.WAV_NAME} bs=1 skip={stick.WAV_HEADER + 4 * index} count={4 * count} 2>/dev/null | od -An -v -tx1")
    return bytes.fromhex("".join(out.split()))


def run(m):
    if not os.path.exists(stick.DEFAULT):
        stick.make()
    image = m.path("stick.img")
    shutil.copyfile(stick.DEFAULT, image)
    wav_size = stick.WAV_HEADER + 4 * stick.WAV_FRAMES

    _, version = m.ssh("fsck.exfat -V 2>&1 | head -n 1")
    _, others = m.ssh("for t in mkfs.exfat tune.exfat exfatlabel dump.exfat exfat2img; do command -v $t; done; true")
    m.check(f"stick: the image carries the stick's checker and no tool that formats one ({version or 'no fsck.exfat'})",
            version.startswith("exfatprogs version") and others == "")

    # ---- plugged in while the program runs ----
    m.check("stick: plugged in, the kernel finds a disk with one partition", m.stick_attach(image))
    _, out = m.ssh(f"cat /sys/block/sda/removable; mkdir -p {MOUNT} && mount -t exfat /dev/sda1 {MOUNT} && stat -c %s {MOUNT}/{stick.WAV_NAME}")
    m.check("stick: it is a removable disk, exFAT mounts, and the file is there whole", out.split() == ["1", str(wav_size)])
    spots = (0, 1, 65535, 65536, 7_000_000, stick.WAV_FRAMES - 2)
    wrong = [i for i in spots if guest_frames(m, i) != stick.frame_bytes(i) + stick.frame_bytes(i + 1)]
    m.check(f"stick: frames read at {len(spots)} places in the file are the frames that belong there"
            + "".join(f"; wrong at {i}" for i in wrong), not wrong)

    # ---- a slow stick ----
    m.stick_limit(stick.SLOW_READ_BPS)
    _, out = m.ssh(f"echo 3 > /proc/sys/vm/drop_caches; a=$(cut -d' ' -f1 /proc/uptime); "
                   f"dd if={MOUNT}/{stick.WAV_NAME} of=/dev/null bs=64k skip=100 count=64 2>/dev/null; "
                   "b=$(cut -d' ' -f1 /proc/uptime); echo $a $b")
    m.stick_limit(0)
    took = float(out.split()[1]) - float(out.split()[0]) if len(out.split()) == 2 else 0.0
    m.check(f"stick: slowed to {stick.SLOW_READ_BPS >> 20} MiB a second, reading 4 MiB takes about four seconds ({took:.1f} s)", 2.5 <= took <= 12)

    # ---- written the way the deck writes, then ejected ----
    with open(m.path("analysis.bin"), "wb") as f:
        f.write(ANALYSIS)
    with open(m.path("analysis.bin"), "rb") as f:
        m.ssh(f"cat > {MOUNT}/analysis.tmp && sync && mv {MOUNT}/analysis.tmp {MOUNT}/analysis.bin && sync && umount {MOUNT}", stdin=f)
    _, mounts = m.ssh("cat /proc/mounts")
    m.stick_pull()
    clean, text = stick.fsck(image)
    files = stick.ls(image)
    m.check(f"stick: after an eject (sync, unmount, then pulled) the file system is clean ({text.split(': ', 1)[-1]})",
            MOUNT not in mounts and clean)
    m.check("stick: the file written by rename is there whole, with no temporary file left",
            files.get("analysis.bin") == len(ANALYSIS) and "analysis.tmp" not in files
            and stick.read(image, "analysis.bin") == ANALYSIS and files.get(stick.WAV_NAME) == wav_size)

    # ---- pulled in the middle of a write ----
    m.check("stick: plugged in again, it is found again", m.stick_attach(image))
    m.ssh(f"mount -t exfat /dev/sda1 {MOUNT} && (dd if=/dev/zero of={MOUNT}/half.tmp bs=64k count=512 conv=fsync >/dev/null 2>&1 &) ; sleep 0.4")
    seen = len(m.console())
    m.stick_pull()
    time.sleep(3)
    _, out = m.ssh(f"test -b /dev/sda || echo gone; cat {MOUNT}/{stick.WAV_NAME} > /dev/null 2>&1 || echo unreadable; "
                   f"echo x > {MOUNT}/late.txt 2>/dev/null && sync {MOUNT}/late.txt 2>/dev/null; umount {MOUNT}; echo unmounted")
    m.check("stick: pulled while a write is in flight, the kernel reports the disconnect and the disk goes",
            "USB disconnect" in m.console()[seen:] and "gone" in out.split())
    m.check("stick: after the pull the file cannot be read, and the mount can be let go", out.split()[-2:] == ["unreadable", "unmounted"])
    clean, text = stick.fsck(image, repair=True)
    files = stick.ls(image)
    m.check(f"stick: the pulled stick is repairable to a clean file system ({text.split(': ', 1)[-1][:80]})", clean)
    m.check("stick: what was written and ejected before the pull is untouched; nothing written after the pull is on it",
            files.get("analysis.bin") == len(ANALYSIS) and stick.read(image, "analysis.bin") == ANALYSIS
            and files.get(stick.WAV_NAME) == wav_size and "late.txt" not in files)
