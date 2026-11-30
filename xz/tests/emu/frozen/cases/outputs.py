# SPDX-License-Identifier: GPL-3.0-only
"""The analogue outputs are the program's alone (docs/components/deck/spec/runtime.md, Stop;
the mixer plan): it asks the link driver for them up once it has full control and down once at
the end of a requested stop, after every deck has ended; nothing at its start and nothing on an
abnormal end. The power model hands the test's socket each frame that differs from the one
before, so the frames read after a drain are the changes: on a requested restart the outputs
go down (the old instance's stop) and up (the new one's full control), in that order; on a
SIGKILL nothing changes, the killed instance sending nothing and the new one asking for what
is already there. The switch-off's down is power_switch's. The program writes the power
controller no frame itself (mcu.power.written stays 0): a call on the node is not a write."""
import time
from tests.e2e.emulator.lib import WRITE_LEN, power_frame

FRAME = WRITE_LEN["power"]
# a restart's stop, start and full control, with room
CHANGE_S = 15


def frames(data):
    """The whole frames in what the socket gave, in order."""
    return [data[i:i + FRAME] for i in range(0, len(data) - FRAME + 1, FRAME)]


def name(frame):
    return {power_frame("running"): "up", power_frame("wound_down"): "down"}.get(frame, "other")


def run(m):
    up, down = power_frame("running"), power_frame("wound_down")
    # a requested restart: down at the old instance's end, then up at the new one's full control
    m.drain()
    started = m._restart_program([])
    got = frames(m.recv("power", 2 * FRAME, CHANGE_S))
    m.check(f"outputs: a requested stop takes them down after the decks end, and the next start brings them up ({[name(f) for f in got]})",
            started and got == [down, up])
    stats = m.stats()
    m.check(f"outputs: the program writes the power controller no frame itself (mcu.power.written {stats.get('mcu.power.written')})",
            stats.get("mcu.power.written") == "0")
    # a SIGKILL: the killed instance sends nothing, and the next one finds them up
    m.drain()
    ready = m.console().count("deck: ready")
    m.signal_program("KILL")
    deadline = time.time() + CHANGE_S
    while time.time() < deadline and m.console().count("deck: ready") == ready:
        time.sleep(0.5)
    back = m.console().count("deck: ready") > ready and m.wait_program_links(20)
    got = frames(m.take("power", 2))
    m.check(f"outputs: a killed program takes nothing down, and the next start leaves them as they are ({[name(f) for f in got]})",
            back and got == [])
