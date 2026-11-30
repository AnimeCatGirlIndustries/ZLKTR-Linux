# SPDX-License-Identifier: GPL-3.0-only
"""A stick's configuration (docs/components/deck/notes/config-plan.md): the disk thread reads
`deck.conf` at the stick's root when it mounts the stick and stages it; a file with a wrong
line is refused whole with its line named; mounting applies nothing; a press on the usb
target puts a staged configuration in force, which the screen then draws with; a stick
pulled takes its staging and leaves what was applied; a press with nothing ready does
nothing."""
import os, shutil, time
import stick
from cases import display

ROOT = "/run/stick/sda1"
GOOD = "# a DJ's set-up\npalette.background = 000000\npalette.lane_0 = ff8800\n"
BAD = "palette.background = 000000\npalette.lane_99 = 112233\n"
# The usb target, at the foot of the left column, in scene pixels (deck/ui/layout.zig).
USB_TARGET = (60, 450)


def wait(m, since, line, seconds=20):
    deadline = time.time() + seconds
    while time.time() < deadline and line not in m.console()[since:]:
        time.sleep(0.5)
    return line in m.console()[since:]


def plug(m, image):
    since = len(m.console())
    m.stick_attach(image)
    return since, wait(m, since, f"disk: stick sda1 (exfat) mounted at {ROOT}")


def pull(m):
    since = len(m.console())
    m.stick_pull()
    return wait(m, since, "disk: stick sda1 unmounted")


def background(m, want, seconds=5):
    """The scan-out's background (the centre of the empty decks view) once it is `want`, or
    what it last was."""
    dump = m.path("config-panel.ppm")
    deadline = time.time() + seconds
    while True:
        m.qmp.cmd("screendump", filename=dump, device="ipu1")
        w, _, img = display.read_ppm(dump)
        got = display.px(img, w, 260, 100)
        if got == want or time.time() > deadline:
            return got
        time.sleep(0.2)


def counts(m):
    """How many configurations were applied, and how many presses found nothing to apply."""
    s = m.stats()
    return int(s.get("ui.config_applied", -1)), int(s.get("ui.apply_refused", -1))


def write(m, text):
    """Put a configuration file on the mounted stick, as a computer would have."""
    with open(m.path("deck.conf"), "w") as f:
        f.write(text)
    with open(m.path("deck.conf"), "rb") as f:
        status, _ = m.ssh(f"cat > {ROOT}/deck.conf && sync", stdin=f)
    return status == 0


def run(m):
    if not os.path.exists(stick.DEFAULT):
        stick.make()
    image = m.path("config-stick.img")
    shutil.copyfile(stick.DEFAULT, image)

    # the system's configuration is read once, when the program starts
    system = "config: the system's configuration: 0 settings set"
    m.check("config: at its start the program read the system's configuration, which sets nothing", system in m.console())
    _, mounted = plug(m, image)
    said = m.stats().get("disk.config")
    m.check(f"config: a stick with no configuration file is mounted and nothing is staged (disk.config {said})",
            mounted and said == "none")
    m.check("config: a configuration file is written to the stick", write(m, GOOD))
    m.check("config: the stick is pulled and unmounted", pull(m))

    since, mounted = plug(m, image)
    loaded = wait(m, since, "disk: deck.conf: ready, 2 settings set")
    said = m.stats().get("disk.config")
    m.check(f"config: plugged in again, its file is read and staged, two settings set (disk.config {said})",
            mounted and loaded and said == "ready")
    # mounting applies nothing: the file asks for a black background and the screen keeps its own
    built_in = display.COLORS["background"]
    time.sleep(1)
    got = background(m, built_in)
    m.check(f"config: mounting applies nothing: the screen still draws its built-in background ({built_in:06x}, the scan-out's {got:06x})", got == built_in)

    # the user's word: a press on the usb target puts the staged configuration in force
    applied, refused_presses = counts(m)
    since = len(m.console())
    m.press(*USB_TARGET)
    said_so = wait(m, since, "config: the stick's configuration is in force", 10)
    now, _ = counts(m)
    got = background(m, 0x000000)
    m.check(f"config: a press on the usb target applies it: said, counted once, and the screen draws the file's background (ui.config_applied {applied} to {now}; 000000, the scan-out's {got:06x})",
            said_so and now == applied + 1 and got == 0x000000)

    m.check("config: a file naming a setting that does not exist is written to the stick", write(m, BAD))
    m.check("config: the stick is pulled and unmounted", pull(m))
    said = m.stats().get("disk.config")
    got = background(m, 0x000000)
    m.check(f"config: with the stick out nothing is staged and what was applied stays in force (disk.config {said}; the scan-out's {got:06x})",
            said == "none" and got == 0x000000)
    # with nothing staged a press does nothing but count itself as refused
    m.press(*USB_TARGET)
    still, refused_now = counts(m)
    m.check(f"config: a press with no stick applies nothing (ui.config_applied {still}, ui.apply_refused {refused_presses} to {refused_now})",
            still == now and refused_now == refused_presses + 1)

    since, mounted = plug(m, image)
    refused = wait(m, since, "disk: deck.conf: refused: line 2: unknown_setting")
    said = m.stats().get("disk.config")
    m.check(f"config: the wrong file is refused whole, its line named (disk.config {said})",
            mounted and refused and said == "refused")
    m.press(*USB_TARGET)
    still, refused_last = counts(m)
    got = background(m, 0x000000)
    m.check(f"config: a press with a refused file applies nothing and changes nothing in force (ui.config_applied {still}, ui.apply_refused {refused_last}; the scan-out's {got:06x})",
            still == now and refused_last == refused_now + 1 and got == 0x000000)
    m.check("config: the stick pulled, the program's disk thread unmounts it", pull(m))
    # started anew, the program is back on the system's configuration, for the cases after
    m.check("config: the program is started anew", m._restart_program([]))
    got = background(m, built_in)
    m.check(f"config: and draws the system's configuration again, its built-in background ({built_in:06x}, the scan-out's {got:06x})", got == built_in)
