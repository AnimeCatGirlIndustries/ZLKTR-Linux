# SPDX-License-Identifier: GPL-2.0-only
"""The microcontroller links (xz/docs/mculink/spec/README.md), seen from the machine's far
ends: the five microcontrollers, each a model of its firmware (the spec's file a link), which
answers by itself. A case stands a microcontroller's inputs through its socket, reads there
what the SoC sent, and reads over the monitor what the model made of it (transfers seen,
frames accepted and refused). What a device is (its label, its bus, its lines) is read from
the tree the machine booted; its lengths from the driver's own line at binding
("/dev/mcu-erp: 36 bytes read, 116 written, ..."). A frame ends with its check, a
CRC-16/X-25 over the bytes before it, high byte first, then two zero bytes."""
import base64
import functools
import re
import struct
import threading

from .. import tree
from ..machine import MCUS, NODE, POLLED, WRITTEN
from . import case

GATED = tuple(label for label in MCUS if label not in POLLED + WRITTEN)
# a node label in the tree -> the microcontroller's name in xz-emu, which the cases use
DEVICE = {node: label for label, node in NODE.items()}
# the bus the power controller and the panel's update port share, each under its own select
SHARED = ("erp", "panel")
JOGS = ("jog-l", "jog-r")
# the power controller's reply: the power switch's byte, 1 on and 0 off (the spec)
SWITCH_AT = 27
# where the driver puts its counter in a written frame, high byte first (the spec)
COUNTER_AT = {"mixer": 8, "jog-l": 78, "jog-r": 78}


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


def content(label, frame):
    """A written frame as its content: the bytes the driver owns, its counter (the mixer, a
    jog) and its check with the two zeros after it, cleared. What a case compares of what the
    far end heard against what it wrote."""
    f = bytearray(frame)
    if label in COUNTER_AT:
        f[COUNTER_AT[label]:COUNTER_AT[label] + 2] = b"\0\0"
    f[len(f) - 4:] = bytes(4)
    return bytes(f)


def counter_of(label, frame):
    return int.from_bytes(frame[COUNTER_AT[label]:COUNTER_AT[label] + 2], "big")


def facts(ctx):
    """What the cases need of the links, read once a boot: the microcontroller's name (xz-emu's)
    -> its SPI device, lengths, lines and speed. The tree and the driver name it by its node's
    label (NODE)."""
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
            node = tree.text(props, "label")
            by_label[DEVICE.get(node, node)] = {"hz": tree.cells(props, "spi-max-frequency")[0], "line": line, "node": node}
    m = ctx.m
    out = m.out("for d in /sys/bus/spi/devices/*; do [ -e $d/of_node/label ] && echo ${d##*/} $(cat $d/of_node/label); done; dmesg")
    for line in out.splitlines():
        w = line.split()
        if len(w) == 2 and DEVICE.get(w[1], w[1]) in by_label:
            by_label[DEVICE.get(w[1], w[1])]["spi"] = w[0]
        if found := re.search(r"/dev/mcu-(\S+): (\d+) bytes read, (\d+) written", line):
            dev = DEVICE.get(found[1], found[1])
            by_label[dev]["read"] = int(found[2])
            by_label[dev]["write"] = int(found[3])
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
    """What a gated microcontroller's socket takes as its inputs: a reply, then zeros to the
    longer of its two lengths. The model answers with the reply's input fields, in a reply
    whose state bits and check are its own."""
    return data + bytes(facts(ctx)[label]["wire"] - len(data))


def jog_reply(ctx, label, **at):
    """A jog's reply as its firmware gives it at rest (the spec's jog.md): the calibration
    pair, no period, its version; single bytes by offset over that."""
    return reply(ctx, label, **{"b2": 0x44, "b10": 0xff, "b11": 0xff, "b16": 0x04, "b17": 0x08, **at})


def panel_echo(frame):
    """The panel's reply once it has accepted `frame`: the frame's first twelve bytes, its
    version, its check (the spec's panel.md)."""
    return stamp(frame[:12] + b"\x01\x00\x00\x00" + bytes(4))


def good(ctx, label, tag):
    """A frame of the write length that its microcontroller accepts (the check passes there)
    and that asks nothing of it: byte 0, where the mixer's and the jogs' standby and test
    requests are, is zero. `tag` tells one from another by content (the counter and the check
    are the driver's): the panel's twelve echoed bytes, the mixer's byte 40 (in player 3's
    record, which the mixer reads only when byte 11 says it is there: never here), a jog's
    light value (3)."""
    f = bytearray(facts(ctx)[label]["write"])
    if label == "panel":
        f[0:12] = bytes([tag]) * 12
    elif label == "mixer":
        f[40] = tag
    else:
        f[3] = tag
    return stamp(bytes(f))


def power_reply(ctx, on=True):
    return reply(ctx, "erp", **{f"b{SWITCH_AT}": int(on)})


def at_rest(ctx):
    """The power controller's inputs at rest: its switch on. (The panel has no inputs; the
    mixer's and the jogs' are zero until a case stands some, and it puts them back.)"""
    ctx.facts.pop("links", None)
    if ctx.m is None:
        return
    f = facts(ctx)
    if "erp" in f:
        ctx.m.send("erp", power_reply(ctx))
    ctx.m.passes(0.1)


def rebind(ctx, *labels):
    """Unbind and bind devices, so each starts afresh: no frame written, sequence from 0,
    the debugfs record of first transfers begun again. True once every node is back."""
    f = facts(ctx)
    devs = " ".join(f[label]["spi"] for label in labels)
    nodes = " ".join(f"/dev/mcu-{NODE[label]}" for label in labels)
    status, _ = ctx.m.sh(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind; done; "
                         f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/bind; done; "
                         f"for i in $(seq 50); do ok=1; for n in {nodes}; do [ -e $n ] || ok=0; done; "
                         "[ $ok = 1 ] && exit 0; sleep 0.1; done; exit 1")
    ctx.m.passes(0.05)
    return status == 0


def counters(ctx, label):
    """The link's counts, from its node's stats attribute (every variant)."""
    w = ctx.m.out(f"cat /sys/class/misc/mcu-{NODE[label]}/stats").split()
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
    return records(ctx.m.out(f"xzt link read {NODE[label]} {n} {ms}{' frames' if frames else ''}", timeout=ms / 1000 + 30))


class Background:
    """A guest command run beside the case; `result` once joined."""

    def __init__(self, ctx, cmd, timeout=60):
        self.result = (255, "")
        self.t = threading.Thread(target=lambda: setattr(self, "result", ctx.m.sh(cmd, timeout)), daemon=True)
        self.t.start()

    def join(self):
        self.t.join()
        return self.result


