# SPDX-License-Identifier: GPL-3.0-only
"""The watchdog gate (docs/components/supervisor/spec/README.md, Behaviour, Heartbeat). A
running program that hangs stops the supervisor's kicks, and the SoC's watchdog resets the
machine. A program that cannot run is no hang: after its fifth exit in a minute the
supervisor leaves it stopped, says so, goes on kicking, and the machine stays up to be read.
This case resets the machine twice."""
import time
from tests.e2e.emulator.lib import PROGRAM_ARGS

STALLED = "program heartbeat stalled: watchdog not kicked"
GIVEN_UP = "DIAGNOSTIC: deck failed repeatedly"
# the heartbeat's age at which the kicks stop (plan.zig, watchdog_timeout_s)
HEARTBEAT_S = 10
# When the stalled line may come, counted from the case's stop of the program. The supervisor
# says it when the heartbeat is HEARTBEAT_S old at one of its checks, which come at least every
# KICK_PERIOD_S (plan.zig, kick_period_ms): so between HEARTBEAT_S and HEARTBEAT_S + KICK_PERIOD_S
# after the last beat. The last beat is up to one beat interval before the stop (the program
# beats every 60 frames, about a second), and the stop is up to an SSH command's latency before
# the case's clock reads it; BEAT_AND_STOP_S covers both.
KICK_PERIOD_S = 2
BEAT_AND_STOP_S = 2
STALLED_EARLIEST_S = HEARTBEAT_S - BEAT_AND_STOP_S
STALLED_LATEST_S = HEARTBEAT_S + KICK_PERIOD_S + BEAT_AND_STOP_S
# the watchdog's own period, from its last kick to the reset: the kernel driver's default
# (IMX2_WDT_DEFAULT_TIME), which the supervisor does not change. The kernel is built without
# the watchdog's sysfs attributes, so the period is held to by the reset's own time
PERIOD_S = 60
MARGIN_S = 10
# the hang to the next start being ready: the heartbeat's limit, the period, a start
READY_TIMEOUT_S = HEARTBEAT_S + PERIOD_S + 80
# four restarts with their delays (0.5, 1, 2 and 4 s) and the fifth exit
GIVE_UP_TIMEOUT_S = 40
BOOT_TIMEOUT_S = 240


def machine_resets(m):
    """How many times the machine has been reset, counted by the machine itself as the reset
    happens: the host's clock reads it when it moves, before the machine's restart and the
    kernel's unpacking, which take longer on a loaded host and are not the watchdog's period."""
    return m.qmp.cmd("qom-get", path="/machine", property="resets")


def run(m):
    # a running program that hangs: the kicks stop and the watchdog resets the machine
    boots = m.boots()
    stalled = m.console().count(STALLED)
    m.signal_program("STOP")
    hung = time.time()
    deadline = hung + READY_TIMEOUT_S
    said = reset = None
    resets = machine_resets(m)
    while time.time() < deadline and reset is None:
        if said is None and m.console().count(STALLED) > stalled:
            said = time.time() - hung
        if machine_resets(m) > resets:
            reset = time.time() - hung
        time.sleep(0.25)
    up = m.wait_boot(boots, time.time() + BOOT_TIMEOUT_S)
    ready = time.time() - hung
    if up:
        m.install_tools()
    m.rest()
    m.check(f"watchdog: a hung program's heartbeat is called stalled once it is {HEARTBEAT_S} s old, at one of the "
            f"supervisor's checks ({STALLED_EARLIEST_S} to {STALLED_LATEST_S} s after the stop; said after "
            f"{said if said is None else round(said, 1)} s)", said is not None and STALLED_EARLIEST_S <= said <= STALLED_LATEST_S)
    m.check(f"watchdog: the kicks stop and the watchdog resets the machine "
            f"({'not seen' if reset is None or said is None else f'{reset - said:.0f} s after the stalled line'}), "
            f"which comes up again (ready {ready:.0f} s after the hang)", reset is not None and up and m.boots() == boots + 1)
    m.check(f"watchdog: the reset comes one period of the watchdog after its last kick, the kernel driver's {PERIOD_S} s",
            reset is not None and said is not None and PERIOD_S - MARGIN_S <= reset - said <= PERIOD_S + MARGIN_S)
    if not up:
        return
    # a program that cannot run: an argument it refuses, so every start is an exit
    boots = m.boots()
    before = len(m.console())
    m.ssh(f"echo --no-such-argument > {PROGRAM_ARGS}.new && mv {PROGRAM_ARGS}.new {PROGRAM_ARGS}")
    m.signal_program("TERM")
    deadline = time.time() + GIVE_UP_TIMEOUT_S
    while time.time() < deadline and GIVEN_UP not in m.console()[before:]:
        time.sleep(0.5)
    text = m.console()[before:]
    m.check(f"watchdog: a program that exits at every start is given up after its fifth failure and the diagnostic is said "
            f"({text.count('failed; restart in')} restarts after a failure)", GIVEN_UP in text and text.count("failed; restart in") == 4)
    # past the heartbeat's limit and the watchdog's own period
    time.sleep(HEARTBEAT_S + PERIOD_S + MARGIN_S)
    text = m.console()[before:]
    rc, _ = m.ssh("true")
    m.check("watchdog: with the program given up the kicks go on: no stalled heartbeat is said, the machine is not reset "
            "and it still answers", STALLED not in text and m.boots() == boots and rc == 0 and "deck: ready" not in text)
    # the program stays given up until the machine starts again: start it again, as found
    m.qmp.cmd("system_reset")
    up = m.wait_boot(boots, time.time() + BOOT_TIMEOUT_S)
    if up:
        m.install_tools()
    m.rest()
    _, left = m.ssh(f"ls {PROGRAM_ARGS} 2>&1; true")
    m.check("watchdog: started again the program runs on the plan's arguments", up and "No such file" in left)
