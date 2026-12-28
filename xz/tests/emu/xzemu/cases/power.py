# SPDX-License-Identifier: GPL-2.0-only
"""The power controller's link: the power switch read from its reply, as a level and as a key,
and the outputs call. The power-off cases come last (resets.py): they stop the machine."""
import re

from . import case
from .links import Background, at_rest, facts, first_records, power_reply, rebind, stamp

SWITCH = "/sys/class/misc/mcu-power/switch"
EV_KEY, KEY_POWER = 1, 116


def frames(ctx):
    """Stock's two frames as the key's link.zig keeps them for its tests, with their check, and
    the starting frame composed here from the spec's fields: what the far end must see."""
    text = ctx.source("drivers/misc/mculink/link.zig").decode()
    got = {}
    for name in ("stock_running", "stock_wound_down"):
        body = re.search(rf"const {name} = \[_\]u8\{{(.*?)\}};", text, re.S)[1]
        data = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]{2})", body))
        got[name] = stamp(data + bytes(4))
    got["starting"] = compose(DARK, DARK, 0, 0)
    return got


# a deck's lights dark, as stock sends them: level 1 in every fourth of the 48 levels
DARK = (bytes(3) + b"\x01") * 12 + bytes(4)
MUTE_OFF_AT, STANDBY_LIGHT_AT, LEVEL_AT = 109, 104, 105


def compose(left, right, mute_off, standby_light):
    """The power controller's frame from its fields (the mculink spec, "The power controller's
    protocol")."""
    f = bytearray(116)
    f[0:52], f[52:104] = left, right
    f[STANDBY_LIGHT_AT], f[LEVEL_AT], f[MUTE_OFF_AT] = standby_light, 0x80, mute_off
    return stamp(bytes(f))


def state_hex(left, right, mute_off, standby_light, reserved=b"\0\0"):
    return (left + right + bytes([mute_off, standby_light]) + reserved).hex()


def muted(frame):
    """A frame the power controller accepts that does not ask for the mute's release, with
    neither the update's nor the power-down's byte."""
    return len(frame) == 116 and stamp(frame) == frame and frame[MUTE_OFF_AT] == 0 and frame[110] == 0 and frame[111] == 0


def low(out):
    """The outputs state's bits 0 and 1 (what was asked, whether a transfer carried it) of an
    "ok V" line, as "ok V" again; bits 2 and 3 (the mute, a warm start) are the mute cases'."""
    parts = out.split()
    if len(parts) == 2 and parts[0] == "ok" and parts[1].lstrip("-").isdigit():
        return f"ok {int(parts[1]) & 3}"
    return out


def bits(out):
    """V of an "ok V" line, or None."""
    parts = out.split()
    return int(parts[1]) if len(parts) == 2 and parts[0] == "ok" and parts[1].isdigit() else None


def switch_node(ctx):
    return ctx.m.out("for d in /sys/class/input/event*; do grep -qx 'xdj-xz power switch' $d/device/name && echo /dev/input/${d##*/}; done")


MARK = "/tmp/xzemu-this-boot"


def switched_on_again(ctx):
    """The switch goes back on inside the controller's wait after it went off: the controller
    ends the run and starts the machine again by itself. True once the agent answers from a
    new boot: a file made in the RAM root before the switch went on is gone."""
    m = ctx.m
    if m.sh(f"touch {MARK}", timeout=10)[0] != 0:
        return False
    m.send("power", power_reply(ctx, on=True))
    again = m.wait_agent(cmd=f"[ -e {MARK} ] && echo same || echo new", says="new")
    if again:
        ctx.booted()
    return again


@case("power.switch-level")
def power_switch_level(ctx):
    """The switch file reads `on` and `off` from the controller's reply, byte 27, after a fresh
    binding; the switch back on, the controller starts the machine again and the file reads
    `on`. (`unknown`, before a first good reply, cannot be held from the far end: the
    controller answers every transfer with a reply that passes its check.)"""
    m = ctx.m
    rebind(ctx, "power")
    seen = []
    for on in (True, False):
        m.send("power", power_reply(ctx, on=on))
        ctx.m.passes(0.3)
        seen.append(m.out(f"cat {SWITCH}"))
    again = switched_on_again(ctx)
    seen.append(m.out(f"cat {SWITCH}"))
    return seen == ["on", "off", "on"] and again, (f"byte 27 01: {seen[0]}; 00: {seen[1]}; 01 again: the controller started "
                                                  f"the machine again: {again}, and then {seen[2]}")


