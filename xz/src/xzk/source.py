# SPDX-License-Identifier: GPL-2.0-only
"""The machine's store of kernel commits: one bare repository beside the store of builds
(`kernel-source.git` in the build directory), each held commit under a ref of its own name
(`refs/commits/<commit>`), taken at depth 1. A worktree's checkout is made from it (the
umbrella's tools/kernel-checkout), sparse and borrowing its objects, so what needs a whole
tree reads it here: a build's source archive, a built commit's files for the emulator cases.

One writer at a time, by a lock directory beside it; the others wait. It is published, not
cache, and the checkouts' objects are in it: it is not removed while one stands, and whoever
then removes it holds this lock, with no build running (a rule; nothing here removes it)."""
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from contextlib import contextmanager

from . import store

LOCK_WAIT = 600   # seconds a writer waits for another
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')


def path():
    return store.kernel().parent / 'kernel-source.git'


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
        raise store.Refused(f'the build directory {lock.parent} does not exist: name the machine\'s (git config zlktr.build in the umbrella)')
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
    A checkout that borrows the store's objects can give it while the store holds the commit it
    was made from; when it cannot, git refuses the transfer and nothing is kept."""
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
            # checkouts borrow its objects, and it cannot know which: none is ever pruned
            made.append(subprocess.run(['git', '--git-dir', str(new), 'config', 'gc.pruneExpire', 'never'], capture_output=True, text=True))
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
                            f'made from the store gives a commit only while the store holds the commit it was made from; if that one is '
                            f'gone from the store, push the commit and build again')


def archive(commit, out):
    """The whole tree of a held commit as a tar file."""
    done = git('archive', '--format=tar', '-o', str(out), commit, check=False)
    if done.returncode:
        raise store.Refused(f'no archive of {commit} from the store of kernel commits: {done.stderr.strip()[-300:]}')


PART_MOST = 2000        # changed files a part archive names on git's command line; past it the whole archive is quicker to trust
PART_BYTES = 200_000    # and their names' bytes there, well under what one command line takes
KEPT = 'refs/xzk/kept-'  # and the number of the kept directories


def part(base, commit, out, most=PART_MOST):
    """What differs between two held commits as a tar file: the files commit has new or
    changed. Returns the names it no longer has; None when no part can be made (base is not
    held, or too much changed), and the whole archive is the one to use."""
    if not (COMMIT.fullmatch(base) and held(base)):
        return None
    # git archive leaves out or rewrites files by these attributes, which a difference of two trees knows nothing of
    # (in either commit: a file one of them left out or rewrote is not as its tree has it)
    for tree in (base, commit):
        if git('grep', '-q', '-E', 'export-(ignore|subst)', tree, '--', '*.gitattributes', check=False).returncode != 1:
            return None
    done = subprocess.run(['git', '--git-dir', str(path()), 'diff', '--name-status', '--no-renames', '-z', base, commit],
                          capture_output=True)
    if done.returncode:
        return None
    fields = [os.fsdecode(field) for field in done.stdout.split(b'\0')]     # names are bytes: none is refused for its encoding
    states = list(zip(fields[0::2], fields[1::2], strict=False))        # the last field is empty, after the last NUL
    changed = [name for state, name in states if state != 'D']
    removed = [name for state, name in states if state == 'D']
    if len(changed) > most or sum(len(os.fsencode(name)) + 1 for name in changed) > PART_BYTES:
        return None
    if not changed:
        tarfile.open(out, 'w').close()           # git archive with no path named would give the whole tree
        return removed
    try:
        # the names as they are, never as patterns: a name that begins with a colon is a file's name here
        made = subprocess.run(['git', '--literal-pathspecs', '--git-dir', str(path()), 'archive', '--format=tar', '-o', str(out),
                               commit, '--', *changed], capture_output=True)
    except OSError:
        return None
    return removed if made.returncode == 0 else None


def kept(number, commit=None):
    """The commit the kept source directory of a number was last sent, as the store remembers it; given
    one, remember it. A guess for which part to send, never trusted: the directory itself says
    what it holds (xzk/kept.py), and the name also keeps that commit in the store."""
    if commit is not None:
        git('update-ref', f'{KEPT}{number}', commit, check=False)      # a guess: one not written costs a whole archive, no more
        return commit
    if not path().is_dir():
        return None
    said = git('rev-parse', '--verify', '-q', f'{KEPT}{number}', check=False)
    return said.stdout.strip() if said.returncode == 0 else None


def show(commit, name):
    """One file of a held commit."""
    done = subprocess.run(['git', '--git-dir', str(path()), 'show', f'{commit}:{name}'], capture_output=True)
    if done.returncode:
        raise store.Refused(f'{name} of {commit} is not in the store of kernel commits: {done.stderr.decode(errors="replace").strip()[-300:]}')
    return done.stdout
