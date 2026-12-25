# SPDX-License-Identifier: GPL-2.0-only
"""The kept source directory of the kernel build, brought to a commit's archive by content.

    python3 kept.py ARCHIVE SOURCE OBJECTS IMAGE COMMIT [BASE REMOVED]

Run in the build's container before xz/build.sh, under the kernel-build lease, so it has one
user at a time. A file whose bytes are those of the archive is left as it is, with its time:
the objects kept beside it were built against that time, and make compiles again only what is
newer. A file that is new or changed is written with the present time, never the commit's,
which may be older than the objects. What the archive does not hold is removed. The result is
the archive's tree whatever the directory held, so a run that died is finished by the next.

The directory says which commit it was last brought to (`.xzk-commit`, taken away before a
bringing and written after it). With BASE, the archive is only what differs between the commit
BASE and COMMIT, and REMOVED the names COMMIT no longer has, separated by NUL: taken only by a
directory that says BASE; any other is left as it is and the exit status is 90, at which xzk
sends the whole archive. Reading every file of the kernel to find the few that changed was a
third of a build that compiled next to nothing (6 to 18 s, measured 2026-12-25).

The kept objects are another build's work only while two things hold, and are emptied when
either does not: they were made by this build image (make does not see a changed compiler,
assembler or Zig behind an unchanged command line), and none is later than the present time
(a clock that ran ahead when they were made: a source written now would not be newer).

Only the standard library: the container has Python and nothing of ours installed.
"""
import os
import shutil
import stat
import sys
import tarfile
import time

NEW = '.xzk-new'          # a file being written, renamed over its name when whole
IMAGE = '.xzk-image'      # in the kept objects: the build image that made them
COMMIT = '.xzk-commit'    # in the kept source: the commit it was last brought to, whole
NOT_AT_BASE = 90          # the exit status when a part archive's base is not what the kept source holds


def clear(path):
    """Remove whatever is at path: a file, a link, or a directory with all in it."""
    if os.path.islink(path) or not os.path.isdir(path):
        if os.path.lexists(path):
            os.remove(path)
    else:
        shutil.rmtree(path)


def same(member, source, path):
    """Whether path already is the archive's member, bytes and kind."""
    try:
        had = os.lstat(path)
    except FileNotFoundError:
        return False
    if member.issym():
        return stat.S_ISLNK(had.st_mode) and os.readlink(path) == member.linkname
    if not stat.S_ISREG(had.st_mode) or had.st_size != member.size:
        return False
    with open(path, 'rb') as kept:
        while True:
            want = source.read(1 << 20)
            if want != kept.read(len(want)):
                return False
            if not want:
                return True


def ours(name):
    """Whether a normalized name is, or lies under, one this tool uses in the kept directory."""
    parts = name.split(os.sep)
    return parts[0] == COMMIT or any(part.endswith(NEW) for part in parts)


def inside(name, given):
    """A name of the tree, normalized; one that leads out of it, or is the directory's own record, is refused."""
    name = os.path.normpath(name)
    if name in ('.', '..') or name.startswith(('../', '/')) or ours(name):
        raise SystemExit(f'kept: {given} is no path of the tree')
    return name


