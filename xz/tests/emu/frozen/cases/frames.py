# SPDX-License-Identifier: GPL-3.0-only
"""Frames: the display is the panel's, through the kernel's own IPU driver, whose end of frame
the machine raises every 16.24 ms of the guest's time: the mode in use is the panel's, and over
about a second the program shows a new frame on at least nine refreshes in ten, with no flip
late. How long each part of a draw took over that second is reported: the stats file's
window maximum, the longest since the stats were last read, so a long flip earlier in the
program's life (a case that stopped it) is not counted here. Frame-perfect, every refresh, is asserted
on the unit, where the GPU is the GPU and not a model in the emulator's main loop."""
import time

PANEL_FRAME_US = 16240


def run(m):
    f0 = m.stats(); time.sleep(1); f1 = m.stats()
    n = lambda d, k: int(d.get("display." + k, -1))
    took = float(f1["uptime"]) - float(f0["uptime"])
    presented = n(f1, "presented") - n(f0, "presented")
    refreshes = took * 1e6 / PANEL_FRAME_US if took > 0 else 0
    parts = ", ".join(f"{k} {n(f1, k + '_us_avg')}/{n(f1, k + '_us_window_max')}" for k in ("draw", "list", "encode", "submit", "commit", "flip"))
    m.check(f"frames: the mode is the panel's ({n(f1, 'frame_us')} us a frame, want {PANEL_FRAME_US} within 1%)",
            abs(n(f1, "frame_us") - PANEL_FRAME_US) * 100 <= PANEL_FRAME_US)
    m.check(f"frames: {presented} presented in {took:.2f} s of the guest's time ({presented / took if took > 0 else 0:.1f} a second, "
            f"{refreshes:.0f} refreshes): a new frame on at least nine in ten, none late "
            f"(late {n(f0, 'late')} then {n(f1, 'late')}; {n(f1, 'repeated') - n(f0, 'repeated')} refreshes repeated; "
            f"us average/longest: {parts})",
            presented >= 0.9 * refreshes and n(f1, "late") == n(f0, "late"))
