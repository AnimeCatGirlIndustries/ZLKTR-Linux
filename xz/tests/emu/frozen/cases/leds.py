# SPDX-License-Identifier: GPL-3.0-only
"""Panel LEDs: every LED the device tree the machine boots names exists, starts off, and lighting
it drives its GPIO line high."""
import os, re
from tests.e2e.emulator.lib import ROOT
from tools.build.dtb import nodes

# the tree the machine boots, from the kernel build (the deck's tree with the emulator's changes)
TREE = os.path.join(ROOT, "build", "kernel", "utility", "imx6q-xdj-xz-emu.dtb")


def led_labels(dtb):
    """The labels of the LEDs under every gpio-leds node, in the tree's order."""
    found = nodes(dtb)
    parents = [path for path, props in found if b"gpio-leds\0" in props.get("compatible", b"")]
    return [props["label"].rstrip(b"\0").decode() for path, props in found
            if "label" in props and any(path.startswith(parent + "/") for parent in parents)]


def run(m):
    with open(TREE, "rb") as f:
        labels = led_labels(f.read())
    _, out = m.ssh("for l in /sys/class/leds/*; do echo ${l##*/} $(cat $l/brightness); done")
    have = dict(l.split() for l in out.splitlines() if len(l.split()) == 2)
    missing = [l for l in labels if l not in have]
    m.check(f"leds: all {len(labels)} of the tree's LEDs exist" + "".join("; no " + l for l in missing[:4]), labels and not missing)
    m.check("leds: all start off", all(have.get(l) == "0" for l in labels))
    # light each, read its line back from the kernel's view of the GPIO, and put it out again
    _, out = m.ssh("for l in %s; do echo 1 > /sys/class/leds/$l/brightness; done; cat /sys/kernel/debug/gpio; "
                   "for l in %s; do echo 0 > /sys/class/leds/$l/brightness; done" % (" ".join(labels), " ".join(labels)))
    lit = [l for l in labels if re.search(r"\|%s\s*\)\s+out\s+hi" % re.escape(l), out)]
    m.check(f"leds: lighting each drives its line high ({len(lit)} of {len(labels)})", len(lit) == len(labels))
