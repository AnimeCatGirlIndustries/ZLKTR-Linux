# SPDX-License-Identifier: GPL-2.0-only
"""The microcontroller links (xz/docs/mculink/spec/README.md), driven from the machine's far
ends: the five sockets the SoC's transfers reach. What a device is (its label, its bus, its
lines) is read from the tree the machine booted; its lengths from the driver's own line at
binding ("/dev/mcu-power: 36 bytes read, 116 written, ..."). A frame ends with its check, a
CRC-16/X-25 over the bytes before it, high byte first, then two zero bytes."""
import base64
import re
import struct
import threading
import time

from .. import tree
from ..machine import MCUS, POLLED
from . import case

GATED = tuple(label for label in MCUS if label not in POLLED)
# the power controller's reply: the power switch's byte, 1 on and 0 off (the spec)
SWITCH_AT = 27


def crc16_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def stamp(frame):
    """A frame with its check: the CRC over all but the last four bytes, then two zeros."""
    f = bytearray(frame)
    n = len(f)
    f[n - 4:n - 2] = crc16_x25(bytes(f[:n - 4])).to_bytes(2, "big")
    f[n - 2:] = b"\0\0"
    return bytes(f)


def facts(ctx):
    """What the cases need of the links, read once a boot: label -> its SPI device, lengths,
    lines and speed."""
    if "links" in ctx.facts:
        return ctx.facts["links"]
    all_nodes = ctx.tree(ctx.boot)
    handles = tree.by_phandle(all_nodes)
    by_label = {}
    for _, props in all_nodes:
        comp = tree.strings(props, "compatible")
        if comp and comp[0].startswith("pioneerdj,xdj-xz-") and comp[0].endswith("-mcu") and tree.enabled(props):
            line = None
            for name in ("ready-gpios", "request-gpios"):
                if name in props:
                    phandle, offset, _ = tree.cells(props, name)
                    line = (name, tree.cells(handles[phandle][1], "reg")[0], offset)
            by_label[tree.text(props, "label")] = {"hz": tree.cells(props, "spi-max-frequency")[0], "line": line}
    m = ctx.m
    out = m.out("for d in /sys/bus/spi/devices/*; do [ -e $d/of_node/label ] && echo ${d##*/} $(cat $d/of_node/label); done; dmesg")
    for line in out.splitlines():
        w = line.split()
        if len(w) == 2 and w[1] in by_label:
            by_label[w[1]]["spi"] = w[0]
        if found := re.search(r"/dev/mcu-(\S+): (\d+) bytes read, (\d+) written", line):
            by_label[found[1]]["read"] = int(found[2])
            by_label[found[1]]["write"] = int(found[3])
    for f in by_label.values():
        f["wire"] = max(f.get("read", 0), f.get("write", 0))
    ctx.facts["links"] = by_label
    return by_label


def reply(ctx, label, body=b"", **at):
    """A microcontroller's reply of its read length: `body` from byte 0, single bytes by
    offset (b27=1), the check stamped."""
    n = facts(ctx)[label]["read"]
    f = bytearray(n)
    f[:len(body)] = body[:n - 4]
    for k, v in at.items():
        f[int(k[1:])] = v
    return stamp(bytes(f))


def on_wire(ctx, label, data):
    """What a gated microcontroller sends for one transfer: its reply, then zeros to the
    longer of its two lengths."""
    return data + bytes(facts(ctx)[label]["wire"] - len(data))


def power_reply(ctx, on=True):
    return reply(ctx, "power", **{f"b{SWITCH_AT}": int(on)})


def at_rest(ctx):
    """The polled microcontrollers' replies at rest: the power switch on, the panel idle."""
    ctx.facts.pop("links", None)
    if ctx.m is None:
        return
    f = facts(ctx)
    if "power" in f:
        ctx.m.send("power", power_reply(ctx))
    if "panel" in f:
        ctx.m.send("panel", reply(ctx, "panel"))
    time.sleep(0.1)


