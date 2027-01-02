# SPDX-License-Identifier: GPL-2.0-only
"""The cases a change needs, from the files it changed (`xzemu KEY --changed BASE`; the contract
is the notes' "Targeted runs"). A file is in a row, in NONE or in EVERY; one that is in none of
them runs every case, and `check` fails for it, so a new file is a decision.

    python -m xzemu.changed < FILES      the check, for CI: every file our tree changes is placed"""
import ast
import subprocess
import sys
from pathlib import Path

from . import cases as table

# what uses a GPIO line: the ready and request lines, the LEDs, the backlight's enable, the touch
LINES = ("link", "power", "leds", "backlight", "touch")
# path prefix -> the groups or single cases that exercise it. The longest prefix that fits counts.
ROWS = (
    ("drivers/misc/mculink/", ("link", "power", "probing", "drivers")),
    ("drivers/spi/", ("link", "power")),
    ("drivers/dma/", ("sound", "link", "nand")),
    ("drivers/mtd/", ("nand",)),
    ("drivers/gpu/", ("display", "backlight", "pd")),
    ("include/video/imx-ipu-v3.h", ("display", "backlight")),
    ("drivers/video/backlight/", ("backlight",)),
    ("drivers/pwm/", ("backlight",)),
    ("sound/", ("sound", "usb.midi-host")),
    ("include/sound/", ("sound", "usb.midi-host")),
    ("drivers/usb/", ("usb", "kexec")),
    ("drivers/hid/", ("usb",)),
    ("drivers/input/", ("touch", "usb", "power.switch-key")),
    ("drivers/regulator/", ("pmic", "pd")),
    ("drivers/pinctrl/", ("pads", "gpio", *LINES)),
    ("drivers/gpio/", ("pads", "gpio", *LINES)),
    ("drivers/leds/", ("leds",)),
    ("drivers/thermal/", ("thermal",)),
    ("drivers/nvmem/", ("fuses", "thermal")),
    ("drivers/net/", ("net",)),
    ("drivers/watchdog/", ("wdt", "panic", "power.mute-warm", "ramoops")),  # the restart is its too
    ("drivers/power/reset/", ("wdt", "panic", "power", "ramoops")),
    ("fs/pstore/", ("panic", "ramoops")),
)
# files whose own work no case shows, whatever their row runs, and why
UNCOVERED = {
    "drivers/power/reset/syscon-poweroff.c": "the power controller cuts the supply, so the machine goes off without it",
    "drivers/power/reset/reboot-mode.c": "only the recovery tree has it, and no case restarts into a mode",
    "drivers/power/reset/syscon-reboot-mode.c": "only the recovery tree has it, and no case restarts into a mode",
}
# no machine: the host's tests and lint have these, or nothing does
NONE = ("xz/.gitignore", "xz/docs/", "xz/src/", "xz/tests/", "xz/README.md", "xz/pyproject.toml", "xz/uv.lock", ".github/", ".gitignore", "AGENTS.md", "CLAUDE.md", "README.md")
# reaches further than its name says
EVERY = ("arch/", "kernel/", "drivers/clk/", "drivers/misc/Kconfig", "drivers/misc/Makefile", "xz/tests/emu/", "xz/build.sh",
         "xz/kbuild.Dockerfile", "xz/drivers.py", "xz/pads.py")
# beside any row's: a warning, a device left unbound or a thread out of place can come of any driver
EVERY_DRIVER = ("boot.log-clean", "drivers.bound", "irq.threads-placed")
# groups nothing above names: they show the whole build, or the harness, and run with every case
WHOLE_SET_ONLY = ("config", "machine", "timers")
CASE_FILES = "xz/tests/emu/xzemu/cases/"


def files(repo, base):
    """What changed since the commit this branch left `base` at: committed or not (and a commit's
    change the working tree has taken back: a kernel is built from the commit), both names of a
    move, and files git does not know yet."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)

    if git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").returncode != 0:
        raise ValueError(f"{base} is no commit of this checkout")
    fork = git("merge-base", base, "HEAD")
    if fork.returncode != 0:
        raise ValueError(f"where this branch left {base} cannot be told: the checkout's history is cut above it")
    listed = []
    diff = ("diff", "--name-only", "--no-renames", "-z", fork.stdout.strip())
    for args in (diff, (*diff, "HEAD"), ("ls-files", "--others", "--exclude-standard", "-z", "--full-name", ":/")):
        out = git(*args)
        if out.returncode != 0:
            raise ValueError(f"git {args[0]}: {out.stderr.strip()}")
        listed += out.stdout.split("\0")
    return sorted({f for f in listed if f})


def of_module(name):
    """The cases of a file of cases, and of those that import from it: a file's all, but one that
    only a case imports from while it runs gives that case alone."""
    here = Path(table.__file__).parent
    modules = {path.stem: ast.parse(path.read_text()) for path in here.glob("*.py") if path.stem != "__init__"}
    if name not in modules:
        return None
    prefix = f"{table.__name__}."
    lazy = {(c.fn.__module__[len(prefix):], c.fn.__name__): n for n, c in table.CASES.items()}
    users, single = {m: set() for m in modules}, {m: set() for m in modules}
    for m, parsed in modules.items():
        for top in parsed.body:
            for used in siblings(top) & set(modules):
                if (m, getattr(top, "name", None)) in lazy:
                    single[used].add(lazy[m, top.name])
                else:
                    users[used].add(m)
    reached, more = set(), {name}
    while more:
        reached |= more
        more = {u for m in more for u in users[m]} - reached
    return [n for n, c in table.CASES.items() if c.fn.__module__[len(prefix):] in reached or any(n in single[m] for m in reached)]


def siblings(part):
    """The files of cases a part of one imports from: `from .links import x`, `from . import links`."""
    return {name for node in ast.walk(part) if isinstance(node, ast.ImportFrom) and node.level == 1
            for name in ([node.module] if node.module else [a.name for a in node.names])}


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
    """(the cases the changed files need, in the order they run; why, a line a file)."""
    picked, why, beside = set(), [], False
    for file in changed:
        wanted, reason = place(file)
        if wanted is None:
            picked |= set(table.CASES)
            why.append(f"{file}: every case ({reason})")
        else:
            picked |= {n for n in table.CASES for w in wanted if n == w or n.startswith(w + ".")}
            if any(fits(p, file) for p, _ in ROWS):
                beside = True
            why.append(f"{file}: {' '.join(wanted) if len(wanted) < 6 else f'{len(wanted)} cases'} ({reason})" if wanted else f"{file}: no machine ({reason})")
        if file in UNCOVERED:
            why.append(f"{file}: NOT COVERED by any case: {UNCOVERED[file]}")
    if beside:
        picked |= set(EVERY_DRIVER)
        why.append(f"beside every driver's change: {' '.join(EVERY_DRIVER)}")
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
