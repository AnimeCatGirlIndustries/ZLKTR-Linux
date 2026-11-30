# SPDX-License-Identifier: GPL-3.0-only
"""The program's test arguments: the supervisor's development image starts the program with
the arguments a case leaves for it, and with the plan's own again when they are gone; and from
another binary a case names in /run/deck.path, which is how a development host runs a new
build on a unit (docs/components/supervisor/spec/README.md#test-arguments-for-the-program);
and held while /run/deck.hold exists, which is how a probe has the program's devices."""
import re
import time

# The plan's argument on the emulator, given twice: the program runs as it does on the
# plan's, and its command line shows where the arguments came from.
LEFT = ["--tone", "--tone"]
HOLD = "/run/deck.hold"
# held past the supervisor's 10 s heartbeat limit, so a stall would be called within it
HELD_S = 14
# how many processes are called deck
DECK_PIDS = 'n=0; for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && n=$((n + 1)); done; echo $n'


def arguments(m):
    """The running program's arguments, as the kernel holds them."""
    _, out = m.ssh('for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; '
                   '[ "$c" = deck ] && tr "\\0" "\\n" < $p/cmdline; done')
    return out.split("\n")[1:]


def run(m):
    own = arguments(m)
    with m.program_with(LEFT):
        got = arguments(m)
        m.check(f"program_args: the program runs with the arguments left for it ({' '.join(got)})", got == LEFT)
    back = arguments(m)
    m.check(f"program_args: with none left it runs with the plan's again ({' '.join(back)})", back == own and own != LEFT)
    _, text = m.ssh("ls /run/deck.args 2>&1; true")
    m.check("program_args: no arguments file is left behind", "No such file" in text)

    # another binary, named in /run/deck.path: a copy of the program in /tmp
    m.ssh("mkdir -p /tmp/dev && cp /usr/bin/deck /tmp/dev/deck && chmod +x /tmp/dev/deck && printf '/tmp/dev/deck\\n' > /run/deck.path")
    before = len(m.console())
    started = m._restart_program([])
    _, exe = m.ssh('for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && readlink $p/exe; done')
    m.check(f"program_args: the program runs from the binary named in /run/deck.path ({exe.strip()}), and the console says so",
            started and exe.strip() == "/tmp/dev/deck" and "deck: running /tmp/dev/deck, named in /run/deck.path" in m.console()[before:])
    m.ssh("rm -rf /run/deck.path /tmp/dev")
    started = m._restart_program([])
    _, exe = m.ssh('for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && readlink $p/exe; done')
    m.check(f"program_args: with the file gone it runs from /usr/bin/deck again ({exe.strip()})", started and exe.strip() == "/usr/bin/deck")

    # held: with the hold file the program stops and is not started again, the watchdog is
    # kicked past the heartbeat's limit, and the decks' devices are free; without it the
    # program starts again within the kick period
    before, boots = len(m.console()), m.boots()
    m.ssh("touch " + HOLD + "; " + m._signal % "TERM")
    deadline = time.time() + 15
    while time.time() < deadline and "deck: held while " + HOLD + " exists" not in m.console()[before:]:
        time.sleep(0.5)
    m.check("program_args: with " + HOLD + " the program, ended, is held and the console says so",
            "deck: held while " + HOLD + " exists" in m.console()[before:])
    time.sleep(HELD_S)
    _, still = m.ssh(f"{DECK_PIDS}; cat /proc/asound/card*/pcm[01]p/sub0/status | grep -vxc closed; true")
    text = m.console()[before:]
    m.check(f"program_args: held for {HELD_S} s, past the heartbeat's limit, no program runs, no stall is said, the "
            f"machine is not reset and the decks' devices are closed ({still.split()})",
            still.split() == ["0", "0"] and "heartbeat stalled" not in text and m.boots() == boots and "deck: ready" not in text)
    ready = m.console().count("deck: ready")
    m.ssh("rm -f " + HOLD)
    deadline = time.time() + 15
    while time.time() < deadline and m.console().count("deck: ready") == ready:
        time.sleep(0.5)
    m.check("program_args: with the hold file gone the program starts again and is ready",
            "deck: " + HOLD + " is gone; starting" in m.console()[before:] and m.console().count("deck: ready") > ready)
    m.check("program_args: and has its five links open", m.wait_program_links(20))
    # how that stop ended is in /run/deck.exit, and the program's and the supervisor's lines
    # are in the kernel's log, read over SSH as a session on a unit reads them
    _, ended = m.ssh("cat /run/deck.exit")
    m.check(f"program_args: /run/deck.exit says how the program's last run ended ({ended.strip()})",
            re.fullmatch(r"exited with status 0 at \d+\.\d{3} s", ended.strip()) is not None)
    # the copies are at the kernel's debug level (7) as user lines (facility 1): dmesg -r
    # prints the two together, <15>, and the console does not print them a second time
    _, logged = m.ssh("dmesg -r | grep -c -E -e '^<15>(\\[[^]]*\\] ?)?info: deck: ready' -e '^<15>(\\[[^]]*\\] ?)?supervisor: deck exited with status 0'")
    m.check("program_args: the console has each line once", m.console()[before:].count("supervisor: deck: /run/deck.hold is gone; starting") == 1)
    m.check(f"program_args: the program's and the supervisor's lines are in the kernel's log ({logged.strip()} found)",
            logged.strip().isdigit() and int(logged.strip()) >= 2)
    m.check("program_args: the kernel took the supervisor's setting: no user line was dropped",
            "write /proc/sys/kernel/printk_devkmsg" not in m.console() and "output lines suppressed due to ratelimiting" not in m.console())

    # after these restarts (each an early wake of the supervisor's loop) PID 1 still sleeps
    # between its turns: over 5 s a few ticks of CPU, not a core
    _, ticks = m.ssh("a=$(cut -d' ' -f14,15 /proc/1/stat); sleep 5; b=$(cut -d' ' -f14,15 /proc/1/stat); "
                     "echo $a $b | awk '{print ($3 + $4) - ($1 + $2)}'")
    used = int(ticks) if ticks.strip().isdigit() else -1
    m.check(f"program_args: after the restarts the supervisor still sleeps between turns ({used} ticks of CPU in 5 s)", 0 <= used <= 25)