def rebind(ctx, *labels):
    """Unbind and bind devices, so each starts afresh: no frame written, sequence from 0,
    the debugfs record of first transfers begun again. True once every node is back."""
    f = facts(ctx)
    devs = " ".join(f[label]["spi"] for label in labels)
    nodes = " ".join(f"/dev/mcu-{label}" for label in labels)
    status, _ = ctx.m.sh(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind; done; "
                         f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/bind; done; "
                         f"for i in $(seq 50); do ok=1; for n in {nodes}; do [ -e $n ] || ok=0; done; "
                         "[ $ok = 1 ] && exit 0; sleep 0.1; done; exit 1")
    time.sleep(0.05)
    return status == 0


def counters(ctx, label):
    w = ctx.m.out(f"cat /sys/kernel/debug/mculink/{label}").split()
    return dict(zip(w[0::2], map(int, w[1::2]), strict=False))


def records(out):
    """xzt link read's lines: ("frame", seq, len, t_ns, bytes) or ("state", state, reason, seq, t_ns)."""
    got = []
    for line in out.splitlines():
        w = line.split()
        if w[:1] == ["frame"] and len(w) == 5:
            got.append(("frame", int(w[1]), int(w[2]), int(w[3]), bytes.fromhex(w[4])))
        elif w[:1] == ["state"] and len(w) == 5:
            got.append(("state", int(w[1]), int(w[2]), int(w[3]), int(w[4])))
    return got


def read(ctx, label, n, ms, frames=False):
    return records(ctx.m.out(f"xzt link read {label} {n} {ms}{' frames' if frames else ''}", timeout=ms / 1000 + 30))


class Background:
    """A guest command run beside the case; `result` once joined."""

    def __init__(self, ctx, cmd, timeout=60):
        self.result = (255, "")
        self.t = threading.Thread(target=lambda: setattr(self, "result", ctx.m.sh(cmd, timeout)), daemon=True)
        self.t.start()

    def join(self):
        self.t.join()
        return self.result


def frame_of(n, first):
    return bytes((first + k) & 0xFF for k in range(n))


def first_records(ctx, label):
    """The debugfs record of the first transfers: (t_ns, number, len, went, nonzero, reply) each."""
    blob = base64.b64decode(ctx.m.out(f"base64 /sys/kernel/debug/mculink/{label}.first", timeout=120))
    n = facts(ctx)[label]["read"]
    size = 16 + n
    return [struct.unpack_from("<QIHBB", blob, i) + (blob[i + 16:i + size],) for i in range(0, len(blob) - size + 1, size)]


def uptime(ctx):
    return float(ctx.m.out("cut -d' ' -f1 /proc/uptime"))


# ---- the cases ----

@case("link.nodes")
def link_nodes(ctx):
    """The five nodes exist, one per microcontroller, bound to mculink."""
    f = facts(ctx)
    out = ctx.m.out("for d in /sys/bus/spi/devices/*; do [ -e $d/of_node/label ] || continue; "
                    "echo $(cat $d/of_node/label) $(basename $(readlink $d/driver) 2>/dev/null); done; ls /dev/mcu-*")
    bound = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
    nodes = [w for w in out.split() if w.startswith("/dev/mcu-")]
    ok = sorted(f) == sorted(MCUS) and all(bound.get(label) == "mculink" for label in f) \
        and sorted(nodes) == sorted(f"/dev/mcu-{label}" for label in MCUS)
    return ok, f"the tree's {len(f)} devices: " + ", ".join(f"{label} on {f[label].get('spi')} bound to {bound.get(label)}" for label in f) \
        + f"; nodes {' '.join(nodes)}"


