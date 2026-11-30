# SPDX-License-Identifier: GPL-3.0-only
"""The link driver, receiving: the polled microcontrollers are asked every 2 ms and the gated
ones not at all while idle; a reply that does not change is delivered once, a polled
device's and a gated one's; poll, a
short buffer and a wrong-length write behave as specified; a frame from each microcontroller
arrives whole at its own node, exactly its read length, next in sequence, stamped with a time;
before anything is written to a gated device, its whole frame is clocked each transfer, so its
replies stay whole; a reply whose check fails is counted and not delivered."""
import time
from tests.e2e.emulator.lib import MCUS, LABELS, POLLED, READ_LEN, WRITE_LEN, WIRE_LEN, on_wire, reply

GATED = [l for l in LABELS if l not in POLLED]
# The fewest transfers in the two idle seconds that still mean a polled device was asked
# throughout: a loaded host has been seen to serve about 150 (2026-11-17, load 3).
POLLED_LEAST = 40
# The polled devices' period, and how far over one transfer a period a count may read: the
# machine's uptime has 10 ms steps and the counts are read a moment after it.
POLL_PERIOD_S = 0.002
POLLED_OVER = 1.02
DRAIN = "for l in %s; do /tmp/mcuio dump $l 70 200 > /dev/null; done" % " ".join(LABELS)


def frames(out):
    """mcuio dump's frame lines, each split: sequence number, length, time, bytes."""
    return [f for f in (x.split() for x in out.splitlines()) if len(f) == 13]


def polled_counts(m):
    """The machine's uptime and each polled device's transfer count, read by one command: the
    time between two such reads is the machine's own, whatever the host made of the wait."""
    _, out = m.ssh("cat /proc/uptime; " + "; ".join(f"echo {l}; cat /sys/kernel/debug/mculink/{l}" for l in POLLED))
    lines = out.split("\n")
    counts, label = {}, None
    for line in lines[1:]:
        w = line.split()
        if len(w) == 1 and w[0] in POLLED:
            label = w[0]
        elif label and "transfers" in w:
            counts[label] = int(w[w.index("transfers") + 1])
    return float(lines[0].split()[0]), counts


