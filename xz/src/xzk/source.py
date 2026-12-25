# SPDX-License-Identifier: GPL-2.0-only
"""The machine's store of kernel commits: one bare repository beside the store of builds
(`kernel-source.git` in the build directory), each held commit under a ref of its own name
(`refs/commits/<commit>`), taken at depth 1. A worktree's checkout is made from it (the
umbrella's tools/kernel-checkout) and may be sparse and without blobs, so what needs a whole
tree reads it here: a build's source archive, a built commit's files for the emulator cases.

One writer at a time, by a lock directory beside it; the others wait. It is published, not
cache: whoever removes it holds the kernel-build lease and this lock (a rule; nothing here removes it)."""
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import store

LOCK_WAIT = 600   # seconds a writer waits for another
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')


def path():
    return Path(store.STORE).parent / 'kernel-source.git'


def git(*args, check=True):
    return subprocess.run(['git', '--git-dir', str(path()), *args], capture_output=True, text=True, check=check)


def held(commit):
    return path().is_dir() and git('rev-parse', '--verify', '-q', f'refs/commits/{commit}', check=False).returncode == 0


def alive(process):
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextmanager
def writing():
    """The store's one writer. The lock directory names its holder's process (the umbrella's
    tools/kernel-checkout takes the same lock): a holder that is gone is reported with the
    remedy at once, a live one waited for."""
    lock = path().with_name(path().name + '.lock')
    if not lock.parent.is_dir():
        raise store.Refused(f'the build directory {lock.parent} does not exist: name it with ZLKTR_BUILD_DIR (tools/env does)')
    deadline, told = time.monotonic() + LOCK_WAIT, False
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            try:
                holder = int((lock / 'pid').read_text())
            except (OSError, ValueError):
                holder = None
            if holder is not None and not alive(holder):
                raise store.Refused(f'the lock of the store of kernel commits, {lock}, was left by process {holder}, which is gone. '
                                    f"Check no kernel-checkout, xzk build or git fetch into the store is running, then: rm -r '{lock}'") from None
            if time.monotonic() >= deadline:
                raise store.Refused(f'the store of kernel commits is still being written after {LOCK_WAIT} s'
                                    f'{f" by process {holder}" if holder else ""}. If nothing is writing it: rm -r \'{lock}\'') from None
            if not told:
                print(f'xzk: waiting for the writer of the store of kernel commits{f" (process {holder})" if holder else ""}', file=sys.stderr)
                told = True
            time.sleep(0.2)
    try:
        (lock / 'pid').write_text(f'{os.getpid()}\n')
        yield
    finally:
        (lock / 'pid').unlink(missing_ok=True)
        try:
            lock.rmdir()
        except FileNotFoundError:
            print(f'xzk: {lock} was removed while this process held it', file=sys.stderr)


def hold(commit, checkout):
    """Have `commit` (a whole id) in the store, taking it from `checkout`, else from the
    repository it pushes to, when it is not there yet: a commit need not be pushed to be built.
    A checkout without blobs can give it because the store already holds the commit it was
    made from; when it cannot, git refuses the transfer and nothing is kept."""
    if not COMMIT.fullmatch(commit):
        raise store.Refused(f'{commit} is not a whole commit id')
    if held(commit):
        return
    with writing():
        if held(commit):
            return
        if path().exists() and git('rev-parse', '--is-bare-repository', check=False).stdout.strip() != 'true':
            raise store.Refused(f'{path()} is there and is not the store of kernel commits: look at it, then remove it')
        if not path().exists():
            new = path().with_name(path().name + '.new')
            shutil.rmtree(new, ignore_errors=True)
            made = [subprocess.run(['git', 'init', '-q', '--bare', str(new)], capture_output=True, text=True)]
            for name in ('uploadpack.allowFilter', 'uploadpack.allowAnySHA1InWant'):
                made.append(subprocess.run(['git', '--git-dir', str(new), 'config', name, 'true'], capture_output=True, text=True))
            if any(step.returncode for step in made):
                raise store.Refused(f'the store of kernel commits could not be made at {path()}: '
                                    f'{" ".join(step.stderr.strip() for step in made)[-300:]}')
            os.rename(new, path())
        directory = subprocess.run(['git', '-C', str(checkout), 'rev-parse', '--absolute-git-dir'], capture_output=True, text=True)
        if directory.returncode:
            raise store.Refused(f'the store of kernel commits does not hold {commit} and {checkout} is not a checkout to take it from')
        # the checkout itself, then the published repository it pushes to (a built commit this checkout never had)
        published = subprocess.run(['git', '-C', str(checkout), 'remote', 'get-url', '--push', 'origin'], capture_output=True, text=True)
        places = [directory.stdout.strip()] + ([published.stdout.strip()] if published.returncode == 0 else [])
        said = []
        for place in places:
            done = git('fetch', '-q', '--depth', '1', place, f'+{commit}:refs/commits/{commit}', check=False)
            if done.returncode == 0:
                return
            said.append(f'{place}: {done.stderr.strip()[-400:]}')
        raise store.Refused(f'the store of kernel commits does not hold {commit} and could not take it ({"; ".join(said)}). A checkout '
                            f'without blobs gives a commit only when the store holds the commit it was made from; if that one is '
                            f'gone from the store, push the commit and build again')


def archive(commit, out):
    """The whole tree of a held commit as a tar file."""
    done = git('archive', '--format=tar', '-o', str(out), commit, check=False)
    if done.returncode:
        raise store.Refused(f'no archive of {commit} from the store of kernel commits: {done.stderr.strip()[-300:]}')


def show(commit, name):
    """One file of a held commit."""
    done = subprocess.run(['git', '--git-dir', str(path()), 'show', f'{commit}:{name}'], capture_output=True)
    if done.returncode:
        raise store.Refused(f'{name} of {commit} is not in the store of kernel commits: {done.stderr.decode(errors="replace").strip()[-300:]}')
    return done.stdout
