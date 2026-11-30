# SPDX-License-Identifier: GPL-3.0-only
"""The timing thread (docs/components/deck/spec/timing.md, The thread): `deck-timing` is in
place on the display's core in its real-time class below the decks; it turns at its pace;
the global clock exists at its default tempo; each deck's stream is placed on the host
clock from the deck's own reports, the audio clock's rate found near the sound card's, and
each deck is given the clocks.

The emulator shows that the thread runs and what it publishes, not when: the rate is the
machine's sound card's through a loaded host, so it is held to a wide bound here and to a
part in a million on the unit (docs/components/bench/reference, the audio clock)."""
import time
from cases.disk import configured

CORE = "2"
PRIORITY, FIFO = "70", "1"
TURN_MS = 10
# the sound card's 44,100.4 frames a second, in thousandths, and how far the fit may lie
# from it through an emulated machine's stamps
RATE_MILLIHERTZ = 44_100_400
RATE_SLACK = 0.01
DEFAULT_TEMPO_UBPM = 120_000_000


def thread(m):
    """deck-timing's allowed cores, its real-time priority and its class, or none."""
    _, out = m.ssh('for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && '
                   'for t in $p/task/*; do [ "$(cat $t/comm)" = deck-timing ] && '
                   'echo "$(awk \'/^Cpus_allowed_list/ {print $2}\' $t/status) $(cut -d" " -f40,41 $t/stat)"; done; done')
    return out.split()


def run(m):
    placed = thread(m)
    m.check(f"deck-timing is on the display's core at FIFO {PRIORITY}, below the decks (cores, priority, class: {placed})",
            placed == [CORE, PRIORITY, FIFO])
    m.check("the program said the thread is in place", "deck: deck-timing in place" in m.console().rpartition("Booting Linux")[2])

    a = m.stats()
    time.sleep(3)
    b = m.stats()
    turns = int(b.get("timing.turns", 0)) - int(a.get("timing.turns", 0))
    seconds = float(b["uptime"]) - float(a["uptime"])
    pace = turns / seconds if seconds > 0 else 0
    # a turn every 10 ms is 100 a second; a loaded host stretches the wait, never shortens it
    m.check(f"it turns at its pace: {turns} turns in {seconds:.1f} s of the guest's time ({pace:.0f} a second, a turn every {TURN_MS} ms asked)",
            0.4 * 1000 / TURN_MS <= pace <= 1.1 * 1000 / TURN_MS)
    m.check(f"a turn's cost is counted (mean {b.get('timing.turn_us_avg')} us, worst {b.get('timing.turn_us_max')} us)",
            b.get("timing.turn_us_avg", "").isdigit() and b.get("timing.turn_us_max", "").isdigit())

    m.check(f"the global clock exists, alone, at its default tempo ({b.get('timing.clocks_count')} clocks, {b.get('timing.tempo_ubpm')} millionths of a beat a minute, master held by deck {b.get('timing.master_deck')})",
            b.get("timing.clocks_count") == "1" and b.get("timing.tempo_ubpm") == str(DEFAULT_TEMPO_UBPM) and b.get("timing.master_deck") == "0")

    # the settings in force reach the thread at the program's start: four beats a bar, and
    # the mixer following master, which is no clock's default until deck-io says so
    m.check(f"the thread was told the settings in force: {b.get('timing.quantum')} beats a bar, the mixer following clock {b.get('timing.mixer_follows')} "
            f"(2 is master), {b.get('timing.commands_dropped')} sendings refused by a full queue",
            b.get("timing.quantum") == "4" and b.get("timing.mixer_follows") == "2" and b.get("timing.commands_dropped") == "0")
    # a stream is placed 64 edges after its device was last prepared (1.5 s at the test
    # build's period), so one that was just prepared is waited for, not read once
    deadline = time.time() + 20
    while b.get("timing.clock_unlocked") != "0" and time.time() < deadline:
        time.sleep(2)
        b = m.stats()
    rate = int(b.get("timing.clock_millihertz", 0))
    m.check(f"each deck's stream is placed on the host clock ({b.get('timing.clock_unlocked')} not placed) and the audio clock's rate is the sound card's "
            f"({rate / 1000:.1f} frames a second, within {RATE_SLACK:.0%} of {RATE_MILLIHERTZ / 1000:.1f})",
            b.get("timing.clock_unlocked") == "0" and abs(rate - RATE_MILLIHERTZ) <= RATE_SLACK * RATE_MILLIHERTZ)
    # the timing lines are the text's last: a text over its cap leaves them out silently
    _, size = m.ssh("wc -c < /run/deck.stats")
    cap = configured("stats_bytes")
    m.check(f"the counters' text has room: {size.strip()} bytes of its {cap}, the last line in it",
            size.strip().isdigit() and int(size) <= 0.9 * cap and "timing.link_clock_slip_us" in b)
    given = int(b.get("timing.clocks_given", 0)) - int(a.get("timing.clocks_given", 0))
    m.check(f"each deck is given the clocks again in time ({given} times in {seconds:.1f} s; every 250 ms a deck)", given >= 2)
