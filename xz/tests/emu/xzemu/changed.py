# SPDX-License-Identifier: GPL-2.0-only
"""The cases a change needs, from the files it changed (`xzemu KEY --changed BASE`; the contract
is the notes' "Targeted runs"). A file is in a row, in NONE or in EVERY; one that is in none of
them runs every case, and `check` fails for it, so a new file is a decision.

    python -m xzemu.changed < FILES      the check, for CI: every file our tree changes is placed"""
import dis
import subprocess
import sys

from . import cases as table

# path prefix -> the groups or single cases that exercise it. The longest prefix that fits counts.
ROWS = (
    ("drivers/misc/mculink/", ("link", "power", "probing", "drivers")),
    ("drivers/spi/", ("link", "power")),
    ("drivers/dma/", ("sound", "link", "nand")),
    ("drivers/mtd/", ("nand",)),
    ("drivers/gpu/", ("display", "backlight")),
    ("include/video/imx-ipu-v3.h", ("display", "backlight")),
    ("drivers/video/backlight/", ("backlight",)),
    ("drivers/pwm/", ("backlight",)),
    ("sound/", ("sound", "usb.midi-host")),
    ("drivers/usb/", ("usb",)),
    ("drivers/hid/", ("usb",)),
    ("drivers/input/", ("touch", "usb", "power.switch-key")),
    ("drivers/regulator/", ("pmic", "pd")),
    ("drivers/pinctrl/", ("pads", "gpio", "link")),
    ("drivers/gpio/", ("pads", "gpio", "link")),
    ("drivers/leds/", ("leds",)),
    ("drivers/thermal/", ("thermal",)),
    ("drivers/nvmem/", ("fuses", "thermal")),
    ("drivers/net/", ("net",)),
    ("drivers/watchdog/", ("wdt", "panic")),
    ("drivers/power/reset/", ("wdt", "panic", "power", "ramoops")),
    ("fs/pstore/", ("panic", "ramoops")),
)
# no machine: the host's tests and lint have these, or nothing does
NONE = ("xz/.gitignore", "xz/docs/", "xz/src/", "xz/tests/", "xz/README.md", "xz/pyproject.toml", "xz/uv.lock", ".github/", ".gitignore", "AGENTS.md", "CLAUDE.md", "README.md")
# reaches further than its name says
EVERY = ("arch/", "kernel/", "drivers/clk/", "drivers/misc/Kconfig", "drivers/misc/Makefile", "xz/tests/emu/", "xz/build.sh",
         "xz/kbuild.Dockerfile", "xz/drivers.py", "xz/pads.py")
# groups no row names: they show the whole build, or the harness, and run with every case
WHOLE_SET_ONLY = ("boot", "config", "irq", "machine", "timers")
CASE_FILES = "xz/tests/emu/xzemu/cases/"


def files(repo, base):
    """What changed since the commit this branch left `base` at: committed or not, both names of
    a move, and files git does not know yet."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)

    if git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").returncode != 0:
        raise ValueError(f"{base} is no commit of this checkout")
    fork = git("merge-base", base, "HEAD")
    if fork.returncode != 0:
        raise ValueError(f"where this branch left {base} cannot be told: the checkout's history is cut above it")
    listed = []
    for args in (("diff", "--name-only", "--no-renames", "-z", fork.stdout.strip()), ("ls-files", "--others", "--exclude-standard", "-z", "--full-name", ":/")):
        out = git(*args)
        if out.returncode != 0:
            raise ValueError(f"git {args[0]}: {out.stderr.strip()}")
        listed += out.stdout.split("\0")
    return sorted({f for f in listed if f})


def of_module(name):
    """The cases of a file of cases, and of those that use what it defines."""
    prefix = f"{table.__name__}."
    modules = {m for m in sys.modules if m.startswith(prefix)}
    if prefix + name not in modules:
        return None
    reached = {prefix + name}
    while True:
        more = {m for m in modules - reached if any(getattr(v, "__module__", None) in reached for v in vars(sys.modules[m]).values())}
        if not more:
            short = {m[len(prefix):] for m in reached}
            return [n for n, c in table.CASES.items() if c.fn.__module__ in reached or short & imported(c.fn)]
        reached |= more


def imported(fn):
    """What a function imports when it runs."""
    return {i.argval for i in dis.get_instructions(fn) if i.opname in ("IMPORT_NAME", "IMPORT_FROM")}


def fits(prefix, file):
    return file.startswith(prefix) if prefix.endswith("/") else file == prefix


def place(file):
    """(the groups or cases `file` asks for, or None for every case; why)."""
    if file.startswith(CASE_FILES) and file.endswith(".py"):
        found = of_module(file[len(CASE_FILES):-3])
        if found is not None:
            return found, "the cases it holds, and those that use it"
    rows = [(p, wanted) for p, wanted in ROWS if fits(p, file)]
    rows += [(p, ()) for p in NONE if fits(p, file)] + [(p, None) for p in EVERY if fits(p, file)]
    if not rows:
        return None, "no row names it"
    prefix, wanted = max(rows, key=lambda row: len(row[0]))
    return wanted, prefix


def cases(changed):
    """(the cases the changed files need, in the order they run; a line a file saying why)."""
    picked, why = set(), []
    for file in changed:
        wanted, reason = place(file)
        if wanted is None:
            picked |= set(table.CASES)
            why.append(f"{file}: every case ({reason})")
        else:
            picked |= {n for n in table.CASES for w in wanted if n == w or n.startswith(w + ".")}
            why.append(f"{file}: {' '.join(wanted) if len(wanted) < 6 else f'{len(wanted)} cases'} ({reason})" if wanted else f"{file}: no machine ({reason})")
    return [n for n in table.CASES if n in picked], why


def unplaced(listed):
    return [f for f in listed if place(f) == (None, "no row names it")]


def main():
    listed = [line.strip() for line in sys.stdin if line.strip()]
    missing = unplaced(listed)
    for file in missing:
        print(f"{file}: name the cases it needs in xzemu/changed.py (ROWS), or say it needs none or every one (NONE, EVERY)")
    print(f"{len(listed)} files, {len(missing)} not placed")
    return 1 if missing or not listed else 0


if __name__ == "__main__":
    sys.exit(main())