@case("link.polled-rate")
def link_polled_rate(ctx):
    """The polled two are asked every 2 ms, never faster."""
    rebind(ctx, *POLLED)
    time.sleep(0.5)
    script = "; ".join(f"cat /sys/kernel/debug/mculink/{label}" for label in POLLED)
    out = ctx.m.out(f"cat /proc/uptime; {script}; sleep 2; cat /proc/uptime; {script}").splitlines()
    t0, t1 = float(out[0].split()[0]), float(out[3].split()[0])

    def n(line):
        w = line.split()
        return int(w[w.index("transfers") + 1])
    asked = {label: n(out[4 + i]) - n(out[1 + i]) for i, label in enumerate(POLLED)}
    periods = (t1 - t0) / 0.002
    # the gaps between transfers, from the kernel's own record of when each ended
    gaps = {}
    for label in POLLED:
        recs = first_records(ctx, label)
        times = [r[0] for r in recs if r[3]]
        gaps[label] = min(b - a for a, b in zip(times, times[1:], strict=False)) if len(times) > 1 else 0
    ok = all(periods * 0.5 <= c <= periods + 2 for c in asked.values()) and all(g >= 2_000_000 for g in gaps.values())
    return ok, (f"{asked} transfers in {t1 - t0:.2f} s of the machine's time ({periods:.0f} periods); the shortest gap "
                f"between two transfers' ends in the driver's record: " + ", ".join(f"{k} {v / 1e6:.3f} ms" for k, v in gaps.items()))


@case("link.gated-idle")
def link_gated_idle(ctx):
    """A gated device with its line idle is not clocked."""
    ctx.m.drain()
    before = {label: counters(ctx, label)["transfers"] for label in GATED}
    time.sleep(2)
    after = {label: counters(ctx, label)["transfers"] for label in GATED}
    heard = {label: len(ctx.m.take(label, 0)) for label in GATED}
    ok = before == after and not any(heard.values())
    return ok, f"transfers in two idle seconds: {({k: after[k] - before[k] for k in GATED})}; bytes on the sockets {heard}"


@case("link.zeros-first")
def link_zeros_first(ctx):
    """Zeros of the longer length until the first write, then the written frame on every
    transfer (the power controller is never sent zeros: power.starting-frame)."""
    f = facts(ctx)
    m = ctx.m
    pw = f["panel"]["wire"]
    # a polled microcontroller's model hands on a period's bytes only when they differ from the
    # period before: a frame stands on its link before the rebind, so the zeros after it show
    m.out(f"xzt link write panel {frame_of(f['panel']['write'], 0x01).hex()}")
    time.sleep(0.2)
    m.drain()
    rebind(ctx, "mixer", "panel")
    w = f["mixer"]["wire"]
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", b"\x10")))
    first = m.recv("mixer", w)
    frame = frame_of(f["mixer"]["write"], 0x21)
    sent = m.out(f"xzt link write mixer {frame.hex()}")
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", b"\x11")))
    second = m.recv("mixer", w)
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", b"\x12")))
    third = m.recv("mixer", w)
    power_first = m.recv("panel", pw)
    pframe = frame_of(f["panel"]["write"], 0x40)
    m.out(f"xzt link write panel {pframe.hex()}")
    power_then = m.recv("panel", pw)
    rebind(ctx, "mixer", "panel")
    m.drain()
    padded = frame + bytes(w - len(frame))
    ok = first == bytes(w) and sent.startswith("sent") and second == padded and third == padded \
        and power_first == bytes(pw) and power_then == pframe + bytes(pw - len(pframe))
    return ok, (f"mixer: the first transfer {w} bytes, all zero: {first == bytes(w)}; after a write of {len(frame)} the next two transfers "
                f"each the frame: {second == padded}, {third == padded}; panel: zeros of {pw} first: {power_first == bytes(pw)}, "
                f"then the written frame: {power_then[:len(pframe)] == pframe}")


