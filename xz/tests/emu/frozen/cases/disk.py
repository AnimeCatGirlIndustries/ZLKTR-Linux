# SPDX-License-Identifier: GPL-3.0-only
"""The disk thread: the program started with --play on the stick's position.wav reads it
through its disk thread into the arena and plays it on deck 1's link frame for frame, with
nothing starved and no read failed; and it goes on doing so with the stick slowed to
1 MiB a second. Each frame of that file says where it is, so the capture names the frames
that played. The test build's audio period (config.zig, test_block_frames) is one the
emulated machine keeps without an underrun, so every captured frame must be the one after
the frame before it: a break of any kind fails the case. The program mounts the stick
itself at its start, a load names a file on it, and at its stop it syncs and unmounts it:
the stick's file system is clean afterwards."""
import os, re, shutil, time
import stick
from cases import audio, display

ROOT = "/run/stick/sda1"
FILE = stick.WAV_NAME
# The SQLite release compiled in: `version` in deck/library/sqlite.zig.
SQLITE = re.search(r'pub const version = "([0-9.]+)"', open(os.path.join(stick.ROOT, "deck", "library", "sqlite.zig")).read()).group(1)
FULL_SCALE_S24 = 8388607
# a 16-bit sample v reaches the link as trunc(v / 32768 * FULL_SCALE_S24): this many per step
STEP = FULL_SCALE_S24 / 32768


def configured(name):
    """A number of the program's own configuration (deck/config.zig)."""
    text = open(os.path.join(os.path.dirname(__file__), "../../../../deck/config.zig")).read()
    return int(re.search(rf"\b{name}(?:: \w+)? = ([0-9_]+)", text).group(1).replace("_", ""))


def page_frames():
    """Frames of the 16-bit stereo file in one page of the arena (stream.page_bytes)."""
    return configured("page_bytes") // 4


def indices(left, right):
    """The frame index each captured frame carries: its low sixteen bits on the left
    channel and its high sixteen on the right (stick.frame_bytes)."""
    return [((round(r / STEP) & 0xFFFF) << 16) | (round(l / STEP) & 0xFFFF) for l, r in zip(left, right)]


def breaks(found):
    """Places where a captured frame is not the one after the frame before it."""
    return sum(1 for a, b in zip(found, found[1:]) if b != a + 1)


def shape(found):
    """What the breaks are, for a check's line: frames that carry index 0 (silence, where
    a period did not arrive) and the longest run of them; among the frames that carry
    audio, how many go back or stay (audio played again) and how many skip ahead (audio
    never played), with the largest of each. Then where the steps fall: how many leave or
    enter a page of the arena at its edge, each named; and how many leave or enter a block
    of the engine at its edge. A late period cuts the audio between blocks, and a page's
    edge is a block's edge when the track started on one, so some steps of a late period
    fall on a page's edge; a step made by reading leaves a page's edge for another page,
    or for silence, by a length no late period makes."""
    silent = sum(1 for i in found if i == 0)
    longest = run = 0
    for i in found:
        run = run + 1 if i == 0 else 0
        longest = max(longest, run)
    heard = [i for i in found if i != 0]
    steps = [b - a for a, b in zip(heard, heard[1:]) if b != a + 1]
    page = page_frames()
    block = configured("test_block_frames")
    cuts = [(a, b) for a, b in zip(heard, heard[1:]) if b != a + 1]
    at_page = [(a, b) for a, b in cuts if b % page == 0 or (a + 1) % page == 0]
    at_block = sum(1 for a, b in cuts if b % block == 0 or (a + 1) % block == 0)
    back = [d for d in steps if d <= 0]
    ahead = [d for d in steps if d > 1]
    return (f"{silent} silent frames, the longest run {longest}; {len(back)} steps back, the largest {-min(back, default=0)};"
            f" {len(ahead)} steps ahead, the largest {max(ahead, default=0)};"
            f" {len(at_page)} of the steps at a page's edge ({page} frames)"
            + "".join(f", {a} to {b}" for a, b in at_page[:8])
            + f"; {at_block} at a block's edge ({block} frames)")


def steps(found):
    """Among the frames that carry audio, the places where one is not the frame after the
    one before it."""
    heard = [i for i in found if i != 0]
    return sum(1 for a, b in zip(heard, heard[1:]) if b != a + 1)


def in_order(found, n):
    """Whether a capture is the file played frame for frame: at least half a second of
    it, and every frame the one after the frame before it. Silence, audio heard again and
    audio skipped are all breaks; what they were is printed, to be read."""
    return n >= 44100 // 2 and bool(found) and breaks(found) == 0


