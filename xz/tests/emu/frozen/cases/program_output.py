# SPDX-License-Identifier: GPL-3.0-only
"""The program's output frames: when it opens the links (here when they come back while it runs) it
writes stock's idle frame to the panel, the mixer and both jogs, its counter moved on by one for
every frame the link was written before and its check stamped; the driver puts that frame on the
wire on the next transfer, and on every one after it. The power controller is written no frame by
the program; the deck being in full control, it asks the link driver for the analogue outputs up
again at once, since a node bound afresh is sent zeros until it is asked, and the driver puts the
stock software's running frame on the wire (docs/components/deck/spec/input.md)."""
import time
from tests.e2e.emulator.lib import LABELS, POLLED, WRITE_LEN, WRITTEN, idle_frame, on_wire, power_frame, reply


def count(s, l, name):
    return int(s.get(f"mcu.{l}.{name}", -1))


def run(m):
    before = m.stats()
    # bound afresh with the program stopped: zeros go out until it reopens its nodes and writes
    with m.program_stopped():
        m.drain()
    s = m.stats()
    wrote = {l: count(s, l, "written") - count(before, l, "written") for l in LABELS}
    m.check(f"program: one idle frame written to each of {', '.join(WRITTEN)} when it opened them again, none refused ({wrote})",
            all(wrote[l] == 1 and count(s, l, "refused") == count(before, l, "refused") for l in WRITTEN))
    m.check(f"program: no frame is written to the power controller ({wrote['power']} written)", wrote["power"] == 0)
    # the model hands on each frame that differs from the one before: the zeros of a link
    # bound afresh, then the frame the driver sends once the program has asked for the
    # outputs up, which it does at once when the node comes back
    n = WRITE_LEN["power"]
    got = m.recv("power", 8 * n)
    periods = [got[i:i + n] for i in range(0, len(got), n)]
    m.check(f"wire: power: the outputs are asked up again when the node comes back: the running frame is on MOSI, "
            f"stock's own byte for byte, and stays ({len(periods)} changes handed on)",
            periods[-1:] == [power_frame("running")])
    for l in WRITTEN:
        # the counter carries on across a reopen: one more for each frame written before it
        want = idle_frame(l, count(before, l, "written") % (1 << 16))
        if l in POLLED:
            # asked every 2 ms; the model hands on a period's bytes only when they changed, so
            # the zeros before the program's write may come first
            n = WRITE_LEN[l]
            got = m.recv(l, 4 * n)
            periods = [got[i:i + n] for i in range(0, len(got), n)]
            m.check(f"wire: {l}: the program's idle frame is on MOSI, its check passing, and stays ({len(periods)} changes handed on)",
                    periods[-1:] == [want])
            continue
        for k in range(2):
            m.send(l, on_wire(l, reply(l)))
            got = m.recv(l, WRITE_LEN[l])
            m.check(f"wire: {l}: the program's idle frame goes out on {'the next transfer' if k == 0 else 'the one after it too'} "
                    f"({len(got)} bytes, {'stock' if got == want else 'other'})", got == want)
            m.recv(l, 1 << 12)
    time.sleep(0.2)
    m.check("driver: no reply failed its check while the frames went out",
            all(m.link_counters(l)["bad-check"] == 0 for l in LABELS))
