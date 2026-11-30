# SPDX-License-Identifier: GPL-3.0-only
"""The link driver, sending: a frame written for a polled device goes out with its next
transfer and on every one after; one for a ready-gated device waits for its line, is not
answering after the ready time-out, does not hold up another device, and goes out when the
line comes, the write length clocked. While a frame waits the node is not writable and a
non-blocking write is refused, and it is writable again once the frame has gone. The same is told on the node itself: a reader that
stays open reads the device's state when it opens, "not answering" when the line has not
come, and "answering" again before the frame that follows."""
import time
from tests.e2e.emulator.lib import LABELS, WRITE_LEN, on_wire, reply

POWER, JOG = WRITE_LEN["power"], WRITE_LEN["jog-l"]
# The collector spans host socket waits and several independent SSH connections.
# Its lifetime is not the driver's ready timeout; it ends early on four records.
RECORD_TIMEOUT_MS = 12_000


def pattern(first, n):
    return bytes((first + k) & 0xff for k in range(n))


def run(m):
    with m.program_stopped():
        m.drain()
        sent = m.link_counters("power")["transfers"]
        m.ssh(f"/tmp/mcuio send power {POWER} 0x55")
        m.check("driver: a frame for power goes out with the next transfer, the write length of it",
                m.recv("power", POWER) == pattern(0x55, POWER))
        time.sleep(0.5)
        again = m.link_counters("power")["transfers"] - sent
        m.check(f"driver: and on every transfer after, with no further write ({again} transfers in half a second, fewer on a loaded host; the emulated controller hands on only a frame that differs)",
                again >= 10 and m.recv("power", 1) == b"")
        # one reader on jog-l for the whole of what follows: its records, in the order read
        m.ssh(f"/tmp/mcuio records jog-l 4 {RECORD_TIMEOUT_MS} > /tmp/jog-l.records 2>&1 < /dev/null &")
        time.sleep(0.3)
        m.ssh(f"/tmp/mcuio send jog-l {JOG} 0x66")
        m.check("driver: a frame for jog-l waits for the ready line", m.recv("jog-l", 1) == b"")
        _, full = m.ssh(f"/tmp/mcuio trysend jog-l {JOG} 0x77")
        m.check(f"driver: while it waits jog-l is not writable and a second frame is refused, not queued behind it ({full})",
                full == "Resource temporarily unavailable full")
        time.sleep(0.8)
        _, power = m.ssh("/tmp/mcuio state power")
        m.check(f"driver: meanwhile a node opened afresh on another device reads its state first: answering ({power.strip()})",
                power.split()[:3] == ["state", "0", "0"])
        m.ssh(f"/tmp/mcuio send power {POWER} 0x10")
        m.check("driver: a device waiting for its line does not hold up another",
                m.recv("power", POWER) == pattern(0x10, POWER))
        m.send("jog-l", on_wire("jog-l", reply("jog-l", b"\x07")))
        m.check("driver: the waiting frame goes out when jog-l becomes ready",
                m.recv("jog-l", JOG) == pattern(0x66, JOG))
        time.sleep(0.3)
        _, out = m.ssh("sleep 0.5; cat /tmp/jog-l.records")
        records = [l.split() for l in out.splitlines()]
        kinds = [r[:3] if r[0] == "state" else ["frame"] if r[0].isdigit() else r for r in records]
        m.check(f"driver: the reader of jog-l read, in order: answering on opening, not answering for the ready time-out, "
                f"answering again, then the frame ({' | '.join(' '.join(k) for k in kinds)})",
                kinds == [["state", "0", "0"], ["state", "1", "1"], ["state", "0", "0"], ["frame"]])
        m.check("driver: each state record carries the number of the frame that follows it, and the times do not go back",
                len(records) == 4 and records[0][3] == records[1][3] == records[2][3] == records[3][0]
                and int(records[0][4]) <= int(records[1][4]) <= int(records[2][4]))
        # after the reader has its records: the frame this leaves waiting would time out again
        _, after = m.ssh(f"/tmp/mcuio trysend jog-l {JOG} 0x77")
        m.check(f"driver: once it has gone jog-l takes the next frame at once, and is full again until that one goes ({after})",
                after == "sent full")
        m.check("driver: no transfer failed", all(m.link_counters(l)["errors"] == 0 for l in LABELS))
    # the written frames stay with the bound devices: bind afresh, so the next case starts with none
    m.check("driver: the links are bound afresh and the program has them open", m.rebind_links())
