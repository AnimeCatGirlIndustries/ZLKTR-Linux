# SPDX-License-Identifier: GPL-3.0-only
"""A track's beat grid and its defined points, read by the disk thread from the file's own
tags at its load (docs/components/deck/spec/timing.md, The beat grid;
docs/components/deck/spec/storage.md, The disk thread): the stick's two click tracks carry
a grid as Serato writes one, the steady one hot cues and a loop as well, and the program
says what it read of each; the clicks heard on deck 1's link are a beat apart by that
grid, and the screen draws its beat lines across deck 1's lanes that far apart, a bar's
first beat brighter (docs/components/deck/spec/control.md, The scene)."""
import os, shutil, time
import stick
from cases import audio, display
from cases.disk import configured, playhead_y, strips_columns

BEAT_FRAMES = 22050     # 120 beats a minute at 44,100
# a bar's line against a beat's, by their greys over the background (deck/ui/palette.zig: bar
# 787878, beat 383838, background 101010): (0x78 - 0x10) / (0x38 - 0x10) = 2.6; a line is
# taken for a bar well clear of a beat's weight and under a bar's
BAR_OVER_BEAT = 1.8
# how far a row's darkest channel, averaged, must stand above the background's to be part of a
# line: a beat's line (383838) puts at least a quarter of its colour in a row it touches
LINE_SEEN = (0x38 - 0x10) // 4


def beat_lines(m):
    """The beat lines a screen dump shows across deck 1's lanes' area, between the header and
    the playhead's line: (centre, is a bar) each. A line lies between rows, blended over the
    one to three it touches and over whatever is drawn under it (the lane's waveform, the
    background), so a row is judged by its darkest channel, which a line raises in every
    channel and a waveform's colour leaves at the background's: a line's rows are those
    whose darkest channel, averaged across the area, stands clear of the background's. Its
    centre is those rows' mean weighted by how far each stands clear, and its weight their
    sum: the same wherever between rows the line lies, since its colour is spread over its
    rows, not lost. A bar's grey stands 2.6 times as far over the background as a beat's, so
    a line is a bar when its weight is well over the lightest line's in sight."""
    dump = m.path("grid-lines.ppm")
    m.qmp.cmd("screendump", filename=dump, device="ipu1")
    w, _, img = display.read_ppm(dump)
    x0, x1 = strips_columns(0)
    floor = display.COLORS["background"] & 0xFF
    lit = {}
    for y in range(configured("header_height"), playhead_y()):
        darkest = [min((p := display.px(img, w, x, y)) >> 16, (p >> 8) & 0xFF, p & 0xFF) for x in range(x0, x1)]
        clear = sum(darkest) / len(darkest) - floor
        if clear >= LINE_SEEN:
            lit[y] = clear
    lines, run_ = [], []
    for y in sorted(lit) + [None]:
        if run_ and (y is None or y != run_[-1] + 1):
            weight = sum(lit[r] for r in run_)
            lines.append((sum(r * lit[r] for r in run_) / weight, weight))
            run_ = []
        if y is not None:
            run_.append(y)
    lightest = min((w for _, w in lines), default=0)
    return [(centre, weight >= BAR_OVER_BEAT * lightest) for centre, weight in lines]


