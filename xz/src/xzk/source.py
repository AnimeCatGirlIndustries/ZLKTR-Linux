# SPDX-License-Identifier: GPL-2.0-only
"""The machine's store of kernel commits: one bare repository beside the store of builds
(`kernel-source.git` in the build directory), each held commit under a ref of its own name
(`refs/commits/<commit>`), taken at depth 1. A worktree's checkout is made from it (the
umbrella's tools/kernel-checkout) and may be sparse and without blobs, so what needs a whole
tree reads it here: a build's source archive, a built commit's files for the emulator cases.

One writer at a time, by a lock directory beside it; the others wait. It is published, not
cache: it is removed only under the kernel-build lease."""
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from . import store

LOCK_WAIT = 600   # seconds a writer waits for another


def path():
    return Path(store.STORE).parent / 'kernel-source.git'


def git(*args, check=True):
    return subprocess.run(['git', '--git-dir', str(path()), *args], capture_output=True, text=True, check=check)


def held(commit):
    return path().is_dir() and git('rev-parse', '--verify', '-q', f'refs/commits/{commit}', check=False).returncode == 0


@contextmanager
def writing():
    lock = path().with_name(path().name + '.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise store.Refused(f'the store of kernel commits is still being written after {LOCK_WAIT} s ({lock})') from None
            time.sleep(0.2)
    try:
        yield
    finally:
        lock.rmdir()


def hold(commit, checkout):
    """Have `commit` in the store, taking it from `checkout`, else from the repository it pushes
    to, when it is not there yet: a commit need not be pushed to be built. A checkout without
    blobs can give it because the store already holds the commit it was made from."""
    if held(commit):
        return
    with writing():
        if held(commit):
            return
        if not path().is_dir():
            new = path().with_name(path().name + '.new')
            subprocess.run(['rm', '-rf', str(new)], check=True)
            subprocess.run(['git', 'init', '-q', '--bare', str(new)], check=True)
            for name in ('uploadpack.allowFilter', 'uploadpack.allowAnySHA1InWant'):
                subprocess.run(['git', '--git-dir', str(new), 'config', name, 'true'], check=True)
            os.rename(new, path())
        directory = subprocess.run(['git', '-C', str(checkout), 'rev-parse', '--absolute-git-dir'], capture_output=True, text=True)
        if directory.returncode:
            raise store.Refused(f'the store of kernel commits does not hold {commit} and {checkout} is not a checkout to take it from')
        # the checkout itself, then the published repository it pushes to (a built commit this checkout never had)
        published = subprocess.run(['git', '-C', str(checkout), 'remote', 'get-url', '--push', 'origin'], capture_output=True, text=True)
        places = [f'file://{directory.stdout.strip()}'] + ([published.stdout.strip()] if published.returncode == 0 else [])
        said = []
        for place in places:
            done = git('-c', 'protocol.file.allow=always', 'fetch', '-q', '--depth', '1', place, f'+{commit}:refs/commits/{commit}', check=False)
            if done.returncode == 0:
                return
            said.append(f'{place}: {done.stderr.strip()[-200:]}')
        raise store.Refused(f'the store of kernel commits does not hold {commit} and could not take it ({"; ".join(said)}). A checkout '
                            f'without blobs gives a commit only when the store holds the one it was made from: run the umbrella\'s '
                            f'tools/kernel-checkout')


def archive(commit, out):
    """The whole tree of a held commit as a tar file."""
    subprocess.run(['git', '--git-dir', str(path()), 'archive', '--format=tar', '-o', str(out), commit], check=True)


def show(commit, name):
    """One file of a held commit."""
    return subprocess.run(['git', '--git-dir', str(path()), 'show', f'{commit}:{name}'], capture_output=True, check=True).stdout
