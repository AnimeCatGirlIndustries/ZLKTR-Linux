# SPDX-License-Identifier: GPL-3.0-only
"""The link driver, a long sequence: 310 distinct frames (as many as an artwork send) written to
a jog link without blocking, each when the node says it is writable, reach the jog display's
end of the bus each exactly once and in the order written, with the last frame resent only
while nothing new is written; and the same with another thread reading the node all the
while."""
import time
from tests.e2e.emulator.lib import WRITE_LEN, on_wire, reply

LINK = "jog-l"
FRAMES = 310
LEN = WRITE_LEN[LINK]
# replies waiting on the bus at once: the model's queue holds 4096 bytes, a transfer takes LEN
QUEUED = 4096 // LEN - 1
TIMEOUT_S = 45


def run_one(m, reader):
    m.drain()
    m.ssh(f"/tmp/mcuio sequence {LINK} {LEN} {FRAMES} {reader} > /tmp/sequence.out 2>&1 < /dev/null &")
    time.sleep(0.5)  # the first frame is taken at once; nothing goes out until the line comes
    answer = on_wire(LINK, reply(LINK))
    seen, data = [], b""
    started = time.time()
    deadline = time.time() + TIMEOUT_S
    unsent = b""
    while time.time() < deadline and len(seen) < FRAMES:
        # replies for the next transfers, as many as the model takes now; what it does not
        # take yet is sent first next turn, so the replies stay whole
        if not unsent:
            unsent = answer * QUEUED
        unsent = unsent[m.offer(LINK, unsent):]
        data += m.take(LINK, 0.2)
        whole = len(data) // LEN * LEN
        for k in range(0, whole, LEN):
            n = data[k] << 8 | data[k + 1]
            if not seen or seen[-1] != n:
                seen.append(n)
        data = data[whole:]
    took = time.time() - started
    time.sleep(0.5)
    _, out = m.ssh("cat /tmp/sequence.out")
    return seen, out.split(), took


def run(m):
    # one stop of the program for each run: a program stopped for longer than its heartbeat's
    # limit and the watchdog's period together (about 70 s) has the machine reset
    for reader in (0, 1):
        with m.program_stopped():
            seen, out, took = run_one(m, reader)
            what = "with a reader on another thread" if reader else "alone"
            m.check(f"sequence {what}: the writer wrote all {FRAMES} frames without blocking, refused only while one waited ({' '.join(out)})",
                    out[:2] == ["written", str(FRAMES)])
            missing = sorted(set(range(FRAMES)) - set(seen))[:5]
            m.check(f"sequence {what}: the jog received each frame exactly once and in order ({len(seen)} distinct, first {seen[:3]}, last {seen[-3:]}, missing {missing}; "
                    f"{took:.1f} s, {len(seen) / took if took else 0:.0f} frames a second of host time)",
                    seen == list(range(FRAMES)))
            if reader:
                m.check(f"sequence {what}: the reader read the jog's replies all the while ({out[-1] if out else ''} frames)",
                        len(out) == 6 and out[-1].isdigit() and int(out[-1]) > 0)
