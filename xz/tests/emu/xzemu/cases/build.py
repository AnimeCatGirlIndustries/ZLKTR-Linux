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
    # nothing of the kernel's draws on the loader's picture: it stands until the program's first mode set
    "CONFIG_FB": None, "CONFIG_VT": None, "CONFIG_DRM_FBDEV_EMULATION": None, "CONFIG_DRM_CLIENT_LOG": None, "CONFIG_DRM_PANIC": None,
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
    IO_URING, SIGNALFD, no MODULES, no ATAGS, PANIC_TIMEOUT=10, WATCHDOG_HANDLE_BOOT_ENABLED, and
    nothing that draws on the loader's picture (FB, VT, and DRM's console, log and panic screen)."""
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


# The regulator core switches off what nobody claims 30 s after the kernel's start-up calls end.
SWEEP_S = 36
# the PF0100's own switches, by its data sheet: a rail's register and the bits that are zero when it
# is off (an LDO's and VREFDDR's enable, the boost's mode in normal operation). Not from the driver,
# whose table is what they are read to check. VSNVS has none; the bucks' are not the driver's to turn.
PF0100_ON = {"swbst": (0x66, 0x0c), "vrefddr": (0x6a, 0x10), **{f"vgen{n}": (0x6b + n, 0x10) for n in range(1, 7)}}


# late: it waits for the guest's SWEEP_S-th second, and run early it pays for that wait alone (90 s
# of the host's); behind the other cases the guest is past it. And it must stay behind boot.log-clean:
# reading past the cache leaves the kernel two warnings and a user taint until it starts again.
@case("pmic.unused-off", late=True)
def pmic_unused_off(ctx):
    """After the regulator core's sweep, a rail the tree keeps (regulator-always-on) is on and
    a rail it does not keep is off, wherever the driver can switch the rail: what feeds nothing
    on the board is not left running, and nothing that feeds something is lost. By the driver's
    word and by the chip's own registers, read past the driver's cache. (The emulator's chip
    starts with every rail off, so the off ones show no switching; the kept ones do.)"""
    all_nodes = ctx.tree(ctx.boot)
    pmic = next(path for path, props in all_nodes if "fsl,pfuze100" in tree.strings(props, "compatible"))
    kept = {path.rsplit("/", 1)[1]: "regulator-always-on" in props
            for path, props in all_nodes if path.startswith(pmic + "/regulators/")}
    at = ctx.m.wait_uptime(SWEEP_S)  # the guest's wait, on its clock
    out = ctx.m.out("for d in /sys/bus/i2c/drivers/pfuze100-regulator/*-*; do echo bound ${d##*/}; done; "
                    "for r in /sys/class/regulator/*; do echo $(basename $(readlink $r/device)) $(cat $r/name) "
                    "$(cat $r/state 2>/dev/null || echo none); done")
    lines = [line.split() for line in out.splitlines()]
    bound = [w[1] for w in lines if len(w) == 2 and w[0] == "bound"]
    past, chip = pf0100_read(ctx.m, bound[0]) if bound else (False, {})
    state = {w[1].lower(): w[2] for w in lines if len(w) == 3 and bound and w[0] == bound[0]}
    switched = {rail: state[rail] for rail in kept if state.get(rail) in ("enabled", "disabled")}
    wrong = sorted(rail for rail, st in switched.items() if (st == "enabled") != kept[rail])
    off = sorted(rail for rail, st in switched.items() if st == "disabled")
    on = sorted(rail for rail, st in switched.items() if st == "enabled")
    fixed = sorted(rail for rail in kept if rail not in switched)
    unkept = sorted(rail for rail in kept if not kept[rail])
    differ = sorted(rail for rail in PF0100_ON if rail not in kept or chip.get(rail) != kept[rail])
    ok = bool(unkept) and not wrong and set(off) == set(unkept) & set(switched) and bool(on) and past and not differ
    return ok, (f"read at {at} s; the tree does not keep {' '.join(unkept) or 'any'}; "
                f"off: {' '.join(off) or 'none'}; on: {' '.join(on) or 'none'}; no switch in the driver: {' '.join(fixed) or 'none'}"
                + (f"; against the tree: {' '.join(wrong)}" if wrong else "")
                + f"; on by the chip's registers: {' '.join(sorted(r for r, on in chip.items() if on)) or 'none'}"
                + (f", against the tree: {' '.join(differ)}" if differ else "")
                + ("" if past else "; the registers were not read past the driver's cache, or the cache was not put back"))


def pf0100_read(m, device):
    """The PF0100's rails by its registers, and whether they were read past the driver's cache (the
    switch for that reads Y before the listing) and the cache put back (N after it)."""
    rc, out = m.sh(f"cd /sys/kernel/debug/regmap/{device} || exit 1; echo Y > cache_bypass; cat cache_bypass registers; "
                   "echo N > cache_bypass; cat cache_bypass")
    lines = out.splitlines()
    return rc == 0 and lines[:1] == ["Y"] and lines[-1:] == ["N"], pf0100_on(out)


def pf0100_on(registers):
    """Which rails the PF0100's registers have on, from the kernel's listing of them ("6c: 10")."""
    held = {int(at, 16): int(value, 16) for at, value in re.findall(r"^([0-9a-f]+): ([0-9a-f]+)$", registers, re.MULTILINE)}
    return {rail: bool(held[at] & bits) for rail, (at, bits) in PF0100_ON.items() if at in held}


@case("pads.as-tree")
def pads_as_tree(ctx):
    """Every pad of a pin group the running tree applies (a pinctrl-0 of an enabled device, the
    pad controller's own hogs included) is set in the pad controller as the group says: its
    mux, its daisy input and its pad control (pull, keeper, drive), read back from the
    machine's IOMUXC."""
    nodes = list(ctx.tree(ctx.boot))
    by_path = dict(nodes)
    phandles = tree.by_phandle(nodes)

    def live(path):
        parts = path.strip("/").split("/")
        return all(tree.enabled(by_path.get("/" + "/".join(parts[:i]), {})) for i in range(1, len(parts) + 1))
    groups = {}
    for path, props in nodes:
        if "pinctrl-0" in props and live(path):
            for ph in tree.cells(props, "pinctrl-0"):
                if ph in phandles:
                    groups[phandles[ph][0]] = phandles[ph][1]
    want = {}
    for path, props in groups.items():
        c = tree.cells(props, "fsl,pins")
        for i in range(0, len(c) - 5, 6):
            mux_reg, conf_reg, input_reg, mux, input_val, conf = c[i:i + 6]
            # imx pinctrl: bit 30 of the config asks for SION (mux bit 4); bit 31 leaves the pad alone
            want[mux_reg] = (mux | (0x10 if conf & 0x40000000 else 0), path)
            if input_reg:
                want[input_reg] = (input_val, path)
            if not conf & 0x80000000 and conf_reg:
                want[conf_reg] = (conf & ~0x40000000, path)
    m = ctx.m
    wrong = []
    for reg, (val, path) in sorted(want.items()):
        got = m.qmp.get("/machine/iomuxc", f"reg-{reg:03x}")
        if got != val:
            wrong.append(f"{reg:03x} {got:#x} want {val:#x} ({path.rsplit('/', 1)[-1]})")
    ok = len(want) > 100 and not wrong
    return ok, f"{len(groups)} groups applied, {len(want)} registers asked, {len(want) - len(wrong)} as the tree says" + \
        (f"; differ: {'; '.join(wrong[:8])}" if wrong else "")


@case("gpio.names")
def gpio_names(ctx):
    """Every line the tree names (gpio-line-names) carries that name in the kernel, on that
    bank and at that offset."""
    want = set()
    for _, props in ctx.tree(ctx.boot):
        if "gpio-line-names" in props:
            chip = f"{tree.cells(props, 'reg')[0]:x}.gpio"
            want |= {(chip, str(i), n.decode()) for i, n in enumerate(props["gpio-line-names"].split(b"\0")[:-1]) if n}
    out = ctx.m.out("for c in /dev/gpiochip*; do xzt gpio $c; done", timeout=30)
    have = {tuple(line.split()) for line in out.splitlines() if len(line.split()) == 3}
    missing = sorted(want - have)
    ok = bool(want) and not missing
    return ok, (f"{len(want)} lines named in the tree on {len({w[0] for w in want})} banks, {len(want & have)} of them so named in the kernel"
                + (f"; missing: {' '.join(':'.join(m) for m in missing[:8])}" if missing else ""))
