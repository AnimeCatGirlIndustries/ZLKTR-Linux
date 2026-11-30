# SPDX-License-Identifier: GPL-3.0-only
"""Devices: the four ECSPI controllers, the five microcontrollers on them each with its node,
the display and input stand-ins, and every link answering as the program reads it."""
from tests.e2e.emulator.lib import MCUS, LABELS


def run(m):
    _, out = m.ssh("ls /sys/class/spi_master /sys/bus/spi/devices; ls /dev/dri /dev/input")
    have = out.split()
    m.check("four ECSPI controllers", all(f"spi{n}" in have for n in (1, 2, 3, 4)))
    m.check("five microcontroller devices on them", all(x[1] in have for x in MCUS))
    m.check("display and input stand-ins", "card0" in have and "event0" in have)
    _, out = m.ssh("ls /dev/mcu-*")
    s = m.stats()
    m.check("a node per microcontroller, each answering as the program reads its state",
            all(f"/dev/mcu-{l}" in out for l in LABELS) and all(s.get(f"mcu.{l}.answering") == "1" for l in LABELS))