def played(m):
    """A second of deck 1's link, as (first index, last index, in order, frames, what was
    heard), with the underruns the program counted during it (audio.xruns). A capture is
    taken again, up to three times; the last stands."""
    found, n, told, good = [], 0, "", False
    for _ in range(3):
        before = audio.xruns(m)
        (left, right), n = audio.capture(m, 1)
        during = audio.xruns(m) - before
        found = indices(left, right)
        told = f"{breaks(found)} breaks; {during} underruns counted during the capture; {steps(found)} steps; {shape(found)}"
        good = in_order(found, n)
        if good:
            break
    heard = [i for i in found if i != 0]
    return (heard[0], heard[-1], good, n, told) if heard else (0, 0, False, n, told)


def counters(m):
    s = m.stats()
    names = ("disk.loads", "disk.refused", "disk.pages", "disk.failed_reads", "disk.refused_pages",
             "disk.answers_dropped", "disk.stopped", "disk.events_lost", "engine.starved")
    return {k: int(s.get(k, -1)) for k in names}


def playhead_y():
    """The playhead's row at its default (the setting `view.playhead`, deck/ui/layout.zig's
    `playhead_row`): that many rows under the header."""
    text = open(os.path.join(os.path.dirname(__file__), "../../../../deck/ui/layout.zig")).read()
    row = int(re.search(r"playhead_row = struct \{.*?default: i32 = ([0-9]+)", text, re.S).group(1))
    return configured("header_height") + row


def strips_columns(deck):
    """A deck's lanes' area across the panel, deck 0 the left, as deck/ui/layout.zig places it
    with both decks shown: in the deck's half of the centre, beside its whole-track strip on
    the outer edge, a margin from each side. Every lane the view shows is inside it."""
    flank, overview, margin = configured("flank_width"), configured("overview_width"), configured("lane_margin")
    half = (display.PANEL_W - 2 * flank) // 2
    x0 = flank + overview + margin if deck == 0 else flank + half + margin
    return x0, x0 + half - overview - 2 * margin


def lane_pixels(m):
    """How many pixels of each deck's lanes' area, between its header and the playhead's line,
    a screen dump shows other than the background."""
    dump = m.path("lanes.ppm")
    m.qmp.cmd("screendump", filename=dump, device="ipu1")
    w, _, img = display.read_ppm(dump)
    return [sum(1 for x in range(*strips_columns(deck)) for y in range(configured("header_height"), playhead_y())
                if display.px(img, w, x, y) != display.COLORS["background"]) for deck in (0, 1)]


