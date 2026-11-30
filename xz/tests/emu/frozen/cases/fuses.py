# SPDX-License-Identifier: GPL-3.0-only
"""Fuses and the temperature sensor: the kernel reads the machine's fuse words through its
own fuse driver, names the silicon revision the unit has, and its thermal driver binds on
the calibration word and reports the die's temperature from a measurement that finishes; a
warmer die reads warmer. Neither model refused anything."""
import struct

# The machine's part (emulator/machine/ocotp_dev.c) and its die (tempmon_dev.c), and what
# the kernel's formula makes of them:
# xz-emu's docs, reference/fuses-and-power-domains.md, section 4.3.
WORDS = {0x00: 0x20220003, 0x03: 0x2002001F, 0x04: 0x00620302, 0x0E: 0x5DC5287D}
DIE_COUNT = 1464
WARM_COUNT = 1437
C1, C2 = 526, 817581
OCOTP = ("no-register", "read-only", "write-without-unlock", "locked", "while-error", "programmed")
TEMPMON = ("no-register", "measure-powered-down", "alarm")


def millicelsius(count):
    return C2 - count * C1


def run(m):
    text = m.console()
    m.check("fuses: the kernel names the unit's silicon revision, 1.5", "i.MX6Q, silicon rev 1.5" in text)
    _, raw = m.ssh("od -An -v -tx1 /sys/bus/nvmem/devices/imx-ocotp0/nvmem | tr -d ' \\n'")
    data = bytes.fromhex(raw.strip()) if len(raw.strip()) == 1024 else b""
    words = struct.unpack("<128I", data) if data else ()
    m.check(f"fuses: the kernel's fuse driver reads 128 words, and they are the machine's part ({len(data)} bytes)",
            bool(words) and all(words[i] == WORDS.get(i, 0) for i in range(128)))
    _, zone = m.ssh("cat /sys/class/thermal/thermal_zone0/type /sys/class/thermal/thermal_zone0/temp")
    m.check(f"fuses: the thermal driver is bound and reports the die's temperature by its own formula ({' '.join(zone.split())})",
            zone.split() == ["imx_thermal_zone", str(millicelsius(DIE_COUNT))])
    m.qmp.cmd("qom-set", path="/machine/tempmon", property="die-count", value=WARM_COUNT)
    _, warm = m.ssh("cat /sys/class/thermal/thermal_zone0/temp")
    m.qmp.cmd("qom-set", path="/machine/tempmon", property="die-count", value=DIE_COUNT)
    _, again = m.ssh("cat /sys/class/thermal/thermal_zone0/temp")
    m.check(f"fuses: a warmer die reads warmer, and cools again ({warm.strip()}, {again.strip()})",
            warm.strip() == str(millicelsius(WARM_COUNT)) and again.strip() == str(millicelsius(DIE_COUNT)))
    counts = {f"ocotp.{n}": m.qmp.cmd("qom-get", path="/machine/ocotp", property="count-" + n) for n in OCOTP}
    counts.update({f"tempmon.{n}": m.qmp.cmd("qom-get", path="/machine/tempmon", property="count-" + n) for n in TEMPMON})
    moved = {k: v for k, v in counts.items() if v}
    measured = m.qmp.cmd("qom-get", path="/machine/tempmon", property="count-measured")
    m.check(f"fuses: neither model refused anything, and nothing was programmed ({measured} measurements)" + (f": {moved}" if moved else ""),
            not moved and measured > 0)
