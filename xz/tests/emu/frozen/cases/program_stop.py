# SPDX-License-Identifier: GPL-3.0-only
"""The program's requested stop (docs/components/deck/spec/runtime.md, Stop; audio.md,
Stopping): on SIGTERM, with the test tone playing on deck 1, the deck's output fades to
silence instead of being cut, the link then carries only zeros until its transmitter is
switched off, every thread ends inside the program's limit and the program exits on its
own; the supervisor starts it again. Read at the link's far end (lib.sound_capture)."""
import time
from tests.e2e.emulator import sound
from tests.e2e.emulator.cases.audio import FULL_SCALE_S24, DECK_LINK, RATE

# Tone captured before the signal
LEAD_S = 0.6
# The fade: config.audio.stop_fade_ms, a straight line to zero. At the test build's
# 1,024-frame block it is 5 blocks, 116 ms; the tone is at half scale.
FADE_MS = 100
HALF = FULL_SCALE_S24 // 2
# A window of the tone's period and more (440 Hz: 100 frames), so each holds a peak
WINDOW = 441
# A cut ends at the tone's level; a fade's last window before zero is within one window's
# step of it, so under a tenth of the tone's level
END_LIMIT = HALF // 10


def windows_peak(samples):
    return [max(abs(v) for v in samples[i:i + WINDOW]) for i in range(0, len(samples) - WINDOW + 1, WINDOW)]


def run(m):
    before = len(m.console())
    with m.sound_capture() as heard:
        time.sleep(LEAD_S)
        started = m._restart_program([])
    text = m.console()[before:]
    m.check("stop: on SIGTERM the program says it is stopping, ends inside its limit with no stop left incomplete, and is started again",
            started and "deck: stopping" in text and "stop incomplete" not in text and "deck: stopping:" not in text)
    # the stream that was playing: from the capture's start to the first time deck 1's
    # transmitter is switched off
    link = DECK_LINK[1]
    ends = [end for _, end in heard.streams(link) if end is not None]
    if heard.dropped() or not ends:
        kinds = sorted({(r.kind, r.link) for r in heard.records})
        events = [(r.frame, r.kind, r.link) for r in heard.records if r.kind not in (sound.SENT, sound.RECORD_INPUT)]
        m.check(f"stop: the capture holds deck 1's stream to its end ({heard.dropped()} records dropped, {len(ends)} ends seen; "
                f"{len(heard.records)} records of (kind, link) {kinds}; events {events[:12]})", False)
        return
    seg = [sample for record, sample in zip(heard.of(sound.SENT, link), heard.samples(link)[0]) if record.frame < ends[0]]
    peaks = windows_peak(seg)
    loud = [i for i, p in enumerate(peaks) if p > HALF * 9 // 10]
    if not loud:
        m.check(f"stop: the capture holds the tone ({len(seg)} frames, no window at its level)", False)
        return
    # the fade ends at the last frame that is not zero: from there to the stream's end the
    # link carries only what the deck wrote after it
    start = loud[-1] * WINDOW
    end = next((k + 1 for k in range(len(seg) - 1, start - 1, -1) if seg[k] != 0), start)
    tail = peaks[loud[-1]:end // WINDOW + 1]
    falling = all(b <= a + HALF // 50 for a, b in zip(tail, tail[1:]))
    last = max((abs(v) for v in seg[max(start, end - WINDOW):end]), default=0)
    fade_ms = (end - start) * 1000 // RATE
    m.check(f"stop: deck 1's output falls to silence in a straight line over about {FADE_MS} ms instead of being cut "
            f"(from the last window at the tone's level to silence {fade_ms} ms; the last window before it peaks at "
            f"{last / FULL_SCALE_S24:.3f} of full scale)",
            falling and FADE_MS // 2 <= fade_ms <= FADE_MS * 3 and last < END_LIMIT)
    missing = [f for f in heard.missing(link) if f < ends[0]]
    m.check(f"stop: after the fade the link carried only zeros until its transmitter was switched off ({len(seg) - end} frames of "
            f"silence; {len(missing)} frames the SoC had no word for before the end)", len(seg) - end > 0)
