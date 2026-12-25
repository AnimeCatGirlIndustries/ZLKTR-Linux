# SPDX-License-Identifier: GPL-2.0-only
"""The kept source directory of the kernel build, brought to a commit's archive by content.

    python3 kept.py ARCHIVE SOURCE OBJECTS IMAGE

Run in the build's container before xz/build.sh, under the kernel-build lease, so it has one
user at a time. A file whose bytes are those of the archive is left as it is, with its time:
the objects kept beside it were built against that time, and make compiles again only what is
newer. A file that is new or changed is written with the present time, never the commit's,
which may be older than the objects. What the archive does not hold is removed. The result is
the archive's tree whatever the directory held, so a run that died is finished by the next.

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


def bring(archive, directory):
    """Make directory the tree of the tar file archive; returns how many files were written,
    removed and left the same."""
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
                with open(path + NEW, 'wb') as out:
                    shutil.copyfileobj(source, out, 1 << 20)
                os.chmod(path + NEW, member.mode & 0o777)
                os.replace(path + NEW, path)                 # written now: newer than any object
            counts['written'] += 1
    # what the archive does not hold: files first, then the directories left empty
    for folder, folders, names in os.walk(directory, topdown=False):
        for name in names + [f for f in folders if os.path.islink(os.path.join(folder, f))]:
            path = os.path.join(folder, name)
            if os.path.relpath(path, directory) not in held:
                os.remove(path)
                counts['removed'] += 1
        if folder != directory and not os.listdir(folder):
            os.rmdir(folder)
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
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    emptied = objects(sys.argv[3], sys.argv[4])
    if emptied:
        print(f'kept: {emptied}: every object is built')
    done = bring(sys.argv[1], sys.argv[2])
    print(f"kept: source brought to the archive: {done['written']} written, {done['removed']} removed, {done['same']} the same")