def lines_problems(found):
    """What is wrong with the beat lines of a steady 120 beats a minute; empty when nothing is."""
    rows = BEAT_FRAMES / configured("waveform_row_frames")
    span = playhead_y() - configured("header_height")
    # a line at the header's edge may be cut by it
    if len(found) < int(span // rows) - 1:
        return [f"{len(found)} lines, want at least {int(span // rows) - 1}"]
    bad = []
    ys = [y for y, _ in found]
    apart = [b - a for a, b in zip(ys, ys[1:])]
    # placed between rows, the lines keep the beat's spacing to well under a row
    if any(abs(d - rows) > 0.6 for d in apart):
        bad.append(f"lines {[round(d, 2) for d in apart]} rows apart, want {rows:.0f}")
    bars = [i for i, (_, bar) in enumerate(found) if bar]
    if not bars or bars != list(range(bars[0] % 4, len(found), 4)):
        bad.append(f"bars at lines {bars} of {len(found)}, want every fourth")
    return bad


def onsets(samples):
    """Where sound begins after at least a hundredth of a second of silence."""
    found, quiet = [], 441
    for i, v in enumerate(samples):
        if v != 0:
            if quiet >= 441:
                found.append(i)
            quiet = 0
        else:
            quiet += 1
    return found


def run(m):
    if not os.path.exists(stick.DEFAULT):
        stick.make()
    image = m.path("grid-stick.img")
    shutil.copyfile(stick.DEFAULT, image)
    m.check("grid: the stick is plugged in", m.stick_attach(image))
    seen = len(m.console())
    try:
        with m.program_with([f"--play={stick.CLICK_NAME}", f"--play={stick.CHANGE_NAME}"]):
            steady = f"disk: {stick.CLICK_NAME}: beat grid of 1 anchors, the first beat at frame 0, 120.00 beats a minute at its end"
            changing = f"disk: {stick.CHANGE_NAME}: beat grid of 2 anchors, the first beat at frame 0, 150.00 beats a minute at its end"
            playing = f"deck: playing {stick.CLICK_NAME} on deck 1, lane 1: {stick.CLICK_FRAMES} frames at 16 bits"
            deadline = time.time() + 40
            while time.time() < deadline and not all(l in m.console()[seen:] for l in (steady, changing, playing)):
                time.sleep(0.5)
            text = m.console()[seen:]
            m.check("grid: the steady click track's grid is read from its tag: one anchor at frame 0, 120 beats a minute", steady in text)
            m.check("grid: the track whose tempo changes has two anchors and 150 beats a minute at its end", changing in text)
            marks = f"disk: {stick.CLICK_NAME}: {stick.CLICK_POINTS} points from its tag"
            m.check(f"grid: the steady track's hot cues and loop are read from its tag too ({stick.CLICK_POINTS} points), and the other track, which has none, says nothing",
                    marks in text and f"disk: {stick.CHANGE_NAME}: " + "0 points" not in text and text.count(" points from its tag") == 1)
            m.check("grid: each grid is read before its track is said to be loaded",
                    playing in text and 0 <= text.find(steady) < text.find(playing))
            # a second of deck 1's link holds two clicks at 120 beats a minute; a capture is
            # taken again, as the audio case does, when a period came late in it
            apart, told = [], ""
            for _ in range(3):
                before = audio.xruns(m)
                (left, _right), n = audio.capture(m, 1, 2)
                late = audio.xruns(m) - before
                found = onsets(left)
                apart = [b - a for a, b in zip(found, found[1:])]
                told = f"{n} frames, clicks at {found[:4]}, {late} underruns during the capture"
                if apart and all(d == BEAT_FRAMES for d in apart):
                    break
            m.check(f"grid: the clicks on deck 1's link are one beat of that grid apart, {BEAT_FRAMES} frames ({told})",
                    bool(apart) and all(d == BEAT_FRAMES for d in apart))
            found = beat_lines(m)
            bad = lines_problems(found)
            m.check(f"grid: the screen draws deck 1's beat lines a beat apart across its lanes, every fourth a bar "
                    f"(centres {[round(y, 2) for y, _ in found]}, bars {[round(y, 2) for y, b in found if b]})" + "".join("; " + b for b in bad), not bad)
    finally:
        before = len(m.console())
        m.stick_pull()
        deadline = time.time() + 20
        while time.time() < deadline and "disk: stick sda1 unmounted" not in m.console()[before:]:
            time.sleep(0.5)
        m.check("grid: the stick pulled, the program's disk thread unmounts it", "disk: stick sda1 unmounted" in m.console()[before:])
