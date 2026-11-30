# SPDX-License-Identifier: GPL-3.0-only
"""`--lanes=N`: with `--play`, the file plays on N lanes of its deck, read once a lane, each
lane at one over N. The lanes are not started on one frame, so the link carries the sum of
N copies a few blocks apart until they are; what is checked is that all N are loaded and
playing, nothing starved, and the link carries sound
(docs/components/deck/spec/README.md, Command line). It is the load the wake path and a
block's cost are measured under on the unit."""
import os, shutil, time
import stick
from cases import audio, disk

LANES = 8


def run(m):
    if not os.path.exists(stick.DEFAULT):
        stick.make()
    image = m.path("lanes-stick.img")
    shutil.copyfile(stick.DEFAULT, image)
    m.check("lanes: the stick is plugged in", m.stick_attach(image))
    seen = len(m.console())
    try:
        with m.program_with([f"--play={disk.FILE}", f"--lanes={LANES}"]):
            said = f"deck: --lanes: each file on {LANES} lanes of its deck, each at 1/{LANES}"
            playing = [f"deck: playing {disk.FILE} on deck 1, lane {n}: {stick.WAV_FRAMES} frames at 16 bits" for n in range(1, LANES + 1)]
            deadline = time.time() + 90
            while time.time() < deadline and not all(p in m.console()[seen:] for p in playing):
                time.sleep(0.5)
            text = m.console()[seen:]
            m.check(f"lanes: the file is loaded and started on {LANES} lanes of deck 1 "
                    f"({sum(1 for p in playing if p in text)} of {LANES} playing)", said in text and all(p in text for p in playing))
            # every lane reads its own copy and starts when it is ready, so the lanes are not in
            # step and the link is not the file frame for frame: it carries sound, no more is asked
            (left, right), n = audio.capture(m, 1)
            loud = max(abs(v) for v in left) if left else 0
            m.check(f"lanes: deck 1's link carries the lanes' sum ({n} frames, peak {loud / 8388607:.3f} of full scale)",
                    n >= 44100 // 2 and loud > 0)
            s = m.stats()
            m.check(f"lanes: the counters say so: {LANES} lanes of deck 1 playing, none waiting, none of deck 2 "
                    f"(deck.1.lanes_playing {s.get('deck.1.lanes_playing')}, lanes_waiting {s.get('deck.1.lanes_waiting')}, "
                    f"deck.2.lanes_playing {s.get('deck.2.lanes_playing')})",
                    s.get("deck.1.lanes_playing") == str(LANES) and s.get("deck.1.lanes_waiting") == "0" and s.get("deck.2.lanes_playing") == "0")
            m.check(f"lanes: nothing starved and no record was refused (engine.starved {s.get('engine.starved')}, "
                    f"engine.refused {s.get('engine.refused')}; deck 1's render {s.get('deck.1.render_us_avg')} us mean)",
                    s.get("engine.starved") == "0" and s.get("engine.refused") == "0")
    finally:
        # the program, back on its own arguments, has the stick mounted again: pulled, its
        # disk thread says so and unmounts it, and nothing is unmounted behind its back
        before = len(m.console())
        m.stick_pull()
        deadline = time.time() + 20
        while time.time() < deadline and "disk: stick sda1 unmounted" not in m.console()[before:]:
            time.sleep(0.5)
        m.check("lanes: the stick pulled, the program's disk thread unmounts it", "disk: stick sda1 unmounted" in m.console()[before:])