@case("link.changes-only")
def link_changes_only(ctx):
    """A reply equal to the last delivered is not delivered; one after every open and after
    not answering."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "panel")
    r1, r2 = reply(ctx, "panel", b"\x01\x02"), reply(ctx, "panel", b"\x03\x04")
    m.send("panel", r1)
    time.sleep(0.2)
    read(ctx, "panel", 70, 300)  # what was queued since binding, before any reader
    at_open = [r for r in read(ctx, "panel", 10, 400) if r[0] == "frame"]
    bg = Background(ctx, "xzt link read panel 20 1500")
    time.sleep(0.4)
    m.send("panel", r2)
    time.sleep(0.4)
    m.send("panel", r2)
    _, out = bg.join()
    polled = [r for r in records(out) if r[0] == "frame"]
    reopened = [r for r in read(ctx, "panel", 10, 400) if r[0] == "frame"]
    m.send("panel", reply(ctx, "panel"))
    # a gated device: the same reply again, then again after it was not answering
    rebind(ctx, "jog-l")
    m.drain()
    a = reply(ctx, "jog-l", b"\x0a")
    bg = Background(ctx, "xzt link read jog-l 20 3500")
    time.sleep(0.4)
    m.send("jog-l", on_wire(ctx, "jog-l", a))
    time.sleep(0.4)
    m.send("jog-l", on_wire(ctx, "jog-l", a))
    time.sleep(0.4)
    m.out(f"xzt link write jog-l {frame_of(f['jog-l']['write'], 1).hex()}")
    time.sleep(1.0)
    m.send("jog-l", on_wire(ctx, "jog-l", a))
    _, out = bg.join()
    gated = [(r[0], r[1:3]) if r[0] == "state" else ("frame", r[4]) for r in records(out)]
    rebind(ctx, "jog-l")
    m.drain()
    want_gated = [("state", (0, 0)), ("frame", a), ("state", (1, 1)), ("state", (0, 0)), ("frame", a)]
    ok = [r[4] for r in at_open] == [r1] and [r[4] for r in polled] == [r1, r2] and [r[4] for r in reopened] == [r2] \
        and gated == want_gated
    return ok, (f"panel: at an open {len(at_open)} record of the reply standing; a reader open across a change and a repeat "
                f"read {len(polled)} ({'the old then the new' if [r[4] for r in polled] == [r1, r2] else 'not the two'}); "
                f"opened again {len(reopened)}; jog-l, the same reply twice, then not answering, then the same reply: "
                + ", ".join(k if k == 'frame' else f"state {v[0]} {v[1]}" for k, v in gated))


@case("link.record")
def link_record(ctx):
    """A record is the header and exactly the read length, next in sequence, stamped."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "mixer")
    m.drain()
    n = f["mixer"]["read"]
    a = reply(ctx, "mixer", frame_of(n - 4, 0x30))
    b = reply(ctx, "mixer", frame_of(n - 4, 0x60))
    t0 = uptime(ctx)
    m.send("mixer", on_wire(ctx, "mixer", a))
    time.sleep(0.3)
    m.send("mixer", on_wire(ctx, "mixer", b))
    time.sleep(0.3)
    t1 = uptime(ctx)
    got = read(ctx, "mixer", 2, 1500, frames=True)
    frames = [r for r in got if r[0] == "frame"]
    m.drain()
    ok = len(frames) == 2 and [r[1] for r in frames] == [0, 1] and all(r[2] == n for r in frames) \
        and [r[4] for r in frames] == [a, b] and t0 - 0.02 <= frames[0][3] / 1e9 < frames[1][3] / 1e9 <= t1 + 0.02
    return ok, (f"{len(frames)} frames: " + "; ".join(f"seq {r[1]}, {r[2]} bytes, at {r[3] / 1e9:.3f} s, "
                                                      f"{'the reply sent' if r[4] in (a, b) else 'not the reply'}" for r in frames)
                + f"; sent between {t0:.2f} s and {t1:.2f} s of the machine's clock")


