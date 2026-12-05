# SPDX-License-Identifier: GPL-2.0-only
"""The boot, the tree and the build: what the kernel starts on, what it binds, what each
variant's configuration holds."""
import json
import re

from .. import tree
from . import case

# What every variant's configuration must say, and who relies on it.
CONFIG = {
    "CONFIG_IO_URING": "y",           # zlktr-xz's supervisor and program wait in rings
    "CONFIG_SIGNALFD": "y",           # zlktr-xz's supervisor
    "CONFIG_MODULES": None,           # one image, nothing loaded: not set
    "CONFIG_ATAGS": None,             # the loaders hand over a tree: not set
    "CONFIG_PANIC_TIMEOUT": "10",     # a panic restarts in 10 s
    "CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED": "y",  # a watchdog running at entry is kept alive
}

# Enabled in the emulator's tree and bound by no driver on the machine, by one of the device's
# compatible strings, and why. The release tree's own list (no driver in the kernel at all) is
# xz/drivers.py's, read from the key's drivers.json. An entry here that matches nothing unbound
# fails the case, so the list stays true.
UNBOUND = {
    "simple-bus": "a bus: its children are the devices",
    "syscon": "registers other drivers reach by reference (anatop, the pad controller's general registers)",
    "fsl,imx6q-gpt": "the system timer: set up by the kernel's early timer code, not a driver",
    "arm,cortex-a9-twd-timer": "the per-processor timer: the same",
    "arm,pl310-cache": "the level-2 cache controller: set up by the architecture code",
    "fsl,imx6q-usb": "the USB device port: QEMU's controller is host-only (xz-emu's emulator.usb-device)",
    "virtio,mmio": "the stand-in transports with nothing plugged in: xz-emu fills one, for entropy",
}
# Every device with a node and no driver; I2C adapters are their controllers' children.
UNBOUND_LIST = ("for d in /sys/bus/platform/devices/* /sys/bus/i2c/devices/* /sys/bus/spi/devices/*; do "
                "case ${d##*/} in i2c-[0-9]*) continue;; esac; "
                "[ -e $d/of_node/compatible ] || continue; [ -e $d/driver ] && continue; "
                "echo \"${d##*/} $(tr '\\0' ' ' < $d/of_node/compatible)\"; done")


def chosen_bootargs(ctx, variant):
    for path, props in ctx.tree(variant):
        if path == "/chosen":
            return tree.text(props, "bootargs")
    return None


@case("drivers.release", boot="none")
def drivers_release(ctx):
    """Without booting: every device the deck's tree enables has a driver in the release
    variant, or is listed with why (the key's release drivers.json, written by xz/drivers.py)."""
    d = json.loads((ctx.variants["release"] / "drivers.json").read_text())
    without, stale = d["without"], d["stale"]
    return (not without and not stale,
            f"{d['enabled']} enabled devices, {d['with_driver_or_listed']} with a driver or listed, {len(without)} without, "
            f"{len(stale)} stale entries" + "".join(f"; no driver: {x['path']}" for x in without[:6]))


@case("config.variants", boot="none")
def config_variants(ctx):
    """Without booting: every variant's configuration has what every consumer relies on:
    IO_URING, SIGNALFD, no MODULES, no ATAGS, PANIC_TIMEOUT=10, WATCHDOG_HANDLE_BOOT_ENABLED."""
    wrong = []
    for variant, path in ctx.variants.items():
        have = {}
        for line in (path / "config").read_text().splitlines():
            if m := re.match(r"(CONFIG_\w+)=(.*)", line):
                have[m[1]] = m[2]
        for name, want in CONFIG.items():
            if have.get(name) != want:
                wrong.append(f"{variant} {name}={have.get(name, 'not set')}")
    return not wrong, (f"{len(CONFIG)} options in {len(ctx.variants)} variants as required" if not wrong
                       else "; ".join(wrong))


@case("boot.cmdline")
def boot_cmdline(ctx):
    """The machine starts on the emulator tree's own /chosen/bootargs, with no word from
    anywhere else: /proc/cmdline equals it."""
    want = chosen_bootargs(ctx, ctx.boot)
    line = ctx.m.out("cat /proc/cmdline")
    return line == want, f"/proc/cmdline {line!r}; the tree's {want!r}"