@case("power.switch-key")
def power_switch_key(ctx):
    """Switching off is one press of KEY_POWER on the driver's input device, and nothing more
    while the switch stays off."""
    m = ctx.m
    node = switch_node(ctx)
    if not node.startswith("/dev/input/event"):
        return False, f"no input device named 'xdj-xz power switch' ({node!r})"
    bg = Background(ctx, f"xzt input {node} 2500")
    ctx.m.passes(0.4)
    m.send("power", power_reply(ctx, on=False))
    _, off = bg.join()
    again = switched_on_again(ctx)
    got = [tuple(map(int, line.split())) for line in off.splitlines()[1:] if len(line.split()) == 3 and line.split()[0] == str(EV_KEY)]
    ok = got == [(EV_KEY, KEY_POWER, 1), (EV_KEY, KEY_POWER, 0)] and again
    return ok, f"{node}: switched off, key events in 2 s {got}; switched on, the controller started the machine again: {again}"


@case("power.starting-frame")
def power_starting_frame(ctx):
    """From its first transfer after binding the power controller is sent a frame it accepts
    that does not ask for the mute's release, the lights dark; never zeros."""
    m = ctx.m
    f = frames(ctx)
    wire = facts(ctx)["power"]["wire"]
    # the model hands on a period's bytes only when they differ from the period before: the
    # running frame stands before the rebind, so the first frame after it shows
    # the running frame is asked for and held across the rebind (longer than the wait, the drain
    # and the rebind together), and the case waits to hear it at the far end, not a fixed time: a
    # guest that started the command late put the running frame after the drain, and the case
    # took it for the first
    m.drain()
    bg = Background(ctx, "xzt outputs /dev/mcu-power w up 10000")
    m.recv("power", wire, timeout=3)
    m.drain()
    rebind(ctx, "power")
    first = m.recv("power", wire)
    bg.join()
    ctx.m.passes(0.4)
    more = m.recv("power", wire, timeout=0.3)
    recs = first_records(ctx, "power")
    sent = [r[4] for r in recs if r[3]]
    rebind(ctx, "power")
    m.drain()
    at_rest(ctx)
    ok = muted(first) and first == f["starting"] and more == b"" and len(sent) >= 10 and all(sent)
    return ok, (f"the first frame on the wire after binding: its check passes and byte 109 is 00: {muted(first)}; it is the starting frame "
                f"(stock's dark lights): {first == f['starting']}; nothing else follows it: {more == b''}; "
                f"the driver's record: {sum(sent)} of the first {len(sent)} transfers carried a frame, none zeros")


@case("power.outputs")
def power_outputs(ctx):
    """The outputs call: up is stock's settled frame, down the unheld frame; it returns at
    once and its state read says what was asked and whether a transfer has carried it; the
    waiting call returns once one has; it wants a node open for writing, a value of 0 or 1, and the power controller's
    node. A frame written to the node is refused."""
    m = ctx.m
    f = frames(ctx)
    wire = facts(ctx)["power"]["wire"]
    rebind(ctx, "power")
    ctx.m.passes(0.2)
    m.drain()
    fresh = low(m.out("xzt outputs /dev/mcu-power r get"))
    bg = Background(ctx, "xzt outputs /dev/mcu-power w up-wait 600")
    up = m.recv("power", wire)
    ctx.m.passes(0.1)
    state_up = low(m.out("xzt outputs /dev/mcu-power r get"))
    _, took_up = bg.join()
    # that program has closed the node: see power.node-closed. Down, from up, by one holder:
    m.drain()
    bg = Background(ctx, "(exec 3>/dev/mcu-power; xzt outputs /dev/mcu-power w up-wait; xzt outputs /dev/mcu-power w down; xzt outputs /dev/mcu-power r get; xzt outputs /dev/mcu-power w down-wait; xzt outputs /dev/mcu-power r get)")
    up2 = m.recv("power", wire)
    down = m.recv("power", wire)
    _, took = bg.join()
    t = took.split()
    # "ok MS" up, "ok MS" down, "ok V" at once, "ok MS" down-wait, "ok V" after it
    at_once, ms_down, state_down = (str(int(t[5]) & 3), int(t[7]), low("ok " + t[9])) if len(t) == 10 else ("?", -1, "?")
    ms_up = int(took_up.split()[1]) if took_up.startswith("ok ") else -1
    refusals = [m.out("xzt outputs /dev/mcu-power r up"), m.out("xzt outputs /dev/mcu-power w 2"),
                m.out("xzt outputs /dev/mcu-panel-update w up"), m.out(f"xzt link write power {bytes(116).hex()}").split()[0],
                m.out(f"xzt link write power {f['stock_running'].hex()}").split()[0]]
    rebind(ctx, "power")
    m.drain()
    at_rest(ctx)
    ok = fresh in ("ok 0", "ok 2") and up == f["stock_running"] and up2 == up and state_up == "ok 3" and down == f["starting"] \
        and at_once in ("0", "2") and state_down == "ok 2" and 0 <= ms_up < 100 and 0 <= ms_down < 100 \
        and refusals == ["EBADF", "EINVAL", "ENOTTY", "EOPNOTSUPP", "EOPNOTSUPP"]
    return ok, (f"after binding: {fresh}; up: stock's settled frame on the link {up == f['stock_running']}, reads {state_up}, the call took {ms_up} ms; "
                f"down: the starting frame {down == f['starting']}, reads {at_once} at once and {state_down} after the waiting call, which took {ms_down} ms; "
                f"read-only, 2, on the panel's node, a written frame of zeros, a written frame with its check: {refusals}")


