# SPDX-License-Identifier: GPL-3.0-only
"""3D core: the kernel's driver is bound to the stand-in (emulator/machine/vivante.c) beside
the 2D core's, a program sees both cores with the unit's identity, and a stream that draws
nothing runs through the 3D core and signals its fence, with nothing refused; the program's
frames run on it; and the deck's 3D encoder's cases (gfx-probe --3d) draw through the stand-in's
pipeline (emulator/machine/gc3d.c) and leave the pixels the probe expects, with nothing refused."""
import re
import time

# The unit's GC2000 as the kernel's driver reads it there: model, revision, feature words 0 to 3, and the limits in the
# order the kernel's driver numbers them (streams, registers, threads, vertex cache, shader
# cores, pixel pipes, vertex output buffer, buffer size, instructions, constants). Until the
# board description generates them (build.board-data) they are declared here for the check
# and in emulator/machine/vivante.c for the stand-in.
GC2000 = ("2000", "5108", ["e0296cad", "c9799eff", "2efbf2d9", "00000000"], [8, 64, 1024, 16, 4, 2, 512, 0, 512, 168])


def run(m):
    gpu = lambda name: m.qmp.cmd("qom-get", path="/machine/gpu3d", property=name)
    m.check("3D core: the kernel's driver identifies a GC2000", "model: GC2000, revision: 5108" in m.console())
    first = {n: gpu(n) for n in ("events", "draws")}
    time.sleep(0.5)
    m.check(f"3D core: the program's frames keep finishing ({first['events']} then {gpu('events')} events) and they draw "
            f"({first['draws']} then {gpu('draws')} draws)",
            gpu("events") > first["events"] and gpu("draws") > first["draws"] > 0)
    before = {n: gpu(n) for n in ("events", "errors")}
    status, out = m.ssh("gfx-probe")
    lines = out.splitlines()
    cores = [l for l in lines if l.startswith("core ")]
    core = next((l for l in cores if "(the 3D pipe)" in l), "")
    found = re.match(r"core (\d+): model (\w+) revision (\w+) features((?: \w{8})+) limits((?: \d+)+)", core)
    other = next((l for l in cores if "(the 2D pipe)" in l), "")
    m.check(f"3D core: a program finds two cores, and the 3D core's identity and limits reach it as the unit's "
            f"({core or 'no 3D core line'}; {len(cores)} cores)",
            bool(found) and len(cores) == 2 and bool(other) and other != core
            and (found[2], found[3], found[4].split()[:4], [int(n) for n in found[5].split()][:10]) == GC2000)
    ran = next((l for l in lines if l.startswith("3D core: an empty stream")), "no line for the empty stream")
    after = {n: gpu(n) for n in ("events", "errors")}
    m.check(f"3D core: a stream that draws nothing runs and signals its fence ({ran}; exit status {status}; "
            f"{after['events'] - before['events']} events, {after['errors'] - before['errors']} errors)",
            status == 0 and found is not None and ran == f"3D core: an empty stream ran on pipe {found[1]}"
            and after["events"] > before["events"] and after["errors"] == before["errors"] == 0)

    before = {n: gpu(n) for n in ("draws", "errors")}
    status, out = m.ssh("gfx-probe --3d")
    lines = out.splitlines()
    cases = [l for l in lines if l.startswith("case ")]
    failed = [l.strip() for l in lines if "FAIL" in l]
    after = {n: gpu(n) for n in ("draws", "errors")}
    m.check(f"3D core: every case of the deck's 3D encoder draws the expected pixels ({len(cases)} cases, "
            f"exit status {status}, {after['draws'] - before['draws']} draws)" + "".join("; " + l for l in failed[:5]),
            status == 0 and len(cases) == 6 and not failed and after["draws"] > before["draws"])
    with open(m.path("gpu3d.log"), errors="replace") as f:
        refused = sorted({l.strip() for l in f if l.startswith("error ")})
    m.check(f"3D core: nothing in any stream was refused, the program's or the cases' ({after['errors']} errors)"
            + "".join("; " + r for r in refused[:6]), after["errors"] == 0)