@case("link.calls")
def link_calls(ctx):
    """Poll, a short buffer and a wrong-length write behave as the spec says: poll times out
    with nothing waiting and wakes when a frame arrives; a buffer too small is refused, not
    truncated; a write of any length but the write length is refused."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "jog-r")
    m.drain()
    idle = m.out("xzt link wait jog-r 300")
    bg = Background(ctx, "xzt link wait jog-r 3000")
    time.sleep(0.5)
    m.send("jog-r", on_wire(ctx, "jog-r", reply(ctx, "jog-r", b"\x05")))
    _, woke = bg.join()
    short = m.out("xzt link short jog-r")
    w = f["power"]["write"]
    wrong = [m.out(f"xzt link write power {bytes(n).hex()} nb").split()[0] for n in (w - 1, w + 1, f["power"]["read"])]
    rebind(ctx, "jog-r")
    m.drain()
    ok = idle == "timeout" and woke == "readable" and short == "EINVAL" and wrong == ["EINVAL"] * 3
    return ok, f"poll with nothing waiting: {idle}; with a frame arriving: {woke}; a short buffer: {short}; writes of {w - 1}, {w + 1}, {f['power']['read']} bytes: {wrong}"


@case("link.send-polled")
def link_send_polled(ctx):
    """A frame for a polled device goes out with its next transfer and stays."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "panel")
    time.sleep(0.2)
    m.drain()
    frame = frame_of(f["panel"]["write"], 0x55)
    m.out(f"xzt link write panel {frame.hex()}")
    out = m.recv("panel", f["panel"]["wire"])
    time.sleep(0.5)
    recs = first_records(ctx, "panel")
    flags = [r[4] for r in recs if r[3]]
    turned = flags.index(1) if 1 in flags else len(flags)
    after = flags[turned:]
    rebind(ctx, "panel")
    m.drain()
    ok = out[:len(frame)] == frame and len(after) >= 10 and all(after)
    return ok, (f"the frame on the next transfer: {out[:len(frame)] == frame}; then {len(after)} transfers in the driver's record, "
                f"{sum(after)} of them sending it ({turned} of zeros before the write)")


@case("link.send-gated")
def link_send_gated(ctx):
    """A frame for a gated device waits for its line and goes out when it comes."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "jog-l")
    m.drain()
    frame = frame_of(f["jog-l"]["write"], 0x66)
    m.out(f"xzt link write jog-l {frame.hex()}")
    early = m.recv("jog-l", 1, timeout=0.4)
    m.send("jog-l", on_wire(ctx, "jog-l", reply(ctx, "jog-l", b"\x07")))
    out = m.recv("jog-l", f["jog-l"]["wire"])
    rebind(ctx, "jog-l")
    m.drain()
    ok = early == b"" and out[:len(frame)] == frame
    return ok, f"before the line: {len(early)} bytes out; with it: the frame {out[:len(frame)] == frame}"


@case("link.ready-timeout")
def link_ready_timeout(ctx):
    """A line that never comes is "not answering" after 500 ms, and other devices go on."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "jog-l", "panel")
    time.sleep(0.2)
    m.drain()
    bg = Background(ctx, "xzt link read jog-l 2 2500")
    time.sleep(0.4)
    written = float(m.out(f"cut -d' ' -f1 /proc/uptime; xzt link write jog-l {frame_of(f['jog-l']['write'], 0x10).hex()} > /dev/null").split()[0])
    time.sleep(0.2)
    pframe = frame_of(f["panel"]["write"], 0x77)
    m.out(f"xzt link write panel {pframe.hex()}")
    power = m.recv("panel", f["panel"]["wire"], timeout=1)
    _, out = bg.join()
    recs = records(out)
    m.send("jog-l", on_wire(ctx, "jog-l", reply(ctx, "jog-l")))
    time.sleep(0.2)
    rebind(ctx, "jog-l", "panel")
    m.drain()
    at_rest(ctx)
    late = [r for r in recs if r[0] == "state" and r[1] == 1]
    after = late[0][4] / 1e9 - written if late else None
    ok = bool(late) and late[0][2] == 1 and 0.48 <= after <= 1.0 and power[:len(pframe)] == pframe
    return ok, (f"jog-l: not answering, reason {late[0][2] if late else '-'}, {after if after is None else round(after, 3)} s after the write "
                f"(the machine's clock, the write's time read 10 ms coarse); the panel's frame went out meanwhile: {power[:len(pframe)] == pframe}")