class Asking(Background):
    """A guest command that asks the case to act and waits for its answer (`xzt ask` and the
    verbs' `asked`): `asked` returns once it has, the case acts, `done` lets it go on. The
    guest's part is then ordered by what the case did and not by a time it was given. Its output
    comes at its end, so the case knows whose request it is by there being one asker: one left
    by a case that failed gives up in 60 s of the guest's, and the next waits for that."""

    def __init__(self, ctx, cmd, timeout=120):
        left = ctx.m.asker
        if left is not None and left.t.is_alive() and not ctx.m.until(lambda: not left.t.is_alive(), 150):
            raise RuntimeError("a program of an earlier case still asks")
        self.m, self.number = ctx.m, ctx.m.qmp.get("/machine", "asked")
        ctx.m.asker = self
        super().__init__(ctx, cmd, timeout)

    def asked(self, seconds=60):
        want = self.number + 1
        now = lambda: self.m.qmp.get("/machine", "asked")  # noqa: E731
        self.m.until(lambda: now() == want or not self.t.is_alive(), seconds)
        if now() != want:
            status, out = self.result
            raise RuntimeError("the guest's program did not ask: " + ("still running" if self.t.is_alive() else f"ended {status}: {out.strip() or 'nothing'}"))
        self.number, self.resets = want, self.m.resets()

    def done(self):
        if self.m.resets() != self.resets:
            raise RuntimeError("the machine was reset between the guest's request and its answer")
        self.m.qmp.set("/machine", "done", self.number)


def carried(ctx, label, reply):
    """A gated device given a reply, once its link has carried it: whether it did. (A jog has no
    link for the first 6 s after its supply comes.)"""
    m = ctx.m
    m.send(label, on_wire(ctx, label, reply))
    n = m.sent[label]  # every one since the machine's start: one sent before may be unread yet
    return m.far_reaches(label, "carried", n, timeout=20) >= n


def reader(ctx, label, how):
    """`xzt link read` of a node beside the case, `how` its count, time and rest: returned once
    the node is open, since an open passes over what came before it."""
    bg = Background(ctx, f"xzt link read {NODE[label]} {how}")
    is_open = f"ls -l /proc/[0-9]*/fd 2>/dev/null | grep -q ' /dev/mcu-{NODE[label]}$'"
    if not ctx.m.until(lambda: not bg.t.is_alive() or ctx.m.sh(is_open)[0] == 0, 20):
        raise RuntimeError(f"no reader opened {NODE[label]} in 20 s of the machine's clock")
    return bg


def frame_of(n, first):
    return bytes((first + k) & 0xFF for k in range(n))


def first_records(ctx, label):
    """The debugfs record of the first transfers: (t_ns, number, len, went, nonzero, reply) each."""
    blob = base64.b64decode(ctx.m.out(f"base64 /sys/kernel/debug/mculink/{NODE[label]}.first", timeout=120))
    n = facts(ctx)[label]["read"]
    size = 16 + n
    return [struct.unpack_from("<QIHBB", blob, i) + (blob[i + 16:i + size],) for i in range(0, len(blob) - size + 1, size)]


def uptime(ctx):
    return float(ctx.m.out("cut -d' ' -f1 /proc/uptime"))


# ---- the cases ----

def jogs_silent(m):
    """Wait until each jog has met a transfer since this was called: those that have not. A jog has
    no link for 6 s after its supply comes (the jog's spec, starting), and one asked for something
    before then does not answer, which is no fault."""
    def met():
        return {j: sum(m.far(j, "accepted", "refused").values()) for j in JOGS}
    before = met()
    silent = list(JOGS)

    def none_is():
        silent[:] = [j for j, n in met().items() if n == before[j]]
        return not silent
    m.until(none_is, 10)
    return silent


def link_case(name, boot="utility"):
    """A case that asks something of the links, registered as `case` does: it begins once both jogs
    run, whichever cases a run was given and whatever start the one before it left."""
    def register(fn):
        @functools.wraps(fn)
        def begun(ctx):
            silent = jogs_silent(ctx.m)
            return (False, f"{' and '.join(silent)} met no transfer in 10 s") if silent else fn(ctx)
        return case(name, boot=boot)(begun)
    return register


@case("link.nodes")
def link_nodes(ctx):
    """The five nodes exist, one per microcontroller, bound to mculink."""
    f = facts(ctx)
    out = ctx.m.out("for d in /sys/bus/spi/devices/*; do [ -e $d/of_node/label ] || continue; "
                    "echo $(cat $d/of_node/label) $(basename $(readlink $d/driver) 2>/dev/null); done; ls /dev/mcu-*")
    bound = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
    nodes = [w for w in out.split() if w.startswith("/dev/mcu-")]
    ok = sorted(f) == sorted(MCUS) and all(bound.get(NODE[label]) == "mculink" for label in f) \
        and sorted(nodes) == sorted(f"/dev/mcu-{NODE[label]}" for label in MCUS)
    return ok, f"the tree's {len(f)} devices: " + ", ".join(f"{label} ({NODE[label]}) on {f[label].get('spi')} bound to {bound.get(NODE[label])}" for label in f) \
        + f"; nodes {' '.join(nodes)}"


def rates(ctx, labels, seconds=2):
    """Each device's transfers over `seconds` of the machine's time, by the driver's count:
    ({label: count}, the time it was)."""
    script = "; ".join(f"cat /sys/class/misc/mcu-{NODE[label]}/stats" for label in labels)
    out = ctx.m.out(f"cat /proc/uptime; {script}; sleep {seconds}; cat /proc/uptime; {script}").splitlines()
    k = len(labels)
    t0, t1 = float(out[0].split()[0]), float(out[k + 1].split()[0])

    def n(line):
        w = line.split()
        return int(w[w.index("transfers") + 1])
    return {label: n(out[k + 2 + i]) - n(out[1 + i]) for i, label in enumerate(labels)}, t1 - t0


def gap_range(ctx, label, sending=False):
    """The shortest and the longest time between two transfers' ends in the driver's record of
    first transfers (of those that carried a written frame, if `sending`), in ns, and how many
    transfers that is of."""
    times = [r[0] for r in first_records(ctx, label) if r[3] and (r[4] or not sending)]
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    return (min(gaps) if gaps else 0), (max(gaps) if gaps else 0), len(times)


@link_case("link.polled-rate")
def link_polled_rate(ctx):
    """The polled power controller is asked every 2 ms from one transfer's start to the next,
    as stock paces it, never faster, and it keeps that period while the gated three are clocked
    at every assertion of their lines (it runs on a real-time worker of its own). The driver's
    record has each transfer's end, not its start: the bus is shared with the panel's update
    port, so a transfer that waited for one there ends late and the next, started on time, can
    end close after it. So the record is asked for a mean of 2 ms or more between ends, and the
    count for no more than a period's and at least half of them (the machine's processors run at a
    speed the host's load sets: on the unit, key a396bc29, 97 %). That no start comes
    sooner than 2 ms after the last is link.zig's (its host tests)."""
    rebind(ctx, *POLLED)
    ctx.m.passes(0.5)
    asked, seconds = rates(ctx, POLLED)
    periods = seconds / 0.002
    # the gaps between transfers, from the kernel's own record of when each ended
    times = {label: [r[0] for r in first_records(ctx, label) if r[3]] for label in POLLED}
    least = {label: min((b - a for a, b in zip(t, t[1:], strict=False)), default=0) for label, t in times.items()}
    mean = {label: (t[-1] - t[0]) / (len(t) - 1) if len(t) > 1 else 0 for label, t in times.items()}
    ok = all(periods * 0.5 <= c <= periods + 2 for c in asked.values()) and all(v >= 1_990_000 for v in mean.values())
    return ok, (f"{asked} transfers in {seconds:.2f} s of the machine's time ({periods:.0f} periods); between two transfers' ends "
                f"in the driver's record, the shortest and the mean: " + ", ".join(f"{k} {least[k] / 1e6:.3f} and {mean[k] / 1e6:.3f} ms" for k in POLLED))