@case("boot.tree")
def boot_tree(ctx):
    """The running tree's compatible and model are the emulator tree's."""
    props = dict(ctx.tree(ctx.boot))["/"]
    want = (tree.strings(props, "compatible"), tree.text(props, "model"))
    out = ctx.m.out("tr '\\0' ' ' < /proc/device-tree/compatible; echo; tr -d '\\0' < /proc/device-tree/model")
    lines = out.split("\n")
    got = (lines[0].split(), lines[1] if len(lines) > 1 else "")
    return got == want, f"compatible {' '.join(got[0])}, model {got[1]!r}"


@case("boot.log-clean")
def boot_log_clean(ctx):
    """No kernel line at warning level or above, except those listed with why
    (kernel.log-warnings). Listed: the bad block the cases' NAND image marks on purpose; the
    L2 cache's line, which is the kernel saying it set the bit the SoC's tree asks for
    (`arm,shared-override`) as it switches the cache on, the loader having left it off."""
    from .. import nand
    expected = {f"Bad eraseblock {nand.BAD_BLOCK} at 0x{nand.BAD_BLOCK * nand.BLOCK_BYTES:012x}": "the image's own mark",
                "L2C: DT/platform modifies aux control register": "the tree's shared-override bit, set by the kernel"}
    out = ctx.m.out("dmesg -r")
    lines = [line for line in out.splitlines() if (m := re.match(r"<(\d+)>", line)) and int(m[1]) % 8 <= 4
             and not any(e in line for e in expected)]
    return not lines, f"{len(lines)} lines at warning or above not listed" + "".join(f"; {line[:110]}" for line in lines[:14])


@case("drivers.bound")
def drivers_bound(ctx):
    """Every device the emulator tree enables is bound, except those listed with why."""
    release = json.loads((ctx.variants["release"] / "drivers.json").read_text())
    allowed = {**UNBOUND, **release["no_driver"]}
    out = ctx.m.out(UNBOUND_LIST)
    unbound = {line.split()[0]: line.split()[1:] for line in out.splitlines() if len(line.split()) > 1}
    used = {c for comp in unbound.values() for c in comp if c in allowed}
    surprise = sorted(n for n, comp in unbound.items() if not any(c in allowed for c in comp))
    stale = sorted(c for c in UNBOUND if c not in used)
    return (not surprise and not stale,
            f"{len(unbound)} unbound, each listed with its reason" if not surprise and not stale else
            "".join(f"unbound and not listed: {n} ({' '.join(unbound[n])}); " for n in surprise[:8])
            + "".join(f"listed and not needed: {c}; " for c in stale))




@case("pmic.binds")
def pmic_binds(ctx):
    """The PF0100 driver binds and its rails are registered: one regulator of the PMIC's
    device for each rail the tree names under it."""
    all_nodes = ctx.tree(ctx.boot)
    pmic = next(path for path, props in all_nodes if "fsl,pfuze100" in tree.strings(props, "compatible"))
    rails = [path.rsplit("/", 1)[1] for path, _ in all_nodes if path.startswith(pmic + "/regulators/")]
    out = ctx.m.out("for d in /sys/bus/i2c/drivers/pfuze100-regulator/*-*; do echo bound ${d##*/}; done; "
                    "for r in /sys/class/regulator/*; do echo $(basename $(readlink $r/device)) $(cat $r/name); done")
    bound = [line.split()[1] for line in out.splitlines() if line.startswith("bound ")]
    names = sorted(line.split()[1].lower() for line in out.splitlines() if bound and line.split()[0] == bound[0])
    found = "pfuze100 found" in ctx.m.console()
    ok = found and len(bound) == 1 and bool(rails) and set(rails) <= set(names)
    return ok, (f"the driver found the PF0100: {found}; bound to {' '.join(bound) or 'nothing'}; rails registered "
                f"{' '.join(names)}; the tree's {' '.join(sorted(rails))}")
