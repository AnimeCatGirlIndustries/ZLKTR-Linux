# SPDX-License-Identifier: GPL-3.0-only
"""Drawing probe: the deck's own encoder, case by case, through the kernel's driver into the
2D core's stand-in, each target read back and held against its expected pixels
(docs/components/deck/spec/display.md, The probe). Also what the driver read of the core's
identity, as a program sees it."""
import re

# The unit's GC320 as the kernel's driver reads it there: model, revision, feature words 0 to 3.
# Until the board description generates them (build.board-data) they are declared here for the check and in emulator/machine/vivante.c
# for the stand-in.
GC320 = ("320", "5007", ["e02c7eca", "c1399eff", "020fb2db", "00000000"])


def run(m):
    errors = lambda: m.qmp.cmd("qom-get", path="/machine/gpu2d", property="errors")
    before = errors()
    status, out = m.ssh("gfx-probe")
    lines = out.splitlines()
    core = next((l for l in lines if l.startswith("core ") and "(the 2D pipe)" in l), "")
    found = re.match(r"core \d+: model (\w+) revision (\w+) features((?: \w{8})+) limits", core)
    m.check(f"probe: the 2D core's identity reaches a program as the unit's ({core or 'no 2D core line'})",
            bool(found) and (found[1], found[2], found[3].split()[:4]) == GC320)
    cases = [l for l in lines if l.startswith("case ")]
    failed = [l for l in lines if l.startswith("case ") and ": pass " not in l or l.startswith("  at ") and "(to measure)" not in l]
    near = [l.strip() for l in lines if "(to measure)" in l]
    m.check(f"probe: every drawing case leaves the expected pixels ({len(cases)} cases, exit status {status}; "
            f"{len(near)} points within what is still to measure" + "".join(", " + l for l in near[:4]) + ")"
            + "".join("; " + l.strip() for l in failed[:6]),
            status == 0 and len(cases) >= 6 and not failed)
    m.check(f"probe: the stand-in refused nothing in the cases' streams ({errors() - before} errors)", errors() == before)