@link_case("link.gated-pace")
def link_gated_pace(ctx):
    """A gated device is clocked once per assertion of its ready line, with no least gap: with a
    frame its microcontroller accepts standing, over two seconds the far end accepting as many
    as the driver counts and refusing none (a second transfer into one assertion would reach a
    microcontroller still busy with the frame before), no stall counted (the firmware models
    drop the line at each frame's end, so the driver never waits out a line that stayed), and
    in the driver's record the longest gap between two transfers under 500 ms, and nothing the far end counts as `lost`
    (bytes clocked while its port was not armed, its line not asserted: the driver clocked
    without the line's leave; a stall with nothing lost is the model's line, not the driver).
    (How many a second depends on how long the microcontroller holds its line away after a
    frame, which is its own: no number of them is asked.)"""
    m = ctx.m
    rebind(ctx, *GATED)
    for label in GATED:
        m.out(f"xzt link write {NODE[label]} {good(ctx, label, 0x15).hex()}")
    ctx.m.passes(0.3)
    far0 = {label: m.far(label, "accepted", "refused", "lost") for label in GATED}
    asked, seconds = rates(ctx, GATED)
    far1 = {label: m.far(label, "accepted", "refused", "lost", "lost-ns") for label in GATED}
    gaps = {label: gap_range(ctx, label, sending=True) for label in GATED}
    took = {label: far1[label]["accepted"] - far0[label]["accepted"] for label in GATED}
    refused = {label: far1[label]["refused"] - far0[label]["refused"] for label in GATED}
    lost = {label: far1[label]["lost"] - far0[label]["lost"] for label in GATED}
    lost_ns = {label: far1[label]["lost-ns"] for label in GATED if lost[label]}
    stalled = {label: counters(ctx, label).get("stalled", -1) for label in GATED}
    rebind(ctx, *GATED)
    # the far end was read before and after the driver's count: it accepted at least as many
    ok = all(0 < asked[k] <= took[k] and refused[k] == 0 and stalled[k] == 0 and lost[k] == 0 for k in GATED) \
        and all(n > 2 and most < 500_000_000 for least, most, n in gaps.values())
    return ok, (f"{asked} transfers in {seconds:.2f} s of the machine's time; the far ends accepted {took} around it and refused {refused}; "
                f"stalls counted {stalled}; the far ends' lost {lost}{f' (lost-ns {lost_ns})' if lost_ns else ''}; "
                "the shortest and the longest gap between two transfers' ends in the driver's record: "
                + ", ".join(f"{k} {least / 1e6:.3f} and {most / 1e6:.3f} ms of {n}" for k, (least, most, n) in gaps.items()))


@link_case("link.zeros-first")
def link_zeros_first(ctx):
    """A gated device is sent zeros of the longer length until the first write, then the
    written frame on every transfer; the panel's update port, written, is sent nothing until
    the first write and then that frame once (the power controller is never sent zeros:
    power.starting-frame)."""
    f = facts(ctx)
    m = ctx.m
    pw = f["panel"]["wire"]
    m.drain()
    rebind(ctx, "mixer", "panel")
    panel0 = m.far("panel", "periods")["periods"]
    w = f["mixer"]["wire"]
    # the mixer's socket hands on every transfer: all it heard from binding to the write
    m.forget("mixer")
    far0 = m.far("mixer", "accepted", "refused")
    ctx.m.passes(0.3)
    frame = good(ctx, "mixer", 0x21)
    padded = frame + bytes(w - len(frame))
    sent = m.out(f"xzt link write mixer {frame.hex()}")
    before, _ = m.find_transfer("mixer", w, lambda t: content("mixer", t) == content("mixer", padded))
    far1 = m.far("mixer", "accepted", "refused")
    after = m.recv("mixer", 20 * w)
    # each of the 20 the frame's content, its counter and check the driver's
    each = len(after) == 20 * w and all(content("mixer", after[k:k + w]) == content("mixer", padded) and stamp(after[k:k + w]) == after[k:k + w]
                                         for k in range(0, 20 * w, w))
    m.far_reaches("mixer", "accepted", far1["accepted"] + 20)
    far2 = m.far("mixer", "accepted", "refused")
    # the panel: nothing on its link since the rebind, the mixer's 20 transfers and more later
    panel_quiet = m.far("panel", "periods")["periods"] - panel0
    pframe = frame_of(f["panel"]["write"], 0x40)
    m.out(f"xzt link write {NODE['panel']} {pframe.hex()}")
    panel_then = m.recv("panel", pw)
    ctx.m.passes(0.3)
    panel_once = m.far("panel", "periods")["periods"] - panel0
    rebind(ctx, "mixer", "panel")
    m.drain()
    zeros = before is not None and len(before) >= w and before == bytes(len(before))
    took = far2["accepted"] - far1["accepted"]
    ok = zeros and sent.startswith("sent") and each and far1["refused"] > far0["refused"] \
        and took >= 20 and far2["refused"] == far1["refused"] \
        and panel_quiet == 0 and panel_then == stamp(pframe) + bytes(pw - len(pframe)) and panel_once == 1
    return ok, (f"mixer: {0 if before is None else len(before) // w} transfers of {w} bytes before the write, all zero: {zeros}, "
                f"which its far end refused ({far1['refused'] - far0['refused']} around them, accepted {far1['accepted'] - far0['accepted']}); "
                f"after a write of {len(frame)} the next 20 transfers each the frame, the driver's counter and check on it: {each}, the far end then accepting {took} "
                f"and refusing {far2['refused'] - far1['refused']}; panel: transfers before its write {panel_quiet}, the written frame on the "
                f"next, its check the driver's: {panel_then[:len(pframe)] == stamp(pframe)}, transfers in all {panel_once}")