@case("link.writable")
def link_writable(ctx):
    """While a frame waits the node is not writable and a non-blocking write is refused; once
    it has gone the next is taken at once."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "jog-l")
    m.drain()
    w = f["jog-l"]["write"]
    first = m.out(f"xzt link write jog-l {frame_of(w, 1).hex()} nb")
    refused = m.out(f"xzt link write jog-l {frame_of(w, 2).hex()} nb")
    m.send("jog-l", on_wire(ctx, "jog-l", reply(ctx, "jog-l")))
    went = m.recv("jog-l", f["jog-l"]["wire"])
    time.sleep(0.1)
    again = m.out(f"xzt link write jog-l {frame_of(w, 3).hex()} nb")
    rebind(ctx, "jog-l")
    m.drain()
    ok = first == "sent full" and refused == "EAGAIN full" and went[:w] == frame_of(w, 1) and again == "sent full"
    return ok, f"the first write: {first}; a second while it waits: {refused}; after it went: {again}"


@case("link.sequence")
def link_sequence(ctx):
    """310 distinct frames written without blocking reach the far end once each, in order, with
    a reader beside."""
    m = ctx.m
    f = facts(ctx)
    label, count = "jog-l", 310
    w, wire = f[label]["write"], f[label]["wire"]
    rebind(ctx, label)
    m.drain()
    bg = Background(ctx, f"xzt link sequence {label} {w} {count}", timeout=120)
    time.sleep(0.5)
    answer = on_wire(ctx, label, reply(ctx, label))
    queued = 4096 // wire - 1
    seen, data, unsent = [], b"", b""
    started = time.time()
    while time.time() - started < 90 and len(seen) < count:
        if not unsent:
            unsent = answer * queued
        unsent = unsent[m.offer(label, unsent):]
        data += m.take(label, 0.2)
        whole = len(data) // wire * wire
        for k in range(0, whole, wire):
            n = data[k] << 8 | data[k + 1]
            if not seen or seen[-1] != n:
                seen.append(n)
        data = data[whole:]
    took = time.time() - started
    _, out = bg.join()
    rebind(ctx, label)
    m.drain()
    words = out.split()
    ok = words[:2] == ["written", str(count)] and seen == list(range(count)) and len(words) == 6 and int(words[5]) > 0
    missing = sorted(set(range(count)) - set(seen))[:5]
    return ok, f"the writer: {out.strip()}; the far end: {len(seen)} distinct frames, in order: {seen == list(range(count))}, missing {missing}; {took:.1f} s"


@case("link.state")
def link_state(ctx):
    """Not answering and answering again are state records, in order with the frames: each
    carries the number of the frame after it."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "jog-r")
    m.drain()
    bg = Background(ctx, "xzt link read jog-r 4 3000")
    time.sleep(0.4)
    m.out(f"xzt link write jog-r {frame_of(f['jog-r']['write'], 0x20).hex()}")
    time.sleep(1.0)
    m.send("jog-r", on_wire(ctx, "jog-r", reply(ctx, "jog-r", b"\x09")))
    _, out = bg.join()
    recs = records(out)
    rebind(ctx, "jog-r")
    m.drain()
    kinds = [("state", r[1], r[2]) if r[0] == "state" else ("frame",) for r in recs]
    seqs = [r[3] if r[0] == "state" else r[1] for r in recs]
    times = [r[4] for r in recs if r[0] == "state"]
    ok = kinds == [("state", 0, 0), ("state", 1, 1), ("state", 0, 0), ("frame",)] and len(set(seqs)) == 1 and times == sorted(times)
    return ok, f"read in order: {' | '.join(' '.join(map(str, k)) for k in kinds)}; numbers {seqs}"


