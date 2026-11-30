# SPDX-License-Identifier: GPL-3.0-only
"""A link whose clock stops while its deck plays (docs/components/deck/spec/audio.md, Faults):
the driver suspends the stream and the deck's thread, told so by its wait and its write, goes
silent and still, says it once, and tries its device again once a second; the other deck plays
on and the heartbeat goes on. When the clock is back the deck plays again by itself. The clock
is held at the far end of deck 1's link, in the machine's sound model."""
import time
from tests.e2e.emulator.cases.audio import DECK_LINK, FULL_SCALE_S24, RATE, heard

STOPPED = "audio: deck-1: its link's clock has stopped"
BACK = "audio: deck-1: its link's clock is back"
# deck.<n>.stopped for a deck whose link's clock has stopped (control.Snapshot.Stopped)
SUSPENDED = 5
# The driver finds a stopped clock within twelve of the stream's periods (279 ms at the test
# build's 1,024 frames); the program says it at its next frame
SAID_S = 5
# Tries are a second apart (config.audio.link_retry_ms): held for several of them
HELD_S = 4
# After the release: the next try, the device seen to play, the program's next frame
BACK_S = 5


def clock(m, running):
    m.qmp.cmd("qom-set", path="/machine/sound", property="clock-1", value=running)


def stats(m):
    return {k: int(v) for k, v in m.stats().items() if v.lstrip("-").isdigit()}


def wait_for(m, text, since, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline and text not in m.console()[since:]:
        time.sleep(0.2)
    return text in m.console()[since:]


def run(m):
    before = len(m.console())
    first = stats(m)
    clock(m, False)
    try:
        said = wait_for(m, STOPPED, before, SAID_S)
        m.check("clock stopped: with deck 1's link's clock held the program says the clock has stopped", said)
        time.sleep(HELD_S)
        held = stats(m)
        text = m.console()[before:]
        m.check(f"clock stopped: it is one stop however many tries are made while it stands (said {text.count(STOPPED)} times; "
                f"deck.1.clock_stops {first.get('deck.1.clock_stops')} to {held.get('deck.1.clock_stops')}; deck.1.stopped {held.get('deck.1.stopped')})",
                text.count(STOPPED) == 1 and held.get("deck.1.clock_stops") == first.get("deck.1.clock_stops", 0) + 1
                and held.get("deck.1.stopped") == SUSPENDED)
        capture = heard(m)
        deck1, deck2 = capture.of(1, DECK_LINK[1]), capture.of(1, DECK_LINK[2])
        m.check(f"clock stopped: deck 1's link carries nothing while its clock stands and deck 2's every frame "
                f"({len(deck1)} and {len(deck2)} frames in a second; deck 2's link {len(capture.missing(DECK_LINK[2]))} missing, "
                f"{len(capture.breaks(DECK_LINK[2]))} breaks; deck.2.stopped {held.get('deck.2.stopped')})",
                not deck1 and len(deck2) >= RATE // 2 and not capture.missing(DECK_LINK[2]) and not capture.breaks(DECK_LINK[2])
                and held.get("deck.2.stopped") == 0)
        m.check("clock stopped: the heartbeat goes on and the program does not exit",
                "heartbeat stalled" not in text and "deck exited" not in text and "no deck plays" not in text)
    finally:
        back = len(m.console())
        clock(m, True)
    returned = wait_for(m, BACK, back, BACK_S)
    m.check("clock stopped: with the clock back the deck plays again by itself, and says so", returned)
    left, _ = heard(m).samples(DECK_LINK[1])
    peak = max((abs(v) for v in left), default=0)
    after = stats(m)
    m.check(f"clock stopped: deck 1's link carries the tone again ({len(left)} frames, peak {peak / FULL_SCALE_S24:.3f} of full scale; "
            f"deck.1.stopped {after.get('deck.1.stopped')})",
            len(left) >= RATE // 2 and 0.45 * FULL_SCALE_S24 <= peak and after.get("deck.1.stopped") == 0)
    m.check(f"clock stopped: deck 1 reports another stream, its device prepared again, and deck 2 the one it had "
            f"(deck.1.stream {first.get('deck.1.stream')} to {after.get('deck.1.stream')}; deck.2.stream {first.get('deck.2.stream')} to {after.get('deck.2.stream')})",
            after.get("deck.1.stream", 0) > first.get("deck.1.stream", 0) and after.get("deck.2.stream") == first.get("deck.2.stream"))