@link_case("link.changes-only")
def link_changes_only(ctx):
    """A reply equal to the last delivered is not delivered; one after every open: a jog,
    clocked all the while, answers with its inputs. (The panel's update port is transferred only
    for a frame written: link.panel-armed.)"""
    m = ctx.m
    # a gated device, clocked all the while: its inputs the same again, then others
    rebind(ctx, "jog-l")
    m.out(f"xzt link write jog-l {good(ctx, 'jog-l', 0x12).hex()}")
    rest, x, y = (jog_reply(ctx, "jog-l", **at) for at in ({}, {"b4": 1}, {"b4": 1, "b5": 1}))
    went = [carried(ctx, "jog-l", rest)]
    far0 = m.far("jog-l", "accepted")["accepted"]
    bg = Asking(ctx, "xzt link asked jog-l")
    bg.asked()
    went += [carried(ctx, "jog-l", inputs) for inputs in (x, x, y)]
    bg.done()
    _, out = bg.join()
    answered = m.far("jog-l", "accepted")["accepted"] - far0
    gated = [(r[0], r[1:3]) if r[0] == "state" else ("frame", r[4]) for r in records(out)]
    m.send("jog-l", on_wire(ctx, "jog-l", rest))
    rebind(ctx, "jog-l")
    m.drain()
    want_gated = [("state", (0, 0)), ("frame", rest), ("frame", x), ("frame", y)]
    ok = gated == want_gated and answered >= 3 and all(went)
    return ok, (f"jog-l, answering {answered} transfers, its inputs set, the same again, then others: "
                + ", ".join(f"state {v[0]} {v[1]}" if k == "state" else {rest: "as it stood", x: "the first", y: "the other"}.get(v, v.hex()) for k, v in gated)
                + f" ({'the three replies' if gated == want_gated else 'not the three replies'})")


@link_case("link.record")
def link_record(ctx):
    """A record is the header and exactly the read length, next in sequence, stamped."""
    m = ctx.m
    f = facts(ctx)
    n = f["mixer"]["read"]
    # the mixer's keys and its selector's count: inputs its reply carries as they stand
    a = {"b16": 0x01, "b17": 0x10, "b20": 0x80, "b21": 0x03}
    b = {"b16": 0x08, "b17": 0x20, "b20": 0x7f, "b21": 0xfe}
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer")))
    ctx.m.passes(0.2)
    rebind(ctx, "mixer")
    ctx.m.passes(0.3)
    bg = reader(ctx, "mixer", "3 10000 frames")
    ctx.m.passes(0.3)
    t0 = uptime(ctx)
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", **a)))
    ctx.m.passes(0.3)
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", **b)))
    ctx.m.passes(0.3)
    t1 = uptime(ctx)
    # the reply standing at the open, then the two
    frames = [r for r in records(bg.join()[1]) if r[0] == "frame"]
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer")))
    rebind(ctx, "mixer")
    m.drain()

    def holds(r, at):
        return all(r[4][int(k[1:])] == v for k, v in at.items()) and stamp(r[4]) == r[4]
    ok = len(frames) == 3 and [r[1] - frames[0][1] for r in frames] == [0, 1, 2] and all(r[2] == n and len(r[4]) == n for r in frames) \
        and holds(frames[1], a) and holds(frames[2], b) and t0 - 0.02 <= frames[1][3] / 1e9 < frames[2][3] / 1e9 <= t1 + 0.02
    return ok, (f"{len(frames)} frames: " + "; ".join(f"seq {r[1]}, {r[2]} bytes, at {r[3] / 1e9:.3f} s, bytes 16 to 21 {r[4][16:22].hex()}, "
                                                      f"its check {'passes' if stamp(r[4]) == r[4] else 'fails'}" for r in frames)
                + f"; the inputs set between {t0:.2f} s and {t1:.2f} s of the machine's clock: 16 to 21 "
                  f"{reply(ctx, 'mixer', **a)[16:22].hex()} then {reply(ctx, 'mixer', **b)[16:22].hex()}")


POLL = "168"  # the call's number on 32-bit ARM, as /proc/PID/syscall gives it


@link_case("link.calls")
def link_calls(ctx):
    """Poll, a short buffer and a wrong-length write behave as the spec says: poll times out
    on a device that is clocked and whose reply does not change, and wakes when it changes; a
    buffer too small is refused, not truncated; a write of any length but the write length is
    refused."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "jog-r")
    m.out(f"xzt link write jog-r {good(ctx, 'jog-r', 0x13).hex()}")
    went = [carried(ctx, "jog-r", jog_reply(ctx, "jog-r"))]
    far0 = m.far("jog-r", "accepted")["accepted"]
    idle = m.out("xzt link wait jog-r 300")
    clocked = m.far("jog-r", "accepted")["accepted"] - far0
    bg = Asking(ctx, "xzt link wait jog-r asked")
    bg.asked()
    # it asks just before its poll: the change is made once the kernel says it sleeps in that call
    polling = m.until(lambda: m.out("for p in /proc/[0-9]*; do [ \"$(tr '\\0' ' ' < $p/cmdline 2>/dev/null)\" = 'xzt link wait jog-r asked ' ] "
                                    "&& cat $p/syscall; done").split()[:1] == [POLL], 20)
    went.append(carried(ctx, "jog-r", jog_reply(ctx, "jog-r", b5=1)))
    bg.done()
    _, woke = bg.join()
    short = m.out("xzt link short jog-r")
    # a node that takes writes (the power controller's refuses every write: power.outputs)
    w = f["jog-r"]["write"]
    wrong = [m.out(f"xzt link write jog-r {bytes(n).hex()} nb").split()[0] for n in (w - 1, w + 1, f["jog-r"]["read"])]
    m.send("jog-r", on_wire(ctx, "jog-r", jog_reply(ctx, "jog-r")))
    rebind(ctx, "jog-r")
    m.drain()
    ok = idle == "timeout" and clocked >= 2 and polling and woke == "readable" and all(went) and short == "EINVAL" and wrong == ["EINVAL"] * 3
    return ok, (f"poll with the reply unchanged over {clocked} transfers the far end accepted: {idle}; asleep in poll {polling}, with its inputs changing: {woke}; "
                f"a short buffer: {short}; writes to jog-r of {w - 1}, {w + 1}, {f['jog-r']['read']} bytes: {wrong}")


@link_case("link.given")
def link_given(ctx):
    """A node gives back the frame a program last wrote to it, as it was written, to another
    program after the writer's end, and the far end goes on hearing that frame: the mixer's and a
    jog's. With none written since the binding it says so (ENODATA); another length is refused,
    the power controller's node has no such call, and a file whose device was unbound says that
    it is gone, whatever it asks for (a length no device has, here)."""
    m = ctx.m
    f = facts(ctx)
    labels = ("mixer", "jog-l")
    rebind(ctx, *labels)
    lengths = {label: f[label]["write"] for label in labels}
    none = [m.out(f"xzt link given {label} {n}") for label, n in lengths.items()]
    frames = {label: good(ctx, label, 0x2c) for label in labels}
    for label in labels:
        m.out(f"xzt link write {label} {good(ctx, label, 0x2b).hex()}")
        m.out(f"xzt link write {label} {frames[label].hex()}")
    m.passes(0.3)
    far = {label: m.far(label, "accepted", "refused") for label in labels}
    back = {label: m.out(f"xzt link given {label} {n}") for label, n in lengths.items()}
    m.drain()
    heard = {label: m.find_transfer(label, n, lambda t, label=label: content(label, t) == content(label, frames[label]))[1] is not None
             for label, n in lengths.items()}
    now = {label: m.far(label, "accepted", "refused") for label in labels}
    wrong = [m.out(f"xzt link given mixer {n}") for n in (0, lengths["mixer"] - 1, lengths["mixer"] + 1, 400)]
    erp = m.out(f"xzt link given {NODE['erp']} {f['erp']['write']}")
    bg = Asking(ctx, "xzt link given mixer 400 asked")
    bg.asked()
    rebind(ctx, *labels)
    bg.done()
    gone = bg.join()[1].strip()
    m.drain()
    same = {label: back[label] == frames[label].hex() for label in labels}
    went_on = all(heard.values()) and all(now[label]["accepted"] > far[label]["accepted"] and now[label]["refused"] == far[label]["refused"] for label in labels)
    ok = none == ["ENODATA"] * 2 and all(same.values()) and went_on and wrong == ["EINVAL"] * 4 and erp == "ENOTTY" and gone == "ENODEV"
    return ok, (f"before a write: {none}; the frame last written, given back whole {same}; the far ends go on hearing and accepting it {went_on}; "
                f"other lengths: {wrong}; the power controller's node: {erp}; a file whose device is gone: {gone}")


@link_case("link.recovery", boot="recovery")
def link_recovery(ctx):
    """Recovery drives both jogs, for the maintenance program's self test. From its binding until a
    program writes, a jog is sent zeros, which it refuses, and its reply stands as it was: a key
    held is not in it. A frame written is then what its far end hears and accepts, and the key is
    in its replies."""
    m = ctx.m
    f = facts(ctx)
    got, before = {}, {label: m.far(label, "accepted")["accepted"] for label in JOGS}
    rebind(ctx, *JOGS)

    def key(label):
        """The jog's second key as an open of its node finds it, or None."""
        frames = [r for r in read(ctx, label, 1, 3000, frames=True) if r[0] == "frame"]
        return frames[0][4][5] if frames else None
    for label in JOGS:
        m.send(label, on_wire(ctx, label, jog_reply(ctx, label, b5=1)))
        n = m.sent[label]
        taken = m.far_reaches(label, "handed", n) >= n      # the model has the key, and holds it back
        first = key(label)
        now = m.far(label, "accepted", "carried")
        untouched = now["accepted"] == before[label]
        frame = good(ctx, label, 0x2d)
        m.out(f"xzt link write {label} {frame.hex()}")
        _, heard = m.find_transfer(label, f[label]["write"], lambda t, label=label, frame=frame: content(label, t) == content(label, frame))
        carried_it = m.far_reaches(label, "carried", n, timeout=20) >= n
        m.passes(0.1)
        got[label] = (taken and now["carried"] < n and first == 0, untouched, heard is not None and m.far(label, "accepted")["accepted"] > before[label], carried_it and key(label) == 1)
        m.send(label, on_wire(ctx, label, jog_reply(ctx, label)))
    rebind(ctx, *JOGS)
    m.drain()
    return all(all(x) for x in got.values()), (
        "; ".join(f"{label}: read before a write, the key held not in its reply {a}, no frame accepted {b}; the written one heard and accepted {c}, the key then read {d}"
                  for label, (a, b, c, d) in got.items()))


