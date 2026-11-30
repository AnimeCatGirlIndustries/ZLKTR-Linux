# SPDX-License-Identifier: GPL-3.0-only
"""The emulator check's cases. Each is a module with a docstring that says what it asserts and
a `run(m)` that asserts it on a booted machine (lib.Machine) and leaves the machine as it found
it, so any case runs alone and in any order. CASES is the table the runner walks; a new case is
a new file here and its name in the table."""
import importlib

CASES = [
    "startup",
    "identity",
    "devices",
    "bound",
    "fuses",
    "leds",
    "display",
    "gpu2d",
    "gpu3d",
    "gfx_probe",
    "power",
    "probing",
    "dma",
    "nand",
    "nand_ecc",
    "audio",
    "frames",
    "ring_probe",
    "timers",
    "program_input",
    "touch",
    "program_output",
    "panel_probe",
    "program_args",
    "program_stop",
    "start_stop",
    "clock_stopped",
    "outputs",
    "deck_down",
    "wire",
    "link_missing",
    "link_receive",
    "link_send",
    "link_sequence",
    # before the cases that unmount a stick by hand under the program
    "lanes",
    "stick",
    "disk",
    "grid",
    "flac",
    "timing",
    "net_probe",
    "midi_clock",
    "abl_link",
    "config",
    # it lets the watchdog reset the machine, and resets it again
    "watchdog",
    # it switches the machine off and on again
    "power_switch",
    # last: it cuts the machine's power, and leaves the NAND models' counters moved
    "nand_faults",
]



def load(name):
    return importlib.import_module(f"{__name__}.{name}")
