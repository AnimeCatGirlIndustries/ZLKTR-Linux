# SPDX-License-Identifier: GPL-3.0-only
"""A stop asked for during the program's start is taken there (docs/components/deck/spec/
runtime.md, Start): SIGTERM sent while a new instance locks its memory, the longest step of
its start, ends it within a second, with status 0, saying so and never ready; nothing of a
whole start and then a stop is waited for. The supervisor, seeing a clean exit, starts it
again, and that instance comes up as found."""
import re
import time

# the arena's lock takes seconds on the emulator (deck: arena: <n> MiB locked in <ms> ms);
# the signal goes within its first second
PIDS = 'for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && echo ${p#/proc/}; done'
# a stop during the start ends at the next check: after the display, after the audio card,
# or within one piece of the arena's lock. A whole start (the lock is 3 to 4 s on the
# emulator) and then a stop is what it replaces, so it ends well inside that
ENDED_S = 3
UP_S = 40


def run(m):
    before = len(m.console())
    ready = m.console().count("deck: ready")
    # all of it inside the guest, in one command, by the guest's clock: the running instance
    # told to stop, the next one waited for by its new pid, told to stop at once, and timed
    # until it is gone. No SSH round trip lies between the steps or in the number: on a
    # loaded host one takes seconds, longer than the start's window
    _, out = m.ssh(f"old=$({PIDS}); kill -TERM $old; i=0; new=; "
                   f"while [ $i -lt 200 ]; do new=$({PIDS}); [ -n \"$new\" ] && [ \"$new\" != \"$old\" ] && break; "
                   "sleep 0.05; i=$((i + 1)); done; "
                   "read a b < /proc/uptime; kill -TERM $new; "
                   "while [ -d /proc/$new ]; do sleep 0.05; done; read c d < /proc/uptime; echo $old $new $a $c")
    words = out.split()
    caught = len(words) == 4 and words[0] != words[1]
    took = float(words[3]) - float(words[2]) if caught else 99.0
    text = m.console()[before:]
    stopped_at = text.find("deck: stopping during the start")
    m.check(f"start stop: SIGTERM during a start ends it there, in {took:.1f} s, saying so, never ready and before the arena is locked",
            caught and took < ENDED_S and stopped_at >= 0 and m.console().count("deck: ready") == ready
            and "MiB locked in" not in text[text.rfind("supervisor: deck exited", 0, stopped_at) if stopped_at > 0 else 0:stopped_at])
    _, ended = m.ssh("cat /run/deck.exit")
    m.check(f"start stop: it exits with the stop's status ({ended.strip()})", re.match(r"exited with status 0 ", ended.strip()) is not None)
    # the supervisor starts it again, as after any stop asked for
    deadline = time.time() + UP_S
    while time.time() < deadline and m.console().count("deck: ready") == ready:
        time.sleep(0.5)
    m.check("start stop: the supervisor starts it again and it comes up, with its links",
            m.console().count("deck: ready") > ready and m.wait_program_links(20))