def sending(ctx, label):
    """From the driver's record of first transfers: how many went with zeros before the first
    that carried a frame, and whether each after it carried one."""
    flags = [r[4] for r in first_records(ctx, label) if r[3]]
    turned = flags.index(1) if 1 in flags else len(flags)
    return turned, flags[turned:]


@link_case("link.send-written")
def link_send_written(ctx):
    """A frame for a written device (the panel's update port) goes out with one transfer, at
    once, and is not sent again: the driver's record holds that one transfer, carrying it, and
    the node is writable again once it has gone."""
    m = ctx.m
    f = facts(ctx)
    rebind(ctx, "panel")
    ctx.m.passes(0.2)
    m.drain()
    frame = frame_of(f["panel"]["write"], 0x55)
    sent = m.out(f"xzt link write {NODE['panel']} {frame.hex()}")
    out = m.recv("panel", f["panel"]["wire"])
    ctx.m.passes(0.5)
    recs = [r for r in first_records(ctx, "panel") if r[3]]
    writable = m.out(f"xzt link write {NODE['panel']} {frame.hex()} nb").split()[0]
    ctx.m.passes(0.2)
    again = [r for r in first_records(ctx, "panel") if r[3]]
    rebind(ctx, "panel")
    m.drain()
    ok = sent.startswith("sent") and out[:len(frame)] == stamp(frame) and len(recs) == 1 and recs[0][4] == 1 \
        and writable == "sent" and len(again) == 2
    return ok, (f"the frame on the transfer after the write, its check the driver's: {out[:len(frame)] == stamp(frame)}; the driver's record 0.5 s later: {len(recs)} "
                f"transfer{'s' if len(recs) != 1 else ''}, {sum(r[4] for r in recs)} carrying a frame; a second write at once: {writable}, "
                f"{len(again)} transfers then")


@link_case("link.panel-armed")
def link_panel_armed(ctx):
    """Every frame written to the panel's update port is taken by its firmware, with the gated
    three clocked at every assertion of their lines beside it: 100 frames written one after
    another (each write waiting for the one before to go out) are 100 transfers its model
    accepts, none refused, none begun before its port was enabled again (`missed`), none after a
    select whose low no reading of its scan tick saw (`unseen`: the model of its firmware's
    sampling, at the read intervals measured by executing it; the select's low time is the
    driver's frame and the tree's spi-cs-hold-delay-ns); the driver counts no bad check; the
    reply to one frame more is the echo of the hundredth (its reply's lag); and nothing more is
    sent in the second after the hundred (panel.md)."""
    m = ctx.m
    rebind(ctx, "panel", *GATED)
    for label in GATED:
        m.out(f"xzt link write {NODE[label]} {good(ctx, label, 0x16).hex()}")
    ctx.m.passes(0.3)
    props = ("periods", "accepted", "refused", "unseen", "missed")
    far0 = m.far("panel", *props)
    frames = [good(ctx, "panel", 1 + k) for k in range(100)]
    status, _ = m.sh("; ".join(f"xzt link write {NODE['panel']} {fr.hex()} > /dev/null" for fr in frames), timeout=180)
    ctx.m.passes(0.2)
    far1 = m.far("panel", *props)
    ctx.m.passes(1.0)
    after = m.far("panel", "periods")["periods"] - far1["periods"]
    c = counters(ctx, "panel")
    # a reader, given the state and then the next reply: that of a frame more
    bg = reader(ctx, "panel", "2 10000")
    m.out(f"xzt link write {NODE['panel']} {good(ctx, 'panel', 0x71).hex()}")
    last = [r for r in records(bg.join()[1]) if r[0] == "frame"]
    rebind(ctx, "panel", *GATED)
    m.drain()
    d = {k: far1[k] - far0[k] for k in props}
    echoed = len(last) == 1 and last[0][4] == panel_echo(frames[-1])
    ok = status == 0 and d == {"periods": 100, "accepted": 100, "refused": 0, "unseen": 0, "missed": 0} and after == 0 \
        and c.get("bad-check") == 0 and c.get("errors") == 0 and echoed
    return ok, (f"100 frames written: the panel's model saw {d['periods']} transfers, accepted {d['accepted']}, refused {d['refused']}, "
                f"unseen {d['unseen']}, missed {d['missed']}; in the second after, {after} more; the driver's counters {c}; "
                f"the reply to one frame more the echo of the hundredth: {echoed}")


