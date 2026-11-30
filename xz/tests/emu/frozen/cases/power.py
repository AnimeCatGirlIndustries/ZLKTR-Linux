# SPDX-License-Identifier: GPL-3.0-only
"""Power domains: the kernel's power-domain driver switches the graphics and video supply
through the machine's power controller: on while the program draws, off when nothing uses
either graphics core, on again for the next use; the cores, which keep nothing and answer
nothing without their supply, were never touched while it was off. The controller refused
nothing. How often the supply goes off and on is not asserted: the GPU's driver lets a core
go idle 200 ms after its last job (etnaviv's autosuspend delay), so any gap in drawing that
long switches the supply once more, which is right."""
import time

REFUSALS = ("no-register", "read-only", "user-access", "pdn-without-pcr", "dvfsc-write")


def counts(m):
    return {n: m.qmp.cmd("qom-get", path="/machine/gpc", property="count-" + n) for n in REFUSALS + ("pu-off", "pu-on")}


def supplied(c):
    """The domain has power out of reset, so it has it now when it went on as often as off."""
    return c["pu-on"] == c["pu-off"]


def within(m, seconds, test):
    """The counts at the first look within `seconds` for which `test` holds, else the last."""
    end = time.monotonic() + seconds
    while True:
        c = counts(m)
        if test(c) or time.monotonic() > end:
            return c
        time.sleep(0.1)


def draws(m):
    return m.qmp.cmd("qom-get", path="/machine/gpu3d", property="draws")


def run(m):
    _, bound = m.ssh("ls /sys/bus/platform/drivers/imx-pgc-power-domain/ /sys/bus/platform/drivers/imx-gpc/ 2>&1 | grep -c -e pgc -e gpc")
    m.check(f"power: the kernel's power controller and domain drivers are bound ({bound.strip()} devices)", bound.strip().isdigit() and int(bound) >= 2)
    drawing = within(m, 1.0, supplied)
    m.check(f"power: while the program draws, the graphics supply is on ({drawing['pu-on']} times on, {drawing['pu-off']} off)",
            supplied(drawing) and drawing["pu-on"] >= 1)
    with m.program_stopped():
        time.sleep(1.5)
        idle = counts(m)
        m.check(f"power: with nothing using a graphics core the kernel switches the supply off ({idle['pu-off']} times off)",
                not supplied(idle))
        drawn_before = draws(m)
    again = within(m, 2.0, lambda c: c["pu-on"] > idle["pu-on"])
    drawn_after = draws(m)
    m.check(f"power: and on again when the program draws ({idle['pu-on']} then {again['pu-on']} times on; "
            f"{drawn_before} then {drawn_after} draws)",
            again["pu-on"] > idle["pu-on"] and drawn_after > drawn_before)
    unpowered = {core: m.qmp.cmd("qom-get", path="/machine/" + core, property="unpowered") for core in ("gpu2d", "gpu3d")}
    moved = {k: v for k, v in counts(m).items() if v and k in REFUSALS}
    m.check(f"power: neither graphics core was touched while the supply was off ({unpowered} accesses), and the controller refused nothing"
            + (f": {moved}" if moved else "") + touched(m), not any(unpowered.values()) and not moved)


def touched(m):
    """What the graphics cores' logs say of accesses made while their supply was off: the core,
    the register, the value written and the guest's program counter of each (the logs are too
    long to be kept from a failed run, so the lines go in the check's own text)."""
    lines = []
    for core in ("gpu2d", "gpu3d"):
        with open(m.path(core + ".log"), errors="replace") as f:
            lines += [f"{core} {line.strip()}" for line in f if line.startswith("unpowered ")]
    return "; " + "; ".join(lines[:8]) if lines else ""
