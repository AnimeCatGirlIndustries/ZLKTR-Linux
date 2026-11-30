# SPDX-License-Identifier: GPL-3.0-only
"""xzii-services' command, `xs`, and the emulator's lease as a reader sees it: who holds it.
The lease is taken, and queued for, by the machine itself (the emulator
project's `xz-emu` starts every machine under `xs lease run emulator`, with --wait and --sole as
given); nothing here takes, holds or waits for a lease."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]   # this repository's checkout
RESOURCE = "emulator"
# Where the services checkout is, when it is not the directory beside the main checkout.
SERVICES_VARIABLE = "XZII_SERVICES"


def services():
    """The xzii-services checkout: named by the environment, else `xzii-services` beside the
    main checkout (the parent of git's common directory, so every worktree finds the same)."""
    named = os.environ.get(SERVICES_VARIABLE)
    if named:
        return Path(named)
    common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True, check=True).stdout.strip()
    return Path(common).parent.parent / "xzii-services"


def xs():
    """The services' command, called directly (never through `uv run`)."""
    path = services() / ".venv" / "bin" / "xs"
    if not path.exists():
        sys.exit(f"no xzii-services command at {path} (set {SERVICES_VARIABLE} to its checkout, or see its README to install it)")
    return path


def holders():
    """The emulator lease's holders now: a note each (pid, holder, purpose, checkout, started,
    slot); the lease has two places, first come, first served, and a start with --sole takes both."""
    out = subprocess.run([str(xs()), "lease", "status", RESOURCE, "--json"], capture_output=True, text=True, check=True).stdout
    return json.loads(out)[RESOURCE]["holders"]


def held_by(pid):
    """Whether the process `pid` holds a place of the emulator's lease now."""
    return any(who.get("pid") == pid for who in holders())


def describe(who):
    since = time.strftime("%H:%M:%S", time.localtime(who["started"])) if "started" in who else "?"
    name = f"{who['holder']}, " if who.get("holder") else ""
    return f"{name}pid {who.get('pid', '?')}, for {who.get('purpose', '?')}, from {who.get('checkout', '?')}, since {since}"