@link_case("link.counter")
def link_counter(ctx):
    """The mixer's frames carry the driver's counter and check, the program writing content
    only (what it puts there is overwritten): with a file open for writing on the node the
    counter moves by one on every transfer, the content the frame's, the check passing; with
    none open the frame goes out exactly as it last went. The node's `counter` attribute says
    "none" before any frame and then the counter last sent; its `stats` attribute the link's
    counts. (The spec, the counter; notes/write-ring.md.)"""
    m = ctx.m
    f = facts(ctx)
    label, node = "mixer", NODE["mixer"]
    w = f[label]["wire"]
    rebind(ctx, label)
    ctx.m.passes(0.2)
    before = m.out(f"cat /sys/class/misc/mcu-{node}/counter").strip()
    # bytes the driver owns set to something it must overwrite
    frame = bytearray(good(ctx, label, 0x27))
    frame[8:10] = b"\xee\xee"
    frame[w - 4:] = b"\x5a\x5a\x5a\x5a"
    holder = Asking(ctx, f"exec 3>/dev/mcu-{node}; xzt link write {node} {bytes(frame).hex()} > /dev/null; xzt ask")
    holder.asked()
    # the frame has gone out once the counter attribute names a counter: no fixed wait, which a
    # loaded host outlasts
    for _ in range(100):
        if m.out(f"cat /sys/class/misc/mcu-{node}/counter").strip() != "none":
            break
        ctx.m.passes(0.05)
    m.forget(label)
    held = m.recv_transfers(label, w, 50)
    holder.done()
    holder.join()
    ctx.m.passes(0.3)
    m.forget(label)
    rest = m.recv_transfers(label, w, 20)
    after = m.out(f"cat /sys/class/misc/mcu-{node}/counter").strip()
    stats = counters(ctx, label)
    rebind(ctx, label)
    m.drain()
    chunks = [held[k:k + w] for k in range(0, len(held) - len(held) % w, w)]
    counts = [counter_of(label, t) for t in chunks]
    moving = len(chunks) == 50 and all(content(label, t) == content(label, bytes(frame)) and stamp(t) == t for t in chunks) \
        and all((b - a) & 0xFFFF == 1 for a, b in zip(counts, counts[1:], strict=False))
    still = [rest[k:k + w] for k in range(0, len(rest) - len(rest) % w, w)]
    standing = len(still) == 20 and len(set(still)) == 1 and stamp(still[0]) == still[0]
    told = before == "none" and standing and after == str(counter_of(label, still[0]))
    ok = moving and standing and told and stats.get("transfers", 0) > 70 and stats.get("bad-check") == 0
    return ok, (f"counter before any frame: {before}; held: {len(chunks)} transfers, counters {counts[:3]}..{counts[-2:]}, each one more, "
                f"the content and a good check on each: {moving}; no writer: {len(still)} transfers, all the same bytes: {standing}; the counter "
                f"attribute then {after} (on the wire {counter_of(label, still[0]) if still else None}); stats {stats}")


@link_case("link.send-gated")
def link_send_gated(ctx):
    """A frame for a gated device goes out with its next transfer and stays: its far end,
    which refused the zeros before it, accepts every transfer from it on."""
    m = ctx.m
    f = facts(ctx)
    wire = f["jog-l"]["wire"]
    rebind(ctx, "jog-l")
    ctx.m.passes(0.2)
    m.forget("jog-l")
    frame = good(ctx, "jog-l", 0x66)
    far0 = m.far("jog-l", "accepted", "refused")
    m.out(f"xzt link write jog-l {frame.hex()}")
    before, _ = m.find_transfer("jog-l", wire, lambda t: content("jog-l", t) == content("jog-l", frame))
    far1 = m.far("jog-l", "accepted", "refused")
    after = m.recv("jog-l", 20 * wire)
    each = len(after) == 20 * wire and all(content("jog-l", after[k:k + wire]) == content("jog-l", frame) and stamp(after[k:k + wire]) == after[k:k + wire]
                                            for k in range(0, 20 * wire, wire))
    m.far_reaches("jog-l", "accepted", far1["accepted"] + 20)
    far2 = m.far("jog-l", "accepted", "refused")
    turned, flags = sending(ctx, "jog-l")
    rebind(ctx, "jog-l")
    m.drain()
    zeros = before is not None and before == bytes(len(before))
    ok = zeros and each and far2["accepted"] - far1["accepted"] >= 20 and far2["refused"] == far1["refused"] \
        and far1["refused"] > far0["refused"] and len(flags) >= 20 and all(flags)
    return ok, (f"only zeros before it on the wire: {zeros} ({0 if before is None else len(before) // wire} transfers heard), which the far end "
                f"refused ({far1['refused'] - far0['refused']} around the write); the next 20 transfers each the frame, the driver's counter and check on it: {each}; "
                f"the far end then accepted {far2['accepted'] - far1['accepted']} and refused {far2['refused'] - far1['refused']}; "
                f"the driver's record: {turned} of zeros, then {sum(flags)} of {len(flags)} sending it")


def burst_frame(n, attempt):
    """xzt link burst's frame for an attempt."""
    f = bytearray((attempt * 5 + k) & 0xFF for k in range(n))
    f[0:4] = attempt.to_bytes(4, "big")
    f[n - 4:n - 1] = b"\xff\xff\xff"
    return bytes(f)


def distinct(label, data, wire, first, frame_at, number_at):
    """What a gated socket heard, whole transfers since it was forgotten: whether it is zeros,
    then from one holding `first` whole expected frames only (by content, each with the
    driver's counter and a check that passes), and the frames' numbers, repeats of one after
    another counted once."""
    if len(data) % wire:
        return False, []
    chunks = [data[k:k + wire] for k in range(0, len(data), wire)]
    i = 0
    while i < len(chunks) and chunks[i] == bytes(wire):
        i += 1
    if i == len(chunks) or content(label, chunks[i]) != content(label, first):
        return False, []
    numbers = []
    for t in chunks[i:]:
        n = number_at(t)
        if content(label, t) != content(label, frame_at(n)) or stamp(t) != t:
            return False, numbers
        if not numbers or numbers[-1] != n:
            numbers.append(n)
    return True, numbers