@case("power.state")
def power_state(ctx):
    """The state call composes the frame from its fields: the lights where they belong, the
    standby light, the mute's request, stock's level; stock's wound-down frame is the dark
    lights with the request; a reserved byte or a value out of range is refused."""
    m = ctx.m
    f = frames(ctx)
    wire = facts(ctx)["power"]["wire"]
    rebind(ctx, "power")
    ctx.m.passes(0.2)
    m.drain()
    left, right = bytes(range(1, 53)), bytes(range(101, 153))
    bg = Background(ctx, f"(exec 3>/dev/mcu-power; xzt power /dev/mcu-power w {state_hex(left, right, 0, 1)}; sleep 0.3; "
                         f"xzt power /dev/mcu-power r get; xzt power /dev/mcu-power w {state_hex(DARK, DARK, 1, 0)}; sleep 0.3; "
                         f"xzt outputs /dev/mcu-power w down; xzt power /dev/mcu-power r get)")
    own = m.recv("power", wire)
    wound = m.recv("power", wire)
    down = m.recv("power", wire)
    _, out = bg.join()
    lines = out.split()
    refusals = [m.out(f"xzt power /dev/mcu-power w {state_hex(DARK, DARK, 2, 0)}"), m.out(f"xzt power /dev/mcu-power w {state_hex(DARK, DARK, 0, 0, bytes([0, 1]))}"),
                m.out(f"xzt power /dev/mcu-power r {state_hex(DARK, DARK, 0, 0)}"), m.out(f"xzt power /dev/mcu-panel-update w {state_hex(DARK, DARK, 0, 0)}")]
    rebind(ctx, "power")
    m.drain()
    at_rest(ctx)
    # after the program's own state, the outputs call moves the mute's field alone
    ok = own == compose(left, right, 0, 1) and wound == f["stock_wound_down"] and down == compose(DARK, DARK, 0, 0) \
        and len(lines) >= 5 and lines[1] == state_hex(left, right, 0, 1) and lines[-1] == state_hex(DARK, DARK, 0, 0) \
        and refusals == ["EINVAL", "EINVAL", "EBADF", "ENOTTY"]
    return ok, (f"lights, the standby light, no request: composed as the spec says {own == compose(left, right, 0, 1)}; dark lights with the request "
                f"is stock's wound-down frame {wound == f['stock_wound_down']}; read back {len(lines) >= 2 and lines[1] == state_hex(left, right, 0, 1)}; "
                f"mute_off 2, a reserved byte, read-only, the panel's node: {refusals}")


