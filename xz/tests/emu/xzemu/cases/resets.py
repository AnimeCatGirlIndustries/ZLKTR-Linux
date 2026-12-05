# SPDX-License-Identifier: GPL-2.0-only
"""The cases that end the machine's run of the kernel: the watchdog's reset, a panic's restart,
the two power-offs, a stuck NAND chip that only a reset brings back. They run last on the
utility machine, each leaving it started again for the next; and the recovery variant's
console kept over a restart, on its own machine."""
import secrets
import threading
import time

from .. import nand as image
from . import case
from .links import at_rest, facts, on_wire, power_reply, reply, stamp
from .nand import mtds, scratch

BOOT_S = 240


def detached(ctx, cmd):
    """A command whose end the agent will not see (the machine goes down under it)."""
    threading.Thread(target=lambda: ctx.m.sh(cmd, timeout=20), daemon=True).start()


def back(ctx):
    """Wait for the agent after the machine started again; the links at rest again."""
    up = ctx.m.wait_agent(time.time() + BOOT_S)
    if up:
        ctx.booted()
    return up


def last_frames(m):
    return m.qmp.get("/machine/mcu-power", "last-frames")


@case("wdt.reset")
def wdt_reset(ctx):
    """Kicks that stop reset the machine one period later: a 5 s period, three kicks a second
    apart, then none."""
    m = ctx.m
    resets = m.resets()
    out = m.out("xzt wdt /dev/watchdog 5 3 1000", timeout=30)

    took = m.wait_reset(resets, 30)
    up = back(ctx)
    ok = "timeout 5" in out and took is not None and 4.5 <= took <= 7.5 and up
    return ok, (f"{' '.join(out.split()[:2])}; reset {took if took is None else round(took, 1)} s after the last kick "
                f"(the host's clock, from the command's end); started again: {up}")


@case("panic.restart")
def panic_restart(ctx):
    """A panic restarts the machine 10 s later (init exits: "Attempted to kill init")."""
    m = ctx.m
    resets = m.resets()
    seen = len(m.console())
    m.out("touch /tmp/panic")
    deadline = time.time() + 20
    while time.time() < deadline and "Kernel panic" not in m.console()[seen:]:
        time.sleep(0.05)

    said = "Kernel panic" in m.console()[seen:]
    took = m.wait_reset(resets, 30)
    up = back(ctx)
    line = next((x for x in m.console()[seen:].splitlines() if "Kernel panic" in x), "")
    ok = said and took is not None and 9.5 <= took <= 12.5 and up
    return ok, f"{line.strip()[:100]}; reset {took if took is None else round(took, 1)} s after the line reached the console; started again: {up}"


@case("power.off-switch-on")
def power_off_switch_on(ctx):
    """A power-off with the switch on is a power-off all the same, in stock's order: the mixer
    is asked to stand by (its last frame with byte 0 bit 7, its check good) and answers
    prepared; then the last frame goes to the power controller, which removes the supply
    whatever its switch says. No restart, no panic."""
    m = ctx.m
    f = facts(ctx)
    m.send("power", power_reply(ctx, on=True))
    time.sleep(0.2)
    m.drain()
    frames = last_frames(m)
    seen = len(m.console())
    detached(ctx, "poweroff -f")
    # the mixer transfers when its line asks: answer until the request is seen, then prepared
    asked = b""
    deadline = time.time() + 15
    while time.time() < deadline and not (len(asked) >= 96 and asked[0] & 0x80):
        m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", b"\x08")))
        asked = m.recv("mixer", f["mixer"]["wire"], timeout=0.5)
    before = last_frames(m) - frames
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", b"\x88")))
    status = ""
    deadline = time.time() + 20
    supply = True
    # with its switch on the model takes the supply away and leaves the machine to the test
    while time.time() < deadline and status != "shutdown" and supply:
        time.sleep(0.2)
        status = m.status()
        try:
            supply = bool(m.qmp.get("/machine/mcu-power", "supply"))
        except RuntimeError:
            supply = "not readable on this model"
    sent = last_frames(m) - frames
    text = m.console()[seen:]
    request =len(asked) >= 96 and bool(asked[0] & 0x80) and stamp(asked[:96]) == asked[:96]
    prepared = "the mixer is prepared for standby" in text
    going = "power-off: the last frame is going to the power controller" in text
    m.send("power", power_reply(ctx, on=True))
    up = m.reboot(BOOT_S)
    if up:
        at_rest(ctx)
    ok = request and before == 0 and prepared and going and sent > 0 and (status == "shutdown" or supply is False) \
        and "restarting" not in text and "Kernel panic" not in text and up
    return ok, (f"the mixer asked to stand by with a frame that passes its check: {request}, no last frame before it: {before == 0}; "
                f"'prepared' said: {prepared}; the last frame said: {going}, sent {sent} times; the machine {status}, the controller's supply on: {supply}; "
                f"a restart or a panic: {'restarting' in text or 'Kernel panic' in text}; started again: {up}")