@link_case("link.writable")
def link_writable(ctx):
    """While a frame waits the node is not writable and a non-blocking write is refused; once
    it has gone the next is taken. Frames written one straight after another for 40 ms without
    waiting, poll asked before each: some are refused, every one of those after poll said not
    writable, none after it said writable; and the far end hears the taken ones, each, in
    order, and none of the refused."""
    m = ctx.m
    f = facts(ctx)
    w, wire = f["jog-l"]["write"], f["jog-l"]["wire"]
    rebind(ctx, "jog-l")
    ctx.m.passes(0.2)
    m.forget("jog-l")
    out = m.out(f"xzt link burst jog-l {w} 40")
    words = out.split()
    if len(words) < 10 or words[0] != "attempts":
        return False, f"the writer: {out.strip()!r}"
    attempts, refused, writable_refused, full_taken = (int(words[k]) for k in (1, 3, 5, 7))
    taken = [int(x) for x in words[9:]]
    # everything the far end heard up to the last frame taken
    last = burst_frame(w, taken[-1])
    before, at_last = m.find_transfer("jog-l", wire, lambda t: content("jog-l", t) == content("jog-l", last), timeout=5)
    whole, heard = distinct("jog-l", before + at_last, wire, burst_frame(w, taken[0]), lambda n: burst_frame(w, n),
                            lambda t: int.from_bytes(t[:4], "big")) if before is not None else (False, [])
    rebind(ctx, "jog-l")
    m.drain()
    ok = len(taken) >= 3 and refused > 0 and attempts == refused + len(taken) and writable_refused == 0 and whole and heard == taken
    return ok, (f"{attempts} writes in 40 ms: {len(taken)} taken, {refused} refused with EAGAIN, each after poll said not writable but "
                f"{writable_refused}; {full_taken} taken though poll had said not writable (the frame went in between); the far end heard "
                f"zeros, then whole written frames only: {whole}, {len(heard)} distinct, the taken ones in order: {heard == taken}")


def sequence_frame(n, number):
    """xzt link sequence's frame of a number."""
    f = bytearray((number * 7 + k) & 0xFF for k in range(n))
    f[0], f[1] = number >> 8, number & 0xFF
    return bytes(f)


@link_case("link.sequence")
def link_sequence(ctx):
    """310 distinct frames written without blocking reach the far end once each, in order, with
    a reader beside."""
    m = ctx.m
    f = facts(ctx)
    label, count = "jog-l", 310
    w, wire = f[label]["write"], f[label]["wire"]
    rebind(ctx, label)
    ctx.m.passes(0.2)
    m.forget(label)
    started = m.mark()
    _, out = m.sh(f"xzt link sequence {NODE[label]} {w} {count}", timeout=120)
    # everything the far end heard up to the last frame
    last = sequence_frame(w, count - 1)
    before, at_last = m.find_transfer(label, wire, lambda t: content(label, t) == content(label, last), timeout=10)
    took = m.mark() - started
    whole, seen = distinct(label, before + at_last, wire, sequence_frame(w, 0), lambda n: sequence_frame(w, n),
                           lambda t: t[0] << 8 | t[1]) if before is not None else (False, [])
    rebind(ctx, label)
    m.drain()
    words = out.split()
    ok = words[:2] == ["written", str(count)] and whole and seen == list(range(count)) and len(words) == 6 and int(words[5]) > 0
    missing = sorted(set(range(count)) - set(seen))[:5]
    return ok, (f"the writer: {out.strip()}; the far end: zeros, then whole written frames only: {whole}, {len(seen)} distinct, in order: "
                f"{seen == list(range(count))}, missing {missing}; {took:.1f} s of the machine's clock")


@link_case("link.state")
def link_state(ctx):
    """A device that answers is state "answering", said once, before its first frame and
    carrying that frame's number; a far end that refuses every frame sent (zeros: their check
    fails there) answers all the same: the reply an open is owed, numbered after the one queued
    at binding, and no other record in 1.5 s."""
    m = ctx.m
    rebind(ctx, "jog-r")
    ctx.m.passes(0.3)
    far0 = m.far("jog-r", "accepted", "refused")
    recs = read(ctx, "jog-r", 6, 1500)
    far1 = m.far("jog-r", "accepted", "refused")
    c = counters(ctx, "jog-r")
    rebind(ctx, "jog-r")
    m.drain()
    kinds = [("state", r[1], r[2]) if r[0] == "state" else ("frame",) for r in recs]
    seqs = [r[3] if r[0] == "state" else r[1] for r in recs]
    refused, accepted = far1["refused"] - far0["refused"], far1["accepted"] - far0["accepted"]
    ok = kinds == [("state", 0, 0), ("frame",)] and seqs == [1, 1] and refused >= 2 and accepted == 0 and c["errors"] == 0
    return ok, (f"read in 1.5 s, in order: {' | '.join(' '.join(map(str, k)) for k in kinds)}; numbers {seqs}; "
                f"meanwhile the far end refused {refused} frames of zeros and accepted {accepted}; the driver's transfer errors {c['errors']}")


@link_case("link.open-fresh")
def link_open_fresh(ctx):
    """An open for reading starts from the present (the link spec's row 1): the state record,
    then the present reply and no older one, whatever was queued while no reader held the node;
    the reply's number is one more for each that was passed over or dropped."""
    m = ctx.m
    rebind(ctx, "jog-r")
    m.out(f"xzt link write jog-r {good(ctx, 'jog-r', 0x14).hex()}")
    rest, x, y, z = (jog_reply(ctx, "jog-r", **at) for at in ({}, {"b4": 1}, {"b4": 1, "b5": 1}, {"b5": 1}))
    for inputs in (rest, x, y, z):   # four replies, each delivered to the queue, with no reader
        m.send("jog-r", on_wire(ctx, "jog-r", inputs))
        ctx.m.passes(0.3)
    recs = read(ctx, "jog-r", 8, 1000)
    m.send("jog-r", on_wire(ctx, "jog-r", rest))
    rebind(ctx, "jog-r")
    m.drain()
    kinds = ["state" if r[0] == "state" else "frame" for r in recs]
    frames = [r for r in recs if r[0] == "frame"]
    numbers = [r[1] for r in frames]
    ok = kinds == ["state", "frame"] and frames[0][4] == z and numbers[0] >= 3
    return ok, (f"four replies with no reader, then an open: {' | '.join(kinds) or 'nothing'}; "
                f"the frames' numbers {numbers}; the last frame is the present reply: {bool(frames) and frames[-1][4] == z}; "
                f"older replies delivered first: {sum(1 for r in frames if r[4] != z)}")


@link_case("link.ready-edge")
def link_ready_edge(ctx):
    """A gated link's ready line interrupts once a transfer, on its assertion (the link spec's
    row 2): over two seconds of the guest's, each line's interrupts are its transfers, within
    a tenth: not twice them, and not half."""
    m = ctx.m
    f = facts(ctx)
    script = "; ".join(f"echo {label} $(grep -E ' {f[label]['spi']}$' /proc/interrupts | awk '{{print $2+$3+$4+$5}}') "
                       f"$(cat /sys/class/misc/mcu-{NODE[label]}/stats)" for label in GATED)
    out = m.out(f"{script}; sleep 2; {script}").splitlines()
    read_ = {}
    for line in out:
        w = line.split()
        read_.setdefault(w[0], []).append((int(w[1]), int(w[w.index("transfers") + 1])))
    per = {label: ((b[0] - a[0]), (b[1] - a[1])) for label, (a, b) in read_.items()}
    ok = len(per) == len(GATED) and all(n >= 50 and abs(i - n) <= n * 0.1 + 2 for i, n in per.values())
    return ok, "; ".join(f"{label}: {i} interrupts of its line for {n} transfers ({i / max(n, 1):.2f} each)" for label, (i, n) in per.items())