@case("power.level")
def power_level(ctx):
    """The trial kernel's file for the decks' lights (the link spec's row 4, for the look at the
    unit): 0 to 3 stands in the two top bits of byte 105 of every frame the controller is sent,
    each accepted, the rest as it was; past 3 is refused, 2 is the frame as shipped."""
    m = ctx.m
    path = "/sys/kernel/debug/mculink/lights.level"
    if m.sh(f"cat {path}")[1] != "2":
        return False, "this kernel has no level file, or it does not start at 2"
    last = lambda: bytes.fromhex(m.qmp.get("/machine/mcu-power", "last-frame"))  # noqa: E731
    was = last()
    seen, ok = {}, was[105] == 0x80
    for level in (0, 1, 3, 2):
        m.out(f"echo {level} > {path}")
        m.passes(0.1)
        before, now = m.far("power", "accepted", "refused"), last()
        m.passes(0.1)
        after = m.far("power", "accepted", "refused")
        same = now[:105] == was[:105] and now[106:112] == was[106:112]
        seen[level] = f"{now[105]:#04x}"
        ok = ok and now[105] == level << 6 and same and after["accepted"] > before["accepted"] and after["refused"] == before["refused"]
    ok = ok and last() == was
    refused = m.sh(f"echo 4 > {path}")[0] != 0
    return ok and refused, f"byte 105 of the last accepted frame at each level {seen}, the rest of the frame as it was and none refused: {ok}; 4 refused {refused}"


@case("power.node-closed")
def power_node_closed(ctx):
    """When the last file open for writing on the node is closed, by a stop or by a program
    killed, the starting frame stands again."""
    m = ctx.m
    f = frames(ctx)
    wire = facts(ctx)["power"]["wire"]
    rebind(ctx, "power")
    ctx.m.passes(0.2)
    m.drain()
    bg = Background(ctx, "xzt outputs /dev/mcu-power w up 300")
    up = m.recv("power", wire)
    after_exit = m.recv("power", wire, timeout=2)
    bg.join()
    m.out("xzt outputs /dev/mcu-power w up 60000 > /dev/null 2>&1 & echo $! > /tmp/holder; sleep 0.3")
    up2 = m.recv("power", wire)
    m.out("kill -9 $(cat /tmp/holder)")
    after_kill = m.recv("power", wire, timeout=2)
    state = low(m.out("xzt outputs /dev/mcu-power r get"))
    rebind(ctx, "power")
    m.drain()
    at_rest(ctx)
    ok = up == f["stock_running"] and after_exit == f["starting"] and up2 == up and after_kill == f["starting"] and state in ("ok 0", "ok 2")
    return ok, (f"up, then the program exits: the starting frame {after_exit == f['starting']}; up, then the program is killed: "
                f"the starting frame {after_kill == f['starting']}; the mute field reads {state}")


# SRC_GPR10, and the driver's two bits in it (dev.c, MCULINK_GPR10_*)
GPR10 = 0x020D8044
COLD_SEEN, RELEASED = 0x1, 0x2
# bits 2 and 3 of the outputs state: the mute open, a warm start
OPEN, WARM = 0x4, 0x8
# how long after the line went high bit 2 may come. The driver places the release of the resets
# at its own clock's zero (less the loader's time where the loader gives it), which comes after
# the kernel has decompressed itself: time the kernel cannot see, so its estimate is late by it,
# never early. Measured on v20261205-14, key ce0a06dd: bit 2 2.48 s after the line went high
# (the decompressor's time under emulation, plus the 0.24 s for a standing request and the 2 ms
# poll). On the unit the decompressor takes a fraction of that.
BOUND_S = 3.0


def mute_changes(m):
    """The power controller's mute line's latest changes, [(machine ns, 0 or 1)], oldest first."""
    raw = m.qmp.get("/machine/mcu-power", "mute-changes")
    items = raw if isinstance(raw, list) else re.split(r"[\s,]+", str(raw).strip())
    out = []
    for item in items:
        if ":" in str(item):
            ns, level = str(item).split(":", 1)
            out.append((int(ns), int(level)))
    return out


def up_open(ctx, timeout=40):
    """The waiting outputs call with 2, held open after: (ms the call took, CLOCK_MONOTONIC s it
    returned at, the state just after), or None with what it said."""
    out = ctx.m.out("xzt outputs /dev/mcu-power w up-open 200", timeout=timeout)
    parts = out.split()
    if len(parts) == 4 and parts[0] == "ok":
        return (int(parts[1]), int(parts[2]) / 1e9, int(parts[3])), out
    return None, out