@case("nand.fault-busy")
def nand_fault_busy(ctx):
    """A chip that stays busy is a timed-out read; after a reset it answers. (A stuck chip is
    not released under a running kernel: xz-emu's spec, NAND faults.)"""
    m = ctx.m
    number, offset, row = scratch(ctx, 50)
    fired = m.qmp.get("/machine/gpmi", "fault-fired-stuck")
    seen = len(m.console())
    m.qmp.set("/machine/gpmi", "fault", f"stuck read {row}")
    t0 = time.time()
    rc, out = m.sh(f"timeout 30 nanddump -n -s {offset} -l {image.PAGE} -f /tmp/stuck /dev/mtd{number} 2>&1; echo exit $?", timeout=60)
    took = time.time() - t0
    now = m.qmp.get("/machine/gpmi", "fault-fired-stuck")
    m.qmp.set("/machine/gpmi", "fault", "clear")
    time.sleep(0.5)
    timed_out = "gpmi-nand 112000.nand-controller: DMA timeout" in m.console()[seen:]
    resets = m.resets()
    up = m.reboot(BOOT_S)
    if up:
        ctx.booted()
    again = m.sh(f"nanddump -n -s {offset} -l {image.PAGE} -f /tmp/page /dev/mtd{mtds(ctx)['kernel_b'][0]} 2>&1; echo exit $?")[1] if up else ""
    ok = now == fired + 1 and timed_out and up and m.resets() > resets and "exit 0" in again
    return ok, (f"the fault fired {now - fired}; the driver's 'DMA timeout': {timed_out}, the read returned after {took:.1f} s; "
                f"after a reset the same page reads: {' '.join(again.split())[-40:]}")


@case("power.off")
def power_off(ctx):
    """A power-off with the switch off sends the last frame and the machine shuts down (and is
    started again from cold for what follows)."""
    m = ctx.m
    m.send("power", power_reply(ctx, on=False))
    time.sleep(0.3)
    frames = last_frames(m)
    seen = len(m.console())
    detached(ctx, "poweroff -f")
    deadline = time.time() + 20
    status = ""
    while time.time() < deadline and status != "shutdown":
        time.sleep(0.2)
        status = m.status()
    sent = last_frames(m) - frames
    text = m.console()[seen:]
    stayed = "the supply is still on" in text
    m.send("power", power_reply(ctx, on=True))
    up = m.reboot(BOOT_S)
    if up:
        at_rest(ctx)
    ok = status == "shutdown" and sent > 0 and not stayed and up
    return ok, f"the machine {status}; last frames sent {sent}; 'still on' said: {stayed}; switched on and started again: {up}"


@case("ramoops.console", boot="recovery")
def ramoops_console(ctx):
    """The recovery kernel keeps the console of the boot before in the tree's ramoops region."""
    m = ctx.m
    marker = f"xzemu-ramoops-{secrets.token_hex(4)}"
    found = m.out("dmesg | grep -c 'ramoops: using'")
    m.out(f"echo {marker} > /dev/kmsg")
    resets = m.resets()
    detached(ctx, "reboot -f")
    took = m.wait_reset(resets, 30)
    up = back(ctx)
    kept = m.out("cat /sys/fs/pstore/console-ramoops-0 2>/dev/null | grep -c " + marker) if up else ""
    ok = found.strip() not in ("", "0") and took is not None and up and kept.strip() not in ("", "0")
    return ok, f"ramoops found in the tree: {found.strip()} lines; restarted: {took is not None}; the marker in console-ramoops-0 after: {kept.strip() or 'no file'}"