@link_case("link.first")
def link_first(ctx):
    """The debugfs record of the first transfers holds them in its format: numbered from 0,
    in time order, the read length, whether a frame was sent, the reply as received (the
    mixer's, clocked from binding: zeros until a write, then the frame; its replies carry its
    inputs, which a case stands)."""
    m = ctx.m
    inputs = {"b16": 0x02, "b21": 0x07}
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer", **inputs)))
    ctx.m.passes(0.2)
    rebind(ctx, "mixer")
    ctx.m.passes(0.3)
    m.out(f"xzt link write mixer {good(ctx, 'mixer', 0x42).hex()}")
    ctx.m.passes(0.3)
    recs = first_records(ctx, "mixer")
    m.send("mixer", on_wire(ctx, "mixer", reply(ctx, "mixer")))
    rebind(ctx, "mixer")
    m.drain()
    n = facts(ctx)["mixer"]["read"]
    numbers = [x[1] for x in recs]
    times = [x[0] for x in recs]
    flags = [x[4] for x in recs]
    turned = flags.index(1) if 1 in flags else len(flags)
    # every reply after the first exchange is the mixer's, with its check and the inputs stood
    replies = len(recs) > 1 and all(stamp(x[5]) == x[5] and all(x[5][int(k[1:])] == v for k, v in inputs.items()) for x in recs[1:])
    ok = len(recs) > 50 and numbers == list(range(len(recs))) and times == sorted(times) and all(x[2] == n for x in recs) \
        and all(x[3] == 1 for x in recs) and 0 < turned < len(flags) and all(flags[turned:]) and replies
    return ok, (f"{len(recs)} records; numbered from 0 without a gap: {numbers == list(range(len(recs)))}; times in order: "
                f"{times == sorted(times)}; length {set(x[2] for x in recs)}; all went: {all(x[3] == 1 for x in recs)}; "
                f"{turned} marked as zeros sent, then {sum(flags[turned:])} of {len(flags) - turned} as a frame sent; the replies after the first "
                f"with their check and the inputs stood: {replies}")


@link_case("link.spidev")
def link_spidev(ctx):
    """Handed to spidev, whole frames cross both ways: each microcontroller accepts the frame
    sent and its reply, with its check, comes back holding what it should (the power
    controller's switch, the panel's echo, the mixer's and the jogs' inputs); the shared bus's
    chip selects keep its two devices apart. The devices are given back to mculink, one device
    event each."""
    from . import power
    m = ctx.m
    f = facts(ctx)
    devs = " ".join(f[label]["spi"] for label in MCUS)
    m.out(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind; "
          "echo spidev > /sys/bus/spi/devices/$d/driver_override; echo $d > /sys/bus/spi/drivers/spidev/bind; done")
    m.drain()
    seen = []

    def level(label):
        line = f[label]["line"]
        return (m.qmp.word(line[1] + 8) >> line[2]) & 1

    def xfer(label, mosi):
        spi = f[label]["spi"]
        out = m.out(f"xzt spi /dev/spidev{spi[3:]} {f[label]['hz']} {mosi.hex()}")
        return bytes.fromhex(out.split()[1]) if out.startswith("rx ") else b""

    def far(label):
        return m.far(label, "periods", "accepted")

    def moved(label, before):
        now = far(label)
        return now["periods"] - before["periods"], now["accepted"] - before["accepted"]
    ok = True
    # the shared bus: the power controller and the panel, each under its own chip select
    start = {label: far(label) for label in SHARED}
    lit = power.compose(power.DARK, power.DARK, 0, 1)
    rx = xfer("erp", lit)[:f["erp"]["read"]]
    got = m.recv("erp", len(lit))
    by_erp = {label: moved(label, start[label]) for label in SHARED}
    good_reply = len(rx) == f["erp"]["read"] and stamp(rx) == rx and rx[SWITCH_AT] == 1
    part = good_reply and got == lit and by_erp == {"erp": (1, 1), "panel": (0, 0)}
    seen.append(f"erp: its reply on MISO, check good and the switch on: {good_reply}; MOSI at its socket: {got == lit}; "
                f"transfers seen and accepted at the far ends {by_erp}")
    ok &= part
    start = {label: far(label) for label in SHARED}
    frame = good(ctx, "panel", 0x5a)
    xfer("panel", frame)
    rx = xfer("panel", frame)
    by_panel = {label: moved(label, start[label]) for label in SHARED}
    part = rx == panel_echo(frame) and by_panel == {"erp": (0, 0), "panel": (2, 2)}
    seen.append(f"panel: the frame's echo on MISO at the second transfer: {rx == panel_echo(frame)}; at the far ends {by_panel}")
    ok &= part
    # the gated three: nothing clocks them now; their lines are ready all the same
    for label in GATED:
        n, wire = f[label]["read"], f[label]["wire"]
        if label == "mixer":
            at = {"b16": 0x21, "b21": 0x05}
            inputs, rest = reply(ctx, label, **at), reply(ctx, label)
        else:
            at = {"b4": 1, "b9": 0x33}
            inputs, rest = jog_reply(ctx, label, **at), jog_reply(ctx, label)
        m.send(label, on_wire(ctx, label, inputs))
        ctx.m.passes(0.2)
        m.forget(label)
        before, line = far(label), level(label)
        frame = good(ctx, label, 0x31)
        # a jog's reply is two transfers behind the frame that made it
        rx = [xfer(label, frame)[:n] for _ in range(3)][-1]
        heard = m.recv(label, 3 * wire)
        went = moved(label, before)
        holds = len(rx) == n and stamp(rx) == rx and all(rx[int(k[1:])] == v for k, v in at.items())
        part = holds and heard == frame * 3 and went == (3, 3)
        seen.append(f"{label}: ready line {line} before; three transfers of {wire}: seen and accepted at the far end {went}, MOSI at its socket "
                    f"{heard == frame * 3}; the third's reply on MISO, check good and its inputs in it: {holds}")
        ok &= part
        m.send(label, on_wire(ctx, label, rest))
    out = m.out("xzt uevents 3000 mcu- > /tmp/uevents & sleep 0.5; "
                f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/spidev/unbind; "
                "echo > /sys/bus/spi/devices/$d/driver_override; echo $d > /sys/bus/spi/drivers/mculink/bind; done; wait; cat /tmp/uevents")
    events = sorted(out.splitlines()[1:])
    back_ok = events == sorted(f"add misc mcu-{NODE[label]}" for label in MCUS)
    seen.append(f"given back: {', '.join(events)}")
    m.drain()
    at_rest(ctx)
    return ok and back_ok, "; ".join(seen)
