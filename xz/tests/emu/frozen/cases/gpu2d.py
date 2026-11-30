# SPDX-License-Identifier: GPL-3.0-only
"""2D core: the kernel's driver is bound to the stand-in (emulator/machine/vivante.c) and it
refused nothing it was sent. The program draws on the 3D core; the 2D core's streams are the
drawing probe's (gfx_probe case)."""


def run(m):
    gpu = lambda name: m.qmp.cmd("qom-get", path="/machine/gpu2d", property=name)
    m.check("2D core: the kernel's driver identifies a GC320", "model: GC320, revision: 5007" in m.console())
    with open(m.path("gpu2d.log"), errors="replace") as f:
        refused = sorted({l.strip() for l in f if l.startswith("error ")})
    m.check(f"2D core: nothing in any stream was refused ({gpu('errors')} errors)" + "".join("; " + r for r in refused[:6]),
            gpu("errors") == 0)
