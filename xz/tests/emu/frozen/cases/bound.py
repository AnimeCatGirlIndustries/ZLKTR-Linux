# SPDX-License-Identifier: GPL-3.0-only
"""Drivers: every device the emulator's tree enables is bound to a driver on the running test
kernel, except those listed here with the reason; and, without booting it, every device the
deck's tree enables has a driver in the release kernel (the kernel project's drivers.json for
the release variant, which its build writes)."""
import json, os
from tests.e2e.emulator.lib import ROOT

# what the kernel project's build found for the release kernel and the deck's tree:
# xz-linux/xz/drivers.py, written per variant as drivers.json
DRIVERS = os.path.join(ROOT, "build", "kernel", "release", "drivers.json")

# Devices that are enabled and have no driver bound on the machine, by one of their
# compatible strings, and why. Three kinds. An entry that matches no unbound device fails the
# case, so the table stays true.
#
# 1. No driver binds by nature: the kernel uses them another way.
BY_NATURE = {
    "simple-bus": "a bus: its children are the devices",
    "syscon": "a block of registers other drivers reach by reference (anatop, SNVS, the pad controller's general registers)",
    "fsl,imx6q-gpt": "the system timer: set up by the kernel's early timer code",
    "arm,cortex-a9-twd-timer": "the per-CPU timer: the same",
    "arm,pl310-cache": "the level-2 cache controller: set up by the architecture code",
}
# 2. Unused by the deck, with no driver in either kernel: the kernel project's drivers.py holds
#    the list (drivers.json's no_driver), one place for both checks.
# 3. The driver is there and cannot bind because the machine lacks the block: each names the
#    emulator task that closes it.
NO_MODEL = {
    "fsl,imx6q-usb": "the USB device port: QEMU's controller is host-only: emulator.usb-device",
    "virtio,mmio": "two of the eight stand-in transports have nothing plugged in: they go with the stand-ins, emulator.release-pair",
}

# every device with a tree node and no driver; I2C adapters are the controllers' own child
# devices, not devices of the tree
LIST = ("for d in /sys/bus/platform/devices/* /sys/bus/i2c/devices/* /sys/bus/spi/devices/*; do "
        "case ${d##*/} in i2c-[0-9]*) continue;; esac; "
        "[ -e $d/of_node/compatible ] || continue; [ -e $d/driver ] && continue; "
        "echo \"${d##*/} $(tr '\\0' ' ' < $d/of_node/compatible)\"; done")


def run(m):
    with open(DRIVERS) as f:
        release = json.load(f)
    allowed = {**BY_NATURE, **release["no_driver"], **NO_MODEL}
    _, out = m.ssh(LIST)
    unbound = {l.split()[0]: l.split()[1:] for l in out.splitlines() if len(l.split()) > 1}
    used = {c for comp in unbound.values() for c in comp if c in allowed}
    surprise = sorted(n for n, comp in unbound.items() if not any(c in allowed for c in comp))
    # an unused block the emulator's tree turns off, or a CPU, never shows here: only the
    # entries of this file must each match something
    stale = sorted(c for c in {**BY_NATURE, **NO_MODEL} if c not in used)
    m.check(f"drivers: every enabled device is bound ({len(unbound)} are not, each listed with its reason)"
            + "".join(f"; unbound: {n} ({' '.join(unbound[n])})" for n in surprise[:8])
            + "".join(f"; listed and not needed: {c}" for c in stale[:8]),
            not surprise and not stale)
    without, unneeded = release["without"], release["stale"]
    m.check(f"drivers: the release kernel has a driver for every device the deck's tree enables "
            f"({release['enabled']} enabled devices, {release['with_driver_or_listed']} with a driver or listed, "
            f"{len(without)} without, {len(unneeded)} stale entries)"
            + "".join(f"; no driver: {d['path']} ({', '.join(d['compatible'])})" for d in without[:8])
            + "".join(f"; listed and not needed: {c}" for c in unneeded[:8]),
            not without and not unneeded)