def run(m):
    m.check("driver: the links are bound afresh and the program has them open", m.rebind_links())
    m.drain()
    with m.program_stopped():
        m.ssh(DRAIN)
        before = {l: m.link_counters(l) for l in GATED}
        t0, polled0 = polled_counts(m)
        time.sleep(2)
        t1, polled1 = polled_counts(m)
        after = {l: m.link_counters(l) for l in GATED}
        m.check("driver: no transfer on a ready-gated device in two idle seconds",
                all(after[l]["transfers"] == before[l]["transfers"] for l in GATED))
        asked = {l: polled1[l] - polled0[l] for l in POLLED}
        # the period is the guest's timer, which a loaded host serves late, and the host's two
        # seconds are not the machine's: the count is held to the machine's own time between
        # the two reads. It says the devices were asked throughout and never faster than the
        # period, not how punctually
        most = (t1 - t0) / POLL_PERIOD_S * POLLED_OVER
        m.check(f"driver: the polled devices were asked all the while, and no faster than every 2 ms "
                f"({asked} transfers in {t1 - t0:.2f} s of the machine's time; {(t1 - t0) / POLL_PERIOD_S:.0f} at one a period)",
                all(POLLED_LEAST <= n <= most for n in asked.values()))
        # one reader a device, open for 400 ms and so for about 200 transfers: the reply once, at the open
        got = {l: frames(m.ssh(f"/tmp/mcuio dump {l} 5 400")[1]) for l in POLLED}
        m.check(f"driver: a polled reply that does not change is delivered once to a reader, when it opens ({ {l: len(g) for l, g in got.items()} } records)",
                all(len(g) == 1 for g in got.values()))
        _, out = m.ssh("/tmp/mcuio wait jog-r 300")
        m.check("driver: poll times out while no frame waits", out == "timeout")
        _, out = m.ssh("/tmp/mcuio short jog-r")
        m.check("driver: a read with a buffer too small for a frame is refused, not truncated", out == "Invalid argument")
        _, out = m.ssh(f"/tmp/mcuio send power {WRITE_LEN['power'] - 1} 0x01; /tmp/mcuio send power {READ_LEN['power']} 0x01")
        m.check("driver: a write that is not exactly the write length is refused", out.split("\n") == ["Invalid argument"] * 2)
        # a microcontroller speaks: the driver transfers, the frame is at its node
        t_last = 0
        for i, (l, _, n, _, _, _) in enumerate(MCUS):
            rc, out = m.ssh(f"/tmp/mcuio dump {l} 5 300")
            m.check(f"driver: {l}: its node is read before the frame is sent", rc == 0)
            was = frames(out)
            frame = reply(l, bytes((0x30 + 0x10 * i + k) & 0xff for k in range(n)))
            bad = m.link_counters(l)["bad-check"]
            m.send(l, frame if l in POLLED else on_wire(l, frame))
            if l in GATED:
                _, out = m.ssh(f"/tmp/mcuio wait {l} 1500")
                m.check(f"driver: {l}: poll wakes when its frame arrives", out == "readable")
            else:
                time.sleep(0.2)
            # a polled device: the new reply when it changed, and once more to the reader that opens here
            got = frames(m.ssh(f"/tmp/mcuio dump {l} 5 400")[1])
            f = got[-1] if got else []
            first = int(was[-1][0]) + 1 if was else 0
            want = [f"{x:02x}" for x in frame[:8]] + ["..", f"{frame[-1]:02x}"]
            m.check(f"driver: {l}: the frame is read whole, {n} bytes, next in sequence on its device "
                    f"({len(got)} records from {' '.join(f[:1])}; {first} expected)",
                    len(got) == (2 if l in POLLED else 1) and all(g[1] == str(n) and g[3:] == want for g in got)
                    and [int(g[0]) for g in got] == list(range(first, first + len(got))))
            t = int(f[2]) if len(f) > 2 and f[2].isdigit() else 0
            m.check(f"driver: {l}: stamped with a monotonic time later than the frame before", t > t_last)
            t_last = t
            if l in GATED:
                w = WIRE_LEN[l]
                m.check(f"driver: {l}: with nothing written, zeros of its whole frame went out on MOSI, {w} of them, in one transfer",
                        m.recv(l, w) == bytes(w) and m.recv(l, 1) == b"")
                m.check(f"driver: {l}: no reply failed its check ({m.link_counters(l)['bad-check'] - bad} did)",
                        m.link_counters(l)["bad-check"] == bad)
        _, others = m.ssh("for l in %s; do /tmp/mcuio wait $l 50; done" % " ".join(GATED))
        m.check("driver: a frame arrives only at its own device", others.split() == ["timeout"] * len(GATED))
        # sequence numbers count per device, and a second frame is the next one
        m.send("mixer", on_wire("mixer", reply("mixer", b"\x01"))); time.sleep(0.3)
        _, out = m.ssh("/tmp/mcuio dump mixer 1 1500")
        m.check("driver: the next frame on a device has the next sequence number", out.split()[:2] == ["1", str(READ_LEN["mixer"])])
        # the same reply three times more: the bus transfers each, and at most the one a new
        # open is owed reaches a reader
        before = m.link_counters("mixer")["transfers"]
        for _ in range(3):
            m.send("mixer", on_wire("mixer", reply("mixer", b"\x01"))); time.sleep(0.3)
        again = m.link_counters("mixer")["transfers"] - before
        got = frames(m.ssh("/tmp/mcuio dump mixer 5 300")[1])
        m.check(f"driver: a gated reply that does not change is not delivered again "
                f"({len(got)} records after {again} more transfers of the same reply)",
                again == 3 and len(got) <= 1)
        # a reply whose check fails: counted, not delivered
        bad = bytearray(reply("mixer", b"\x02")); bad[-3] ^= 0xff
        counted = m.link_counters("mixer")["bad-check"]
        m.send("mixer", on_wire("mixer", bytes(bad))); time.sleep(0.3)
        _, out = m.ssh("/tmp/mcuio wait mixer 100")
        m.check("driver: a reply whose check fails is counted and not delivered",
                out == "timeout" and m.link_counters("mixer")["bad-check"] == counted + 1)
        m.check("driver: no transfer failed", all(m.link_counters(l)["errors"] == 0 for l in LABELS))
        # last: it leaves a written frame on jog-r
        _, out = m.ssh("/tmp/mcuio records jog-r 5 1500 > /dev/null 2>&1 & sleep 0.3; /tmp/mcuio state jog-r 2>&1; "
                       "/tmp/mcuio send jog-r 148 0 2>&1; wait")
        m.check(f"driver: a node has one reader: a second open for reading is refused, a writer is not ({out.splitlines()})",
                out.splitlines()[:1] == ["/dev/mcu-jog-r: Resource busy"] and out.splitlines()[1:2] == ["sent"])
    m.rest()