@case("link.first")
def link_first(ctx):
    """The debugfs record of the first transfers holds them in its format: numbered from 0,
    in time order, the read length, the reply as received."""
    m = ctx.m
    rebind(ctx, "panel")
    r = reply(ctx, "panel", b"\x42")
    m.send("panel", r)
    time.sleep(0.5)
    recs = first_records(ctx, "panel")
    m.send("panel", reply(ctx, "panel"))
    n = facts(ctx)["panel"]["read"]
    numbers = [x[1] for x in recs]
    times = [x[0] for x in recs]
    ok = len(recs) > 50 and numbers == list(range(len(recs))) and times == sorted(times) and all(x[2] == n for x in recs) \
        and all(x[3] == 1 for x in recs) and recs[-1][5] == r
    return ok, (f"{len(recs)} records; numbered from 0 without a gap: {numbers == list(range(len(recs)))}; times in order: "
                f"{times == sorted(times)}; length {set(x[2] for x in recs)}; all went: {all(x[3] == 1 for x in recs)}; "
                f"the last holds the reply standing: {bool(recs) and recs[-1][5] == r}")


@case("link.spidev")
def link_spidev(ctx):
    """Handed to spidev, bytes cross both ways, a gated device's line asserts while it has
    bytes, and the shared bus's chip selects keep its two devices apart. The devices are given
    back to mculink, one device event each."""
    m = ctx.m
    f = facts(ctx)
    devs = " ".join(f[label]["spi"] for label in MCUS)
    m.out(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind; "
          "echo spidev > /sys/bus/spi/devices/$d/driver_override; echo $d > /sys/bus/spi/drivers/spidev/bind; done")
    m.drain()
    mosi = bytes(range(1, 9))
    seen = []

    def level(label):
        line = f[label]["line"]
        return (m.qmp.word(line[1] + 8) >> line[2]) & 1 if line else None

    def xfer(label):
        spi = f[label]["spi"]
        out = m.out(f"xzt spi /dev/spidev{spi[3:]} {f[label]['hz']} {mosi.hex()}")
        return bytes.fromhex(out.split()[1]) if out.startswith("rx ") else b""
    ok = True
    for label in MCUS:
        if label in POLLED:
            rest = reply(ctx, label) if label == "panel" else power_reply(ctx)
            before = level(label)
            rx = xfer(label)
            got = m.recv(label, 8)
            good = rx == rest[:8] and got == mosi
            seen.append(f"{label}: its reply at rest on MISO {rx == rest[:8]}, MOSI at its socket {got == mosi}"
                        + (f", request line {before}" if before is not None else ""))
        else:
            idle = level(label)
            back = bytes(0x10 + k for k in range(8))
            m.send(label, back)
            time.sleep(0.3)
            asserted = level(label)
            rx = xfer(label)
            after = level(label)
            got = m.recv(label, 8)
            good = idle == 1 and asserted == 0 and rx == back and after == 1 and got == mosi
            seen.append(f"{label}: line {idle} idle, {asserted} with bytes queued, {after} after; MISO the bytes {rx == back}, MOSI at its socket {got == mosi}")
        ok &= good
    # the shared bus: power and panel, each under its own chip select
    m.send("panel", reply(ctx, "panel", b"\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8"))
    time.sleep(0.3)
    m.drain()
    rx_power = xfer("power")
    leak = m.recv("panel", 1, timeout=0.3)
    m.recv("power", 8)
    rx_panel = xfer("panel")
    apart = rx_power == power_reply(ctx)[:8] and leak == b"" and rx_panel[:8] == bytes.fromhex("b1b2b3b4b5b6b7b8")
    seen.append(f"shared bus: power answers for power {rx_power == power_reply(ctx)[:8]}, panel hears nothing of it {leak == b''}, "
                f"panel answers under its own select {rx_panel[:8] == bytes.fromhex('b1b2b3b4b5b6b7b8')}")
    m.send("panel", reply(ctx, "panel"))
    out = m.out("xzt uevents 3000 mcu- > /tmp/uevents & sleep 0.5; "
                f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/spidev/unbind; "
                "echo > /sys/bus/spi/devices/$d/driver_override; echo $d > /sys/bus/spi/drivers/mculink/bind; done; wait; cat /tmp/uevents")
    events = sorted(out.splitlines()[1:])
    back_ok = events == sorted(f"add misc mcu-{label}" for label in MCUS)
    seen.append(f"given back: {', '.join(events)}")
    m.drain()
    at_rest(ctx)
    return ok and apart and back_ok, "; ".join(seen)
