# SPDX-License-Identifier: GPL-3.0-only
"""Where an emulator run keeps its files: one directory under the checkout's .tmp/runs/, removed
when the run ends (docs/components/build/spec/README.md, "Run directories").

A run's files are large (the NAND chip's cells alone are 264 MB), so they are never put in the
system's temporary directory. Its Unix sockets need a path under 104 bytes, which a checkout's
path can exceed, so each directory is reached through a short symbolic link in /tmp: the link
holds nothing."""
import os
import shutil
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Under the checkout: scratch belongs on its volume (docs/components/build/spec/README.md).
RUNS = Path(".tmp") / "runs"
# Where the short links are made.
LINKS = Path("/tmp")
PREFIX = "xdj-xz."
LINK_PREFIX = "xz."
# A file at least this long is not kept from a failed run, unless it is a log: the images go, and
# every log stays whatever its length (a whole check's console is several megabytes, and it is
# what a failure is read from).
LARGE_BYTES = 1 << 20
LOGS = (".log", ".stderr")
# How long a failed run's logs stay before a later run removes them.
FAILED_SECONDS = 2 * 24 * 3600


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def note(directory, name):
    try:
        return (directory / name).read_text().strip()
    except OSError:
        return ""


def remove(directory):
    """A run directory and the link that led to it."""
    link = note(directory, "link")
    if link and os.path.islink(link) and Path(os.path.realpath(link)) == directory.resolve():
        os.unlink(link)
    shutil.rmtree(directory, ignore_errors=True)


def sweep(runs, now=None):
    """Remove what earlier runs of this checkout left: a directory whose owner is no longer
    running, unless it is a failed run's logs still within their time. Returns what went."""
    now = time.time() if now is None else now
    gone = []
    for directory in sorted(runs.glob(PREFIX + "*")):
        owner = note(directory, "owner")
        if owner.isdigit() and alive(int(owner)):
            continue
        failed = directory / "failed"
        if failed.exists() and now - failed.stat().st_mtime < FAILED_SECONDS:
            continue
        remove(directory)
        gone.append(directory)
    return gone


class RunDir:
    """One run's directory. `path` is the short way to it, for everything that is given a path;
    `real` is where it is. End it with close(ok), or keep(pid) to leave it to a machine that
    stays running."""

    def __init__(self, root=ROOT, links=LINKS):
        runs = Path(root) / RUNS
        runs.mkdir(parents=True, exist_ok=True)
        self.swept = sweep(runs)
        self.real = Path(tempfile.mkdtemp(prefix=PREFIX, dir=runs))
        suffix = self.real.name[len(PREFIX):]
        for attempt in range(100):
            self.path = Path(links) / f"{LINK_PREFIX}{suffix}{attempt or ''}"
            try:
                os.symlink(self.real, self.path)
                break
            except FileExistsError:
                continue
        else:
            raise RuntimeError(f"no free link name under {links}")
        (self.real / "owner").write_text(f"{os.getpid()}\n")
        (self.real / "link").write_text(f"{self.path}\n")

    def keep(self, pid):
        """Leave the directory to the process `pid` (a machine left running); the next run of
        this checkout removes it once that process has gone. Returns where it is."""
        (self.real / "owner").write_text(f"{pid}\n")
        return self.real

    def close(self, ok):
        """The run has ended. A run that passed leaves nothing; one that failed leaves its logs,
        whatever their length, and no other file of LARGE_BYTES or more, for FAILED_SECONDS.
        Returns the directory left, or None."""
        if ok:
            remove(self.real)
            return None
        for entry in self.real.rglob("*"):
            if entry.is_file() and not entry.is_symlink() and not entry.name.endswith(LOGS) \
                    and entry.stat().st_size >= LARGE_BYTES:
                entry.unlink()
        if os.path.islink(self.path):
            os.unlink(self.path)
        (self.real / "owner").unlink(missing_ok=True)  # the run is over: nothing owns the logs
        (self.real / "failed").write_text("")
        return self.real