def bring(archive, directory, removed=None):
    """Make directory the tree of the tar file archive; returns how many files were written,
    removed and left the same. With `removed`, the archive is a part: its members are written
    over what the directory holds, the names in `removed` are taken away, and all else stays."""
    directory = os.fspath(directory)
    os.makedirs(directory, exist_ok=True)
    held, counts = set(), {'written': 0, 'removed': 0, 'same': 0}
    directories = {''}                           # names known to be directories of ours, no link among them

    def above(name):
        """Every directory above name is a real directory: a file or a link in the way goes,
        so nothing is ever written through a link, into another part of the tree or out of it."""
        walk = ''
        for part in name.split(os.sep)[:-1]:
            walk = os.path.join(walk, part)
            if walk in directories:
                continue
            path = os.path.join(directory, walk)
            if os.path.islink(path) or (os.path.lexists(path) and not os.path.isdir(path)):
                os.remove(path)
            if not os.path.isdir(path):
                os.mkdir(path)
            directories.add(walk)
    for given in removed or ():
        name = inside(given, given)
        parts = name.split(os.sep)
        if any(os.path.islink(os.path.join(directory, *parts[:depth])) for depth in range(1, len(parts))):
            continue                             # below a link nothing is the tree's
        path = os.path.join(directory, name)
        if os.path.lexists(path):
            clear(path)
            counts['removed'] += 1
        for depth in range(len(parts) - 1, 0, -1):               # the directories it leaves empty
            folder = os.path.join(directory, *parts[:depth])
            if os.path.islink(folder) or not os.path.isdir(folder) or os.listdir(folder):
                break
            os.rmdir(folder)
    with tarfile.open(archive) as tar:
        for member in tar:
            name = os.path.normpath(member.name)
            if name == '.':
                continue
            if name == '..' or name.startswith(('../', '/')):
                raise SystemExit(f'kept: the archive names a path outside the tree: {member.name}')
            path = os.path.join(directory, name)
            if member.isdir():
                continue
            if ours(name):
                # a tree with such a name cannot be kept: the name is this tool's, for its record or a file being written
                raise SystemExit(f'kept: the archive holds {member.name}, a name the kept directory uses for its own record')
            if not (member.isreg() or member.issym()):
                # git archive writes files, links and directories; anything else would be silently missing
                raise SystemExit(f'kept: the archive holds {member.name}, which is neither a file, a link nor a directory')
            held.add(name)
            above(name)
            source = tar.extractfile(member) if member.isreg() else None
            if same(member, source, path):
                if member.isreg() and stat.S_IMODE(os.lstat(path).st_mode) != member.mode & 0o777:
                    os.chmod(path, member.mode & 0o777)      # a mode alone: the bytes' time stays
                counts['same'] += 1
                continue
            if member.issym() or os.path.islink(path) or os.path.isdir(path):
                clear(path)                                  # a file is replaced whole by the rename below
                # what stood here is no longer a directory of ours: nothing under it is taken as checked
                directories.difference_update({d for d in directories if d == name or d.startswith(name + os.sep)})
            if member.issym():
                os.symlink(member.linkname, path)
            else:
                source.seek(0)
                clear(path + NEW)                            # whatever has that name, a link above all: never written through
                with open(path + NEW, 'xb') as out:
                    shutil.copyfileobj(source, out, 1 << 20)
                os.chmod(path + NEW, member.mode & 0o777)
                os.replace(path + NEW, path)                 # written now: newer than any object
            counts['written'] += 1
    # what a whole archive does not hold: files first, then the directories left empty
    for folder, folders, names in os.walk(directory, topdown=False) if removed is None else ():
        for name in names + [f for f in folders if os.path.islink(os.path.join(folder, f))]:
            path = os.path.join(folder, name)
            if os.path.relpath(path, directory) not in held:
                os.remove(path)
                counts['removed'] += 1
        if folder != directory and not os.listdir(folder):
            os.rmdir(folder)
    return counts


def source(archive, directory, commit, base=None, removed=None):
    """Bring directory to commit and have it say so. With `base`, archive is the part that
    differs from that commit: None, and nothing touched, unless the directory says it is at base."""
    marker = os.path.join(os.fspath(directory), COMMIT)
    if base is not None:
        removed = [inside(name, name) for name in removed or ()]     # refused before anything is looked at or touched
        try:
            with open(marker) as file:
                at = file.read().strip()
        except OSError:
            at = None
        if at != base:
            return None
    if os.path.lexists(marker):
        clear(marker)                            # first: a bringing that dies leaves a directory that claims no commit
    counts = bring(archive, directory, removed if base is not None else None)
    os.sync()                                    # the record is not to outlive, in a crash, the files it speaks for
    clear(marker + NEW)
    with open(marker + NEW, 'x') as file:
        file.write(commit + '\n')
    os.replace(marker + NEW, marker)
    return counts


def objects(directory, image):
    """Empty the kept objects unless this build image made them and none is later than the
    present time; returns why they were emptied, or None when they are kept."""
    directory = os.fspath(directory)
    os.makedirs(directory, exist_ok=True)
    stamp = os.path.join(directory, IMAGE)
    try:
        with open(stamp) as file:
            made_by = file.read().strip()
    except FileNotFoundError:
        made_by = None
    why = None
    if made_by != image:
        why = 'no objects are kept for this build image' if made_by is None else f'the kept objects are build image {made_by}\'s'
    else:
        now = time.time()
        for folder, _, names in os.walk(directory):
            late = next((n for n in names if os.lstat(os.path.join(folder, n)).st_mtime > now), None)
            if late:
                why = f'{os.path.join(folder, late)} is later than the present time'
                break
    if why:
        if os.path.lexists(stamp):
            os.remove(stamp)                     # first: an emptying that dies is begun again by the next run
        for name in os.listdir(directory):
            clear(os.path.join(directory, name))
        with open(stamp, 'w') as file:
            file.write(image + '\n')
    return why


if __name__ == '__main__':
    if len(sys.argv) not in (6, 8):
        raise SystemExit(__doc__)
    emptied = objects(sys.argv[3], sys.argv[4])
    if emptied:
        print(f'kept: {emptied}: every object is built')
    if len(sys.argv) == 8:
        with open(sys.argv[7], 'rb') as file:
            gone = [os.fsdecode(name) for name in file.read().split(b'\0') if name]
        done = source(sys.argv[1], sys.argv[2], sys.argv[5], sys.argv[6], gone)
        if done is None:
            print(f'kept: the kept source is not at {sys.argv[6][:12]}, which this part archive was made from: the whole archive is needed')
            sys.exit(NOT_AT_BASE)
        print(f"kept: source brought from {sys.argv[6][:12]} to {sys.argv[5][:12]}: {done['written']} written, {done['removed']} removed")
    else:
        done = source(sys.argv[1], sys.argv[2], sys.argv[5])
        print(f"kept: source brought to the whole archive: {done['written']} written, {done['removed']} removed, {done['same']} the same")
