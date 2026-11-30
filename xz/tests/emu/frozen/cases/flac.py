# SPDX-License-Identifier: GPL-3.0-only
"""A FLAC played from the stick (docs/components/deck/spec/storage.md, The disk thread): the
disk thread fills its lane's pages by decoding, and what leaves deck 1's link is the
file's audio frame for frame, as the `disk` case shows for a WAV."""
import os, shutil, time
import stick
from cases import disk


def run(m):
    if not os.path.exists(stick.DEFAULT):
        stick.make()
    image = m.path("flac-stick.img")
    shutil.copyfile(stick.DEFAULT, image)
    m.check("flac: the stick is plugged in", m.stick_attach(image))
    seen = len(m.console())
    try:
        with m.program_with([f"--play={stick.FLAC_NAME}"]):
            line = f"deck: playing {stick.FLAC_NAME} on deck 1, lane 1: {stick.FLAC_FRAMES} frames at 16 bits"
            deadline = time.time() + 40
            while time.time() < deadline and line not in m.console()[seen:]:
                time.sleep(0.5)
            m.check("flac: the disk thread answers ready and the track is loaded and started, with its length and depth",
                    line in m.console()[seen:])
            text = m.console()[seen:]
            grid = f"disk: {stick.FLAC_NAME}: beat grid of 1 anchors, the first beat at frame 11025, 100.00 beats a minute at its end"
            marks = f"disk: {stick.FLAC_NAME}: {stick.FLAC_POINTS} points from its tag"
            m.check("flac: its beat grid and its hot cues are read from the FLAC's own comments, before it is said to be loaded",
                    grid in text and marks in text and 0 <= text.find(grid) < text.find(line))
            first, last, good, n, told = disk.played(m)
            m.check(f"flac: a second of deck 1's link is the file frame for frame ({n} frames, {first} to {last}; {told})",
                    good and last > first)
            s = m.stats()
            fills, failed = int(s.get("disk.fills", -1)), int(s.get("disk.failed_fills", -1))
            m.check(f"flac: its pages were filled by decoding and none failed (disk.fills {fills}, disk.failed_fills {failed}, "
                    f"a fill {s.get('disk.fill_us_avg')} us mean and {s.get('disk.fill_us_max')} us at longest; engine.starved {s.get('engine.starved')})",
                    fills > 0 and failed == 0 and s.get("disk.failed_reads") == "0" and s.get("engine.starved") == "0")
    finally:
        before = len(m.console())
        m.stick_pull()
        deadline = time.time() + 20
        while time.time() < deadline and "disk: stick sda1 unmounted" not in m.console()[before:]:
            time.sleep(0.5)
        m.check("flac: the stick pulled, the program's disk thread unmounts it", "disk: stick sda1 unmounted" in m.console()[before:])
