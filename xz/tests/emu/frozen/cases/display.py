# SPDX-License-Identifier: GPL-3.0-only
"""Display: a screen dump of the IPU's scan-out (device "ipu1": what the panel is sent) is the
800x480 decks view with nothing loaded, drawn by the 3D core's stand-in, resolved into the
scanout buffer and shown through the kernel's own IPU and LDB drivers: the columns, the view
switches with the decks view's marked and labelled, each deck's playhead line. That frames keep
flipping, at the panel's rate, is the frames case's."""

# --- the decks view with empty decks (deck/ui/view.zig, deck/ui/Controller.zig, deck/ui/layout.zig
# and config.ui): until the board description generates them, these numbers are declared here
# for the check and there for the program ---
PANEL_W, PANEL_H = 800, 480
FLANK_W, ROW_H = 120, 60
VIEWS = ("decks", "browser", "settings")
GLYPH_W, GLYPH_H = 12, 16
PLAYHEAD_Y = 360
# each deck's playhead line, across its eight lanes: x from, x to (exclusive)
PLAYHEADS = ((142, 398), (402, 658))
COLORS = {"background": 0x101010, "column": 0x202020, "target": 0x303030, "shown": 0x1E88E5,
          "label": 0xE0E0E0, "playhead": 0xFFFFFF}

def read_ppm(path):
    data = open(path, "rb").read()
    fields, pos = [], 0
    while len(fields) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[pos:end])
        pos = end
    pos += 1
    if fields[0] != b"P6":
        raise AssertionError(f"{path}: not a binary PPM")
    w, h = int(fields[1]), int(fields[2])
    return w, h, memoryview(data)[pos:pos + w * h * 3]

def px(img, w, x, y):
    i = (y * w + x) * 3
    return (img[i] << 16) | (img[i + 1] << 8) | img[i + 2]

def view_problems(path):
    """What is wrong with a screen dump of the empty decks view; an empty list when nothing is."""
    w, h, img = read_ppm(path)
    if (w, h) != (PANEL_W, PANEL_H):
        return [f"panel is {w}x{h}, want {PANEL_W}x{PANEL_H}"]
    bad = []
    def want(what, x, y, colour):
        got = px(img, w, x, y)
        if got != COLORS[colour]:
            bad.append(f"{what} at ({x},{y}) is {got:06x}, want {COLORS[colour]:06x}")
    want("the centre", 260, 100, "background")
    want("the centre between the decks", 400, 200, "background")
    want("the left column", 60, 100, "column")
    want("the right column", PANEL_W - 60, 100, "column")
    for i, view in enumerate(VIEWS):
        top = PANEL_H - (len(VIEWS) - i) * ROW_H
        want(f"the {view} switch", PANEL_W - 20, top + ROW_H - 10, "shown" if view == "decks" else "target")
        # its label: label-coloured pixels inside the label's cells and nowhere else on the switch
        cells = len(view) * GLYPH_W
        inside = sum(1 for x in range(PANEL_W - FLANK_W, PANEL_W - FLANK_W + cells) for y in range(top, top + GLYPH_H)
                     if px(img, w, x, y) == COLORS["label"])
        outside = sum(1 for x in range(PANEL_W - FLANK_W, PANEL_W) for y in range(top + GLYPH_H, top + ROW_H)
                      if px(img, w, x, y) == COLORS["label"])
        if inside < 40 * len(view) // 2 or outside:
            bad.append(f"the {view} switch's label: {inside} label pixels in its cells, {outside} below them")
    for d, (x0, x1) in enumerate(PLAYHEADS):
        line = [x for x in range(x0 - 2, x1 + 2) if px(img, w, x, PLAYHEAD_Y) == COLORS["playhead"]]
        if line != list(range(x0, x1)):
            bad.append(f"deck {d}'s playhead line covers {len(line)} pixels"
                       f"{f' from {line[0]} to {line[-1]}' if line else ''}, want {x0} to {x1 - 1}")
        for y in (PLAYHEAD_Y - 1, PLAYHEAD_Y + 1):
            want(f"beside deck {d}'s playhead line", (x0 + x1) // 2, y, "background")
    return bad


def run(m):
    dump = m.path("panel.ppm")
    m.qmp.cmd("screendump", filename=dump, device="ipu1")
    bad = view_problems(dump)
    m.check("display: the 800x480 panel shows the decks view, drawn by the 3D core" + "".join("; " + b for b in bad[:8]), not bad)