def run(m):
    if not os.path.exists(stick.DEFAULT):
        stick.make()
    image = m.path("disk-stick.img")
    shutil.copyfile(stick.DEFAULT, image)
    m.check("disk: the program carries SQLite, and its disk thread said which at its start",
            f"disk: SQLite {SQLITE}" in m.console())
    m.check("disk: the stick is plugged in", m.stick_attach(image))
    seen = len(m.console())
    at_stop = seen
    try:
        with m.program_with([f"--play={FILE}"]):
            mounted = f"disk: stick sda1 (exfat) mounted at {ROOT}"
            deadline = time.time() + 20
            while time.time() < deadline and mounted not in m.console()[seen:]:
                time.sleep(0.5)
            m.check("disk: the disk thread mounts the stick at its start", mounted in m.console()[seen:])
            deadline = time.time() + 30
            line = f"deck: playing {FILE} on deck 1, lane 1: {stick.WAV_FRAMES} frames at 16 bits"
            while time.time() < deadline and line not in m.console()[seen:]:
                time.sleep(0.5)
            m.check("disk: the disk thread answers ready and the track is loaded and started, with its length and depth",
                    line in m.console()[seen:])

            first, last, good, n, told = played(m)
            c = counters(m)
            m.check(f"disk: a second of deck 1's link is the file frame for frame ({n} frames, {first} to {last}; {told})",
                    good and last > first)
            m.check("disk: one track loaded, none refused, pages read, no read failed, no page refused, the thread running"
                    f" ({c})", c["disk.loads"] == 1 and c["disk.refused"] == 0 and c["disk.pages"] > 0
                    and c["disk.failed_reads"] == 0 and c["disk.refused_pages"] == 0
                    and c["disk.answers_dropped"] == 0 and c["disk.stopped"] == 0)
            m.check(f"disk: no frame was silent for want of its audio (engine.starved {c['engine.starved']})", c["engine.starved"] == 0)
            why = m.stats().get("disk.last_refusal")
            m.check(f"disk: the counters name the last refusal, and there is none (disk.last_refusal {why})", why == "none")
            # the screen draws the playing lane's waveform from the rows the disk thread worked out
            drawn = lane_pixels(m)
            m.check(f"disk: the screen shows deck 1's track drawn from its waveform across its lanes, and nothing in deck 2's "
                    f"({drawn[0]} and {drawn[1]} pixels that are not the background)", drawn[0] > 1000 and drawn[1] == 0)

            # ---- a slow stick: one lane needs 176 kB a second of the megabyte it gives ----
            m.stick_limit(stick.SLOW_READ_BPS)
            m.ssh("echo 3 > /proc/sys/vm/drop_caches")
            time.sleep(4)
            later, last, good, n, told = played(m)
            slow = counters(m)
            m.stick_limit(0)
            m.check(f"disk: with the stick slowed to {stick.SLOW_READ_BPS >> 20} MiB a second the file plays on frame for frame"
                    f" ({later} to {last}; {told})", good and later > first)
            m.check(f"disk: and the thread kept reading with nothing starved and no read failed ({slow})",
                    slow["disk.pages"] > c["disk.pages"] and slow["engine.starved"] == 0 and slow["disk.failed_reads"] == 0)

            # ---- the stick pulled while it plays, then plugged in again ----
            ready = m.console().count("deck: ready")
            before_pull = len(m.console())
            m.stick_pull()
            gone = ("disk: stick sda1 gone", "disk: stick sda1 unmounted", f"disk: {FILE}: its stick is gone",
                    "deck: deck 1, lane 1 is unloaded and let go")
            deadline = time.time() + 20
            while time.time() < deadline and not all(g in m.console()[before_pull:] for g in gone):
                time.sleep(0.5)
            after = m.console()[before_pull:]
            m.check("disk: pulled while it plays, the stick is gone: the disk thread says so, unmounts it and tells the lane,"
                    " which the deck unloads and the UI thread then lets go"
                    f" ({', '.join(g for g in gone if g not in after) or 'all said'})", all(g in after for g in gone))
            lost = counters(m)["disk.events_lost"]
            m.check(f"disk: and the program runs on, not restarted, with no device event lost (disk.events_lost {lost})",
                    m.console().count("deck: ready") == ready and m.ssh(f"test ! -d {ROOT}")[0] == 0 and lost == 0)
            before_plug = len(m.console())
            m.check("disk: plugged in again, the stick is found", m.stick_attach(image))
            deadline = time.time() + 20
            while time.time() < deadline and mounted not in m.console()[before_plug:]:
                time.sleep(0.5)
            m.check("disk: and the disk thread mounts it again while the program runs", mounted in m.console()[before_plug:])
            # a program that ends without its stop leaves the stick mounted; the next start
            # takes it over and plays
            before_kill = len(m.console())
            ready = m.console().count("deck: ready")
            m.signal_program("KILL")
            left = "disk: stick sda1 was left mounted by a program that did not stop: unmounted"
            deadline = time.time() + 40
            while time.time() < deadline and not (m.console().count("deck: ready") > ready and line in m.console()[before_kill:]):
                time.sleep(0.5)
            after = m.console()[before_kill:]
            m.check("disk: killed while the stick is mounted, the next start unmounts what was left, mounts the stick afresh and plays the track",
                    left in after and 0 <= after.find(left) < after.find(mounted) < after.find(line))
            m.check("disk: and the program has its links open again", m.wait_program_links())
            at_stop = len(m.console())
        # the disk thread mounts on its own thread, so the restarted program can say ready
        # before it says the stick is mounted
        deadline = time.time() + 20
        stopped = m.console()[at_stop:]
        while time.time() < deadline and not 0 <= stopped.find("disk: stick sda1 unmounted") < stopped.rfind(mounted):
            time.sleep(0.5)
            stopped = m.console()[at_stop:]
        m.check("disk: at the program's stop the disk thread unmounted the stick, before it mounted it again on starting",
                0 <= stopped.find("disk: stick sda1 unmounted") < stopped.rfind(mounted))
    finally:
        # the program back on its own arguments has mounted the stick again and holds no
        # file of it. Only the disk thread unmounts what it mounted: the stick is pulled and
        # the thread is waited for, so the program is left with nothing it believes mounted
        before_last = len(m.console())
        m.stick_pull()
        deadline = time.time() + 20
        while time.time() < deadline and "disk: stick sda1 unmounted" not in m.console()[before_last:]:
            time.sleep(0.5)
        let_go = "disk: stick sda1 unmounted" in m.console()[before_last:]
    clean, said = stick.fsck(image)
    m.check(f"disk: pulled at the end, the stick is unmounted by the disk thread, and its file system is clean ({said})",
            let_go and clean)
    # a stick that is not exFAT is refused, and the counters say why
    other = stick.make_fat(m.path("fat-stick.img"))
    before_other = len(m.console())
    m.stick_attach(other)
    refused = "disk: /dev/sda1: not exFAT; not mounted"
    deadline = time.time() + 20
    while time.time() < deadline and refused not in m.console()[before_other:]:
        time.sleep(0.5)
    said_stick = m.stats().get("disk.stick")
    _, mounts = m.ssh("grep -c /run/stick /proc/mounts; true")
    m.check(f"disk: a FAT stick is refused as not exFAT and nothing is mounted (disk.stick {said_stick})",
            refused in m.console()[before_other:] and said_stick == "not_exfat" and mounts.split()[:1] == ["0"])
    m.stick_pull()
    deadline = time.time() + 10
    while time.time() < deadline and m.stats().get("disk.stick") != "none":
        time.sleep(0.5)
    m.check("disk: pulled, there is no stick (disk.stick none)", m.stats().get("disk.stick") == "none")