@case("power.mute-open")
def power_mute_open(ctx):
    """From a cold start (the switch off and on again: the controller cuts the supply and starts
    the machine, a power-on reset, its 10 s timer anew), the outputs state says the mute closed and
    no warm start, GPR10 the driver's cold mark; the waiting outputs call with 2 returns when the
    mute is open by the controller's timing, and bit 2 never comes before the machine's mute line
    went high, nor more than BOUND_S after; the driver's mark of the open mute is then in GPR10.
    Leaves the machine started again, the mute open."""
    m = ctx.m
    m.send("power", power_reply(ctx, on=False))
    m.passes(0.3)
    again = switched_on_again(ctx)
    if not again:
        return False, "the switch off and on again did not start the machine again"
    fresh = bits(m.out("xzt outputs /dev/mcu-power r get"))
    gpr_before = m.qmp.word(GPR10)
    line_before = bool(m.qmp.get("/machine/mcu-power", "mute-line"))
    # the guest's CLOCK_MONOTONIC (its uptime, with no suspend) placed on the machine's clock
    zero, width = m.uptime_at_zero()
    got, said = up_open(ctx)
    gpr_after = m.qmp.word(GPR10)
    changes = mute_changes(m)
    line_after = bool(m.qmp.get("/machine/mcu-power", "mute-line"))
    if got is None or not changes or changes[-1][1] != 1:
        return False, (f"after the cold start: state {fresh}, line high {line_before}; the waiting call with 2: {said!r}; "
                       f"the line's last change {changes[-1] if changes else None}")
    took_ms, at_s, after = got
    # the line's rise, by the controller's own record on the machine's clock; and the moment bit 2
    # was set on that clock: the call's return, by the guest's clock, to the offset's width
    rise = changes[-1][0] / 1e9
    set_lo, set_hi = at_s + zero - width, at_s + zero + width
    not_before = set_hi >= rise
    lag = set_lo - rise
    within = lag <= BOUND_S
    asked_guest = at_s - took_ms / 1000
    ok = fresh is not None and fresh & (OPEN | WARM) == 0 and not line_before \
        and gpr_before & (COLD_SEEN | RELEASED) == COLD_SEEN and after & OPEN and not after & WARM \
        and not_before and within and line_after \
        and gpr_after & (COLD_SEEN | RELEASED) == (COLD_SEEN | RELEASED)
    return ok, (f"after the cold start: state {fresh} (bit 2 {bool(fresh is not None and fresh & OPEN)}, bit 3 {bool(fresh is not None and fresh & WARM)}), "
                f"the line high {line_before}, GPR10 {gpr_before:#010x}; asked at {asked_guest:.3f} s on the guest's clock, the call took {took_ms} ms, "
                f"state after {after}; the line rose at {rise - zero:.3f} s on the guest's clock (the controller's record); "
                f"bit 2 {set_lo - rise:+.3f} to {set_hi - rise:+.3f} s after it (no sooner than the line: {not_before}; within {BOUND_S} s: {within}); "
                f"GPR10 after {gpr_after:#010x}")


@case("power.mute-warm")
def power_mute_warm(ctx):
    """After the mute opened, a warm restart (`reboot -f`: the controller sees nothing of it) keeps
    it open: the first outputs state read after the restart, before anything is asked, says a warm
    start and the mute open, the line still high and no change of it; the waiting call with 2
    returns at once; GPR10 keeps both of the driver's bits."""
    from .resets import detached
    m = ctx.m
    line_before = bool(m.qmp.get("/machine/mcu-power", "mute-line"))
    if not line_before:
        up_open(ctx)
        line_before = bool(m.qmp.get("/machine/mcu-power", "mute-line"))
    changes_before = mute_changes(m)
    resets = m.resets()
    detached(ctx, "reboot -f")
    took = m.wait_reset(resets)
    up = m.wait_agent()
    first = bits(m.out("xzt outputs /dev/mcu-power r get")) if up else None
    if up:
        ctx.booted()
    gpr = m.qmp.word(GPR10)
    got, said = up_open(ctx) if up else (None, "")
    line_after = bool(m.qmp.get("/machine/mcu-power", "mute-line"))
    changes_after = mute_changes(m)
    ok = line_before and took is not None and up and first is not None and first & (OPEN | WARM) == (OPEN | WARM) \
        and got is not None and got[0] < 100 and got[2] & OPEN and line_after and changes_after == changes_before \
        and gpr & (COLD_SEEN | RELEASED) == (COLD_SEEN | RELEASED)
    return ok, (f"the line high before {line_before}; restarted {took is not None}, the agent back {up}; the first state read {first} "
                f"(bit 2 {bool(first is not None and first & OPEN)}, bit 3 {bool(first is not None and first & WARM)}); GPR10 {gpr:#010x}; "
                f"the waiting call with 2: {said!r}; the line high after {line_after}, its changes the same {changes_after == changes_before}")
