# SPDX-License-Identifier: GPL-3.0-only
"""The machine's per-core timers on the deck threads' core: a thread at the deck threads'
priority, alone on that core, sleeps one test-build period at a time and wakes when asked.

Each sleep arms the core's own timer from idle, as the sound card's period timer and a deck
thread's time-out do. The emulator's timers once counted five times slow: a 23 ms sleep came
back 92 ms late, two wakes in five were over 10 ms late, and both decks lost their devices
together. The bound is the emulator position's, measured on the corrected machine with the
host at a load of ten: 4 wakes in a hundred over 10 ms late there, 39 with the fault. The
worst wake is not bounded: on a busy host it is the host's.
docs/components/deck/spec/runtime.md, The ring probe."""
import re

GROUP = "/sys/fs/cgroup/rt"
CORE = 3
SLEEPS = 300
MS = 23
# Of the wakes, how many may be over 10 ms late, and the median lateness allowed.
LATE_SHARE = 0.2
MEDIAN_US = 10_000


def run(m):
    with m.program_held("timers"):
        # from the program's own group, which alone may use that core; the shell leaves with
        # the command, so the group is empty again before the program is started
        status, out = m.ssh(f"sh -c 'echo $$ > {GROUP}/cgroup.procs && exec timeout 60 ring-probe --sleep={CORE},{SLEEPS},{MS}'")
        line = next((l for l in out.splitlines() if l.startswith("sleep, cpu")), "")
        got = re.search(r"pinned (\d) fifo (\d): (\d+) sleeps .* late: median (\d+) us, worst (\d+) us .*; over 10 ms (\d+),", line)
        ok = False
        if got:
            pinned, fifo, count, median, _, over = (int(x) for x in got.groups())
            ok = pinned == 1 and fifo == 1 and count == SLEEPS and median < MEDIAN_US and over < LATE_SHARE * SLEEPS
        m.check(f"timers: alone on core {CORE} at the deck threads' priority, {SLEEPS} sleeps of {MS} ms wake when asked: "
                f"a median under {MEDIAN_US // 1000} ms late and fewer than one in five over 10 ms "
                f"(exit status {status}; {line or 'no line'})", status == 0 and ok)
