# SPDX-License-Identifier: GPL-3.0-only
"""One deck that cannot play is a deck the instrument runs without
(docs/components/deck/spec/faults.md; runtime.md, Start): with every playback substream of
deck 2's device held by another process, the program started anew leaves deck 2 out, says
why, and plays deck 1; the heartbeat goes on without deck 2, nothing calls a stall, and the
program does not exit. The holders are let go and the program is started again as found.

A deck whose link's clock stops while it plays takes the same path from the moment its
thread ends; that start is not made here."""
import time
from tests.e2e.emulator.cases.audio import capture, FULL_SCALE_S24

# holders keep their device open by sleeping this long; the command is unique, so they can
# be ended without touching anything else
HOLD = "sleep 6001"
# the holders' retry loops end when this exists
STOP = "/tmp/deck_down.stop"
# longer than the supervisor's 10 s heartbeat limit, so a stall would be called within it
WATCH_S = 14
# the card's number, by its id as the program finds it
CARD = "$(awk '/ALPHATHETAD810/ {print $1; exit}' /proc/asound/cards)"
SUBSTREAMS = "/proc/asound/card$c/pcm1p/sub*/status"

# Shell that holds every playback substream of deck 2's device (pcm device 1) open: one
# retrying holder a substream, so the one the running program frees on its stop is taken
# before the supervisor starts it again (its restart waits 500 ms). A loop ends on STOP.
HOLDERS = (
    "rm -f " + STOP + "; c=" + CARD + "; "
    "n=$(awk '/subdevices_count/ {print $2}' /proc/asound/card$c/pcm1p/info); "
    "i=0; while [ $i -lt $n ]; do "
    "( while [ ! -e " + STOP + " ]; do "
    "sh -c \"exec 3>/dev/snd/pcmC${c}D1p && exec " + HOLD + "\" 2>/dev/null; sleep 0.05; done ) "
    "</dev/null >/dev/null 2>&1 & i=$((i + 1)); done; "
)

# Let go of the device: the loops end on STOP, the holders are ended by their exact command
# (BusyBox's pkill never matches itself), and it waits, up to 5 s, until every substream of
# the device reads closed (a status file's first line); it prints how many are still open.
# STOP is left in place (the next holding removes it): a loop looks for it 50 ms after its
# holder ends, and with the card's one substream the wait here is over sooner than that, so
# a STOP removed here let the loop take the device again.
RELEASE = (
    "touch " + STOP + "; pkill -f '^" + HOLD + "$'; c=" + CARD + "; "
    "i=0; while [ $i -lt 50 ] && for f in " + SUBSTREAMS + "; do head -n 1 $f; done | grep -qvx closed; do sleep 0.1; i=$((i + 1)); done; "
    "for f in " + SUBSTREAMS + "; do head -n 1 $f; done | grep -cvx closed"
)


def stats(m):
    return {k: int(v) for k, v in m.stats().items() if v.isdigit()}


def run(m):
    before = len(m.console())
    started = m._restart_program([], before=HOLDERS)
    text = m.console()[before:]
    m.check("deck down: the program, started anew with deck 2's device held, comes up", started)
    said = "audio: deck-2: its device did not open; it does not play" in text
    m.check(f"deck down: deck 2 is said to be out, the program going on with deck 1 ({'logged' if said else 'not logged'})",
            said and "deck-1 in place" in text)
    first = stats(m)
    beats = len(m.console())
    time.sleep(WATCH_S)
    second = stats(m)
    after = m.console()[beats:]
    m.check(f"deck down: deck 2's snapshot says its device (deck.2.stopped {second.get('deck.2.stopped')}, 3 is the device)",
            second.get("deck.2.stopped") == 3 and second.get("deck.2.blocks") == 0)
    moved = second.get("deck.1.blocks", 0) - first.get("deck.1.blocks", 0)
    m.check(f"deck down: deck 1 plays on ({moved} blocks in {WATCH_S} s, deck.1.stopped {second.get('deck.1.stopped')})",
            moved > 0 and second.get("deck.1.stopped") == 0)
    deck1, n = capture(m, 1)
    peak = max(abs(v) for v in deck1[0]) if n else 0
    m.check(f"deck down: deck 1's link carries the tone ({peak / FULL_SCALE_S24:.3f} of full scale)", 0.45 * FULL_SCALE_S24 <= peak)
    m.check("deck down: over the heartbeat's limit and more, no stall is called and the program does not exit",
            "heartbeat stalled" not in after and "deck exited" not in after and "deck: ready" not in after)
    # let go of the device (the program holds none of it, deck 2 being out) and start the
    # program as found
    _, still = m.ssh(RELEASE)
    m.check(f"deck down: the holders let go of deck 2's device ({still.strip() or '?'} substreams still open)", still.strip() == "0")
    again = len(m.console())
    back = m._restart_program([])
    said = [l for l in m.console()[again:].splitlines() if "audio:" in l or "alsa:" in l or "deck-2" in l or "deck: ready" in l]
    if not back or "deck-2 in place" not in m.console()[again:]:
        _, kernel = m.ssh("echo status: $(head -n 3 /proc/asound/card0/pcm1p/sub0/status); "
                          "for p in /proc/[0-9]*; do for f in $p/fd/*; do case \"$(readlink $f 2>/dev/null)\" in */pcmC0D1*) echo holder: ${p##*/} $(cat $p/comm);; esac; done; done")
        said = kernel.splitlines() + said
    m.check(f"deck down: with the device let go the program starts with both decks again (restarted {back}; said {said})",
            back and "deck-2 in place" in m.console()[again:])
