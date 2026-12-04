# SPDX-License-Identifier: GPL-2.0-only
"""The power controller's link: the power switch read from its reply, as a level and as a key,
and the outputs call. The power-off cases come last (resets.py): they stop the machine."""
import re
import time

from . import case
from .links import Background, at_rest, facts, power_reply, rebind, stamp

SWITCH = "/sys/class/misc/mcu-power/switch"
EV_KEY, KEY_POWER = 1, 116


def frames(ctx):
    """The outputs call's two frames, as the key's link.zig holds them, with their check: what
    the far end must see."""
    text = ctx.source("drivers/misc/mculink/link.zig").decode()
    got = {}
    for name in ("power_running", "power_wound_down"):
        body = re.search(rf"pub const {name} = \[_\]u8\{{(.*?)\}};", text, re.S)[1]
        data = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]{2})", body))
        got[name] = stamp(data + bytes(4))
    return got


def switch_node(ctx):
    return ctx.m.out("for d in /sys/class/input/event*; do grep -qx 'xdj-xz power switch' $d/device/name && echo /dev/input/${d##*/}; done")


@case("power.switch-level")
def power_switch_level(ctx):
    """The switch file reads `unknown` before a good reply, then `on` and `off` from byte 27."""
    m = ctx.m
    bad = bytearray(power_reply(ctx))
    bad[-3] ^= 0xFF
    m.send("power", bytes(bad))
    time.sleep(0.1)
    rebind(ctx, "power")
    time.sleep(0.3)
    unknown = m.out(f"cat {SWITCH}")
    m.send("power", power_reply(ctx, on=True))
    time.sleep(0.3)
    on = m.out(f"cat {SWITCH}")
    m.send("power", power_reply(ctx, on=False))
    time.sleep(0.3)
    off = m.out(f"cat {SWITCH}")
    m.send("power", power_reply(ctx, on=True))
    time.sleep(0.3)
    back = m.out(f"cat {SWITCH}")
    ok = (unknown, on, off, back) == ("unknown", "on", "off", "on")
    return ok, f"replies failing their check: {unknown}; byte 27 01: {on}; 00: {off}; 01 again: {back}"


@case("power.switch-key")
def power_switch_key(ctx):
    """Switching off is one press of KEY_POWER on the driver's input device; on raises none."""
    m = ctx.m
    node = switch_node(ctx)
    if not node.startswith("/dev/input/event"):
        return False, f"no input device named 'xdj-xz power switch' ({node!r})"
    bg = Background(ctx, f"xzt input {node} 2500")
    time.sleep(0.4)
    m.send("power", power_reply(ctx, on=False))
    time.sleep(0.8)
    _, off = bg.join()
    bg = Background(ctx, f"xzt input {node} 2000")
    time.sleep(0.4)
    m.send("power", power_reply(ctx, on=True))
    _, on = bg.join()

    def keys(out):
        return [tuple(map(int, line.split())) for line in out.splitlines()[1:] if len(line.split()) == 3 and line.split()[0] == str(EV_KEY)]
    ok = keys(off) == [(EV_KEY, KEY_POWER, 1), (EV_KEY, KEY_POWER, 0)] and keys(on) == []
    return ok, f"{node}: switched off, key events {keys(off)}; switched on, {keys(on)}"


@case("power.outputs")
def power_outputs(ctx):
    """The outputs call puts the running and wound-down frames on the link, and reads back
    what was last asked; it wants a node open for writing, a value of 0 or 1, and the power
    controller's node."""
    m = ctx.m
    f = frames(ctx)
    wire = facts(ctx)["power"]["wire"]
    rebind(ctx, "power")
    time.sleep(0.2)
    m.drain()
    fresh = m.out("xzt outputs /dev/mcu-power r get")
    m.out("xzt outputs /dev/mcu-power w up")
    up = m.recv("power", wire)
    state_up = m.out("xzt outputs /dev/mcu-power r get")
    m.out("xzt outputs /dev/mcu-power w down")
    down = m.recv("power", wire)
    state_down = m.out("xzt outputs /dev/mcu-power r get")
    refusals = [m.out("xzt outputs /dev/mcu-power r up"), m.out("xzt outputs /dev/mcu-power w 2"),
                m.out("xzt outputs /dev/mcu-panel w up")]
    rebind(ctx, "power")
    m.drain()
    at_rest(ctx)
    ok = fresh == "ok -1" and up == f["power_running"] and state_up == "ok 1" and down == f["power_wound_down"] \
        and state_down == "ok 0" and refusals == ["EBADF", "EINVAL", "ENOTTY"]
    return ok, (f"after binding: {fresh}; up: the running frame on the link {up == f['power_running']}, reads {state_up}; "
                f"down: the wound-down frame {down == f['power_wound_down']}, reads {state_down}; "
                f"read-only, 2, on the panel's node: {refusals}")

