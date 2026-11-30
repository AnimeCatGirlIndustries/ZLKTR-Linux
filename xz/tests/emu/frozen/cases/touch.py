# SPDX-License-Identifier: GPL-3.0-only
"""Touch: the touch controller (emu's TSC2007 model, read by the kernel's own tsc2007 driver
as the deck's is) reaches the program as the board's input device, and a press on a view's
switch shows that view on the scan-out; a touch too light for the driver to read, which the
driver can report only as it ends, at its greatest pressure, is no touch to the program
(docs/components/deck/spec/input.md, Touch; control.md, The controller's state)."""
from cases import display


def centre(view):
    """The middle of a view's switch: its row at the foot of the right column."""
    i = display.VIEWS.index(view)
    top = display.PANEL_H - (len(display.VIEWS) - i) * display.ROW_H
    return display.PANEL_W - display.FLANK_W // 2, top + display.ROW_H // 2


def shown(m):
    """The view whose switch the scan-out marks, or None when none or several are."""
    dump = m.path("touch.ppm")
    m.qmp.cmd("screendump", filename=dump, device="ipu1")
    w, _, img = display.read_ppm(dump)
    # where the display case reads a switch's colour: clear of its label
    marked = [v for v in display.VIEWS
              if display.px(img, w, display.PANEL_W - 20, centre(v)[1] + display.ROW_H // 2 - 10) == display.COLORS["shown"]]
    return marked[0] if len(marked) == 1 else None


def run(m):
    s = m.stats()
    m.check(f"touch: the program has the touch controller's input device open (touch.open {s.get('touch.open')})",
            s.get("touch.open") == "1")
    try:
        before = int(m.stats().get("touch.reports", -1))
        m.press(*centre("settings"))
        after = int(m.stats().get("touch.reports", -1))
        view = shown(m)
        m.check(f"touch: a press on the settings switch is read (touch.reports {before} to {after}) and the scan-out "
                f"marks that switch ({view})", after > before and view == "settings")

        # a touch the driver cannot read (at its limit): whatever the driver gives as it ends
        # is at its greatest pressure, and the program takes no report from it
        light = int(m.stats().get("touch.reports", -1))
        m.touch(*centre("browser"), ohms=3300)
        m.release()
        unread = int(m.stats().get("touch.reports", -1))
        view = shown(m)
        m.check(f"touch: a touch too light to read is no touch: no report taken (touch.reports {light} to {unread}) "
                f"and the view is unchanged ({view})", unread == light and view == "settings")
    finally:
        # as the case found it: the decks view
        m.press(*centre("decks"))
    m.check(f"touch: a press on the decks switch shows the decks view again ({shown(m)})", shown(m) == "decks")
