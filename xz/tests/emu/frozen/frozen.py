# SPDX-License-Identifier: GPL-3.0-only
"""What the frozen check reads that is not its own code, and where (README.md here).

- The kernel under test: a key of the kernel store, each variant's directory as `xzk path KEY
  VARIANT` gives it after the consumer's checks (`use_kernel`, then `kernel_file`).
- xzii's frozen builds and the facts the cases read beside them: the frozen store (STORE),
  copied once out of xzii at its freeze, every file's SHA-256 in its manifest.json; `verify`
  checks them all before a machine starts, and `path` names one.
- What a run makes for itself (run directories, the stick images, the host's nandpack): CACHE,
  under xz/.cache/, which git ignores.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# this repository's checkout: frozen -> emu -> tests -> xz -> the checkout
REPO = HERE.parents[3]
STORE = Path(os.environ.get("XZ_FROZEN_STORE", "/Volumes/PMD/build/frozen-xzii/bfd982e7"))
CACHE = HERE.parents[2] / ".cache" / "frozen"
# The variants a run reads: utility (the deck's machine), recovery (the recovery case's), release
# (the bound case reads its drivers.json)
VARIANTS = ("utility", "recovery", "release")
KERNEL = {}


def path(rel):
    """A file of the frozen store, by its path in the manifest."""
    return str(STORE / rel)


def verify():
    """Every file the manifest names is in the store with its SHA-256: a list of what is not."""
    try:
        with open(STORE / "manifest.json") as f:
            files = json.load(f)["files"]
    except (OSError, ValueError, KeyError) as e:
        return [f"no readable manifest in {STORE}: {e}"]
    wrong = []
    for rel, want in files.items():
        try:
            with open(STORE / rel, "rb") as f:
                got = hashlib.file_digest(f, "sha256").hexdigest()
        except OSError:
            wrong.append(f"{rel}: missing")
            continue
        if got != want["sha256"]:
            wrong.append(f"{rel}: sha256 {got}, the manifest says {want['sha256']}")
    return wrong


def xzk():
    """The kernel store's command, from this environment (uv run --project xz)."""
    beside = Path(sys.executable).parent / "xzk"
    return str(beside) if beside.exists() else shutil.which("xzk") or "xzk"


def use_kernel(key):
    """Take each variant's directory from the kernel store; None when every one passed the
    store's checks, else what xzk said."""
    for variant in VARIANTS:
        done = subprocess.run([xzk(), "path", key, variant], capture_output=True, text=True)
        if done.returncode:
            return f"xzk path {key} {variant}: {done.stderr.strip() or 'exit ' + str(done.returncode)}"
        KERNEL[variant] = Path(done.stdout.strip())
    return None


def kernel_file(variant, name):
    return str(KERNEL[variant] / name)
