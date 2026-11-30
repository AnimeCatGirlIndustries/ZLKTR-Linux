# SPDX-License-Identifier: GPL-3.0-only
"""Audio: what the program sends the mixer DSP is the 440 Hz test tone at half scale of S24 on
deck 1's link, mono, and exact silence on deck 2's, every frame of both links sent with none
missing. Read at the links' far end (the emulator's sound model, lib.sound_capture): the two
24-bit words of each frame as they left the SoC, both links by the one clock."""
import time
from tests.e2e.emulator import sound
from tests.e2e.emulator.lib import TEMPO_CENTRES, power_reply

FULL_SCALE_S24 = 8388607
RATE = 44100
DECK_LINK = {1: 0, 2: 1}


def heard(m, seconds=1):
    """One capture of both links for about `seconds` of the far end's clock."""
    return m.sound_take(int(RATE * seconds))


def capture(m, deck, seconds=1):
    """About `seconds` of one deck's link as ((left, right), frames)."""
    left, right = heard(m, seconds).samples(DECK_LINK[deck])
    return (left, right), len(left)


def link_problems(capture, deck):
    """What is wrong with the capture of one deck's link as a whole stream: records dropped,
    no stream running, a frame the SoC had no word for, a frame not sent at all."""
    link, bad = DECK_LINK[deck], []
    if capture.dropped():
        bad.append(f"the capture dropped {capture.dropped()} records")
    if not capture.streams(link):
        bad.append(f"deck {deck}'s link has no stream running")
    if capture.missing(link):
        bad.append(f"deck {deck}'s link underran at {len(capture.missing(link))} frames (first at {capture.missing(link)[0]})")
    if capture.breaks(link):
        bad.append(f"deck {deck}'s link skipped frames at {capture.breaks(link)[:3]}")
    return bad


def xruns(m):
    """The program's count of output underruns (/run/deck.stats)."""
    return int(m.stats().get("audio.xruns", -1))


def audio_problems(m):
    """Deck 1's link carries the 440 Hz tone at half scale, mono; deck 2's link carries
    exact silence; both are whole."""
    capture = heard(m)
    deck1, deck2 = capture.samples(DECK_LINK[1]), capture.samples(DECK_LINK[2])
    n, n2 = len(deck1[0]), len(deck2[0])
    bad = link_problems(capture, 1) + link_problems(capture, 2)
    if n < RATE // 2 or n2 < RATE // 2:
        return bad + [f"short captures: {n} and {n2} frames"], 0.0
    freq = 0.0
    for ch in (0, 1):
        seg = deck1[ch]
        peak = max(abs(v) for v in seg)
        if not 0.49 * FULL_SCALE_S24 <= peak <= 0.5 * FULL_SCALE_S24 + 1:
            bad.append(f"deck 1 channel {ch} peak is {peak / FULL_SCALE_S24:.4f} of full scale, want 0.5")
        crossings = sum(1 for a, b in zip(seg, seg[1:]) if (a < 0) != (b < 0))
        freq = crossings / 2 * RATE / n
        if not 439 <= freq <= 441:
            bad.append(f"deck 1 channel {ch} is {freq:.1f} Hz, want 440")
    if deck1[0] != deck1[1]:
        bad.append("deck 1's left and right differ; the tone is mono")
    if any(deck2[0]) or any(deck2[1]):
        bad.append("deck 2 is not silent")
    return bad, freq


def run(m):
    before = xruns(m)
    bad, freq = audio_problems(m)
    m.check(f"audio: 440 Hz tone ({freq:.1f}) at half scale of S24 on deck 1's link, deck 2's silent, every frame of both sent "
            f"({xruns(m) - before} underruns counted by the program meanwhile)" + ("".join("; " + b for b in bad)), not bad)
    # the counters say what plays: the tone's one lane on deck 1, at the track's own speed
    # (the sliders' replies at rest are their centres), nothing on deck 2
    st = m.stats()
    said = {k: st.get(k) for k in ("deck.1.lanes_playing", "deck.1.tempo_ppm", "deck.2.lanes_playing", "deck.2.tempo_ppm")}
    # what each deck reports to the timing thread: its device's pointer with the kernel's
    # stamp for it, which move together at the device's rate, and the stream they are of
    time.sleep(1)
    later = m.stats()
    edges = {}
    for deck in (1, 2):
        frames = int(later.get(f"deck.{deck}.edge_frames", 0)) - int(st.get(f"deck.{deck}.edge_frames", 0))
        ns = int(later.get(f"deck.{deck}.edge_ns", 0)) - int(st.get(f"deck.{deck}.edge_ns", 0))
        edges[deck] = (frames, ns, int(later.get(f"deck.{deck}.stream", 0)), int(st.get(f"deck.{deck}.stream", 0)))
    m.check("audio: each deck reports its device's pointer and the kernel's stamp for it, moving together at the device's rate "
            + "; ".join(f"deck {d}: {f} frames in {n // 1000} us, {f * 1e9 / n if n else 0:.0f} a second, stream {s}" for d, (f, n, s, _) in edges.items()),
            all(n > 0 and abs(f * 1e9 / n - RATE) < RATE * 0.02 and s >= 1 and s == was for f, n, s, was in edges.values()))
    m.check(f"audio: the counters say one lane of deck 1 plays at a tempo of exactly 1 and deck 2 plays nothing ({said})",
            said == {"deck.1.lanes_playing": "1", "deck.1.tempo_ppm": "1000000", "deck.2.lanes_playing": "0", "deck.2.tempo_ppm": "1000000"})

    # a control's way to the outputs: deck 1's tempo slider moved, and the deck says how long
    # its control took to be taken and to leave the SoC as sound. The test build's period is
    # 1,024 frames and its device holds four: what is heard is at most four periods after the
    # control was taken, and never before
    period_us = 1024 * 1_000_000 // RATE
    before = m.stats()
    m.send("power", power_reply(tempo=(TEMPO_CENTRES[0] + 3000, TEMPO_CENTRES[1])))
    time.sleep(1)
    after = m.stats()
    m.rest()
    timed = int(after.get("deck.1.controls_timed", 0)) - int(before.get("deck.1.controls_timed", 0))
    taken, out = int(after.get("deck.1.control_taken_us", -1)), int(after.get("deck.1.control_out_us", -1))
    m.check(f"audio: a control's way to the outputs is timed: deck 1's tempo slider moved, taken {taken} us after its stamp and "
            f"leaving the SoC {out} us after it ({timed} controls timed; worst {after.get('deck.1.control_out_us_max')} us; "
            f"tempo_ppm {after.get('deck.1.tempo_ppm')})",
            timed >= 1 and 0 <= taken <= out <= taken + 4 * period_us + 50_000 and after.get("deck.1.tempo_ppm") != "1000000")
