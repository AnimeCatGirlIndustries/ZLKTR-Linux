# SPDX-License-Identifier: GPL-3.0-only
"""Panel probe: the deck's probe for finding a control's place in a frame
(docs/components/deck/spec/input.md, The panel probe) reads the links through the program's
own code: with the program stopped, two jog frames sent through the driver come back as the
link's first frame and then as the bytes that changed between them, and the control map's
reading of the jog counter."""
import time
from tests.e2e.emulator.lib import on_wire, reply


def jog(period):
    return on_wire("jog-l", reply("jog-l", bytes(10) + period.to_bytes(2, "big")))


def run(m):
    with m.program_stopped():
        m.drain()
        m.ssh("panel-probe --seconds=4 --links=jog-l > /tmp/panel-probe.out 2>&1 & echo $! > /tmp/panel-probe.pid")
        time.sleep(1.0)
        m.send("jog-l", jog(300)); time.sleep(0.5)
        m.send("jog-l", jog(301)); time.sleep(0.5)
        status, _ = m.ssh("wait $(cat /tmp/panel-probe.pid) 2>/dev/null; while kill -0 $(cat /tmp/panel-probe.pid) 2>/dev/null; do sleep 0.2; done")
        _, out = m.ssh("cat /tmp/panel-probe.out; rm -f /tmp/panel-probe.out /tmp/panel-probe.pid")
    lines = out.splitlines()
    first = [l for l in lines if l.startswith("first ") and " jog-l " in l]
    changed = [l.split() for l in lines if l.startswith("byte ") and " jog-l " in l]
    controls = [l.split() for l in lines if l.startswith("control ")]
    m.check(f"panel probe: it ran its time and gave its totals ({lines[-1] if lines else 'no output'})",
            any(l.startswith("end jog-l ") for l in lines))
    m.check(f"panel probe: the link's first frame is reported whole ({len(first)} first lines)",
            len(first) == 1 and first[0].split()[3][20:24] == "012c")
    m.check(f"panel probe: the second frame is the one byte that changed, at offset 11, 2c to 2d ({changed})",
            [c[3:6] for c in changed] == [["11", "2c", "2d"]])
    m.check(f"panel probe: the control map reads the jog counter from it ({controls})",
            [c[2:] for c in controls] == [["jog_period_1", "300"], ["jog_period_1", "301"]])
