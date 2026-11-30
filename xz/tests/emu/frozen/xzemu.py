# SPDX-License-Identifier: GPL-3.0-only
"""The emulated machine, by its command: `xz-emu`, in the emulator project (the checkout beside
the main checkout, `xz-emu`, or XZ_EMU). This file only makes its command lines; the machine,
the launcher and the lease are the emulator project's (its README.md says what each verb takes
and what a run directory holds). A command line here is the command itself, which becomes QEMU
with the same process id: the process a caller starts is the machine."""
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[4]   # this repository's checkout


def project():
    """The emulator project's checkout: XZ_EMU, else `xz-emu` beside the main checkout."""
    named = os.environ.get("XZ_EMU")
    if named:
        return Path(named)
    common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True, check=True).stdout.strip()
    return Path(common).parent.parent / "xz-emu"


def command():
    """`xz-emu`, called directly (its environment's script), so the process started is the machine."""
    path = project() / ".venv" / "bin" / "xz-emu"
    if not path.exists():
        sys.exit(f"no emulator command at {path}: `uv sync` in the emulator project ({project()}), or set XZ_EMU")
    return [str(path)]


def qemu():
    return project() / "build" / "qemu" / "qemu-system-arm"


def build_hash():
    """The QEMU build a machine starts on, by the first 12 digits of its SHA-256, for the start
    line of a check: the emulator project replaces its build in place."""
    return "qemu " + hashlib.sha256(qemu().read_bytes()).hexdigest()[:12]


def require_build():
    """Stop with one line when the emulator project has no QEMU build."""
    if not qemu().exists():
        sys.exit(f"the emulator project has no QEMU build at {qemu()}: `xz-emu build` there")


def free_port():
    """A TCP port nothing on this host is listening on, so concurrent machines never meet."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _lease(wait, sole):
    return (["--wait", str(wait)] if wait else []) + (["--sole"] if sole else [])


def direct(run, port, kernel, dtb, initrd, nand, gpu_logs=False, wait=0, sole=False):
    """A kernel, its tree and its root placed by QEMU on the deck's machine, files in `run`. The
    machine's display is the deck's own, the IPU's channel 23 scanned out (QMP screendump of
    device "ipu1"), and it has no other."""
    return command() + ["direct", "--run", str(run), "--kernel", str(kernel), "--dtb", str(dtb), "--initrd", str(initrd),
                        "--nand", str(nand), "--ssh-port", str(port)] + (["--gpu-logs"] if gpu_logs else []) + _lease(wait, sole)


def boot(run, rom, nand, wait=0, sole=False):
    """The machine from its boot ROM, files in `run`."""
    return command() + ["boot", "--run", str(run), "--rom", str(rom), "--nand", str(nand)] + _lease(wait, sole)

