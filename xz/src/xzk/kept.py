# SPDX-License-Identifier: GPL-2.0-only
"""The kept source directory of the kernel build, brought to a commit's archive by content.

    python3 kept.py ARCHIVE DIRECTORY

Run in the build's container before xz/build.sh, under the kernel-build lease, so it has one
user at a time. A file whose bytes are those of the archive is left as it is, with its time:
the objects kept beside it were built against that time, and make compiles again only what is
newer. A file that is new or changed is written with the present time, never the commit's,
which may be older than the objects. What the archive does not hold is removed. The result is
the archive's tree whatever the directory held, so a run that died is finished by the next.

Only the standard library: the container has Python and nothing of ours installed.
"""
import os
import shutil
import stat
import sys
import tarfile

NEW = '.xzk-new'          # a file being written, renamed over its name when whole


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
    with tarfile.open(archive) as tar:
        for member in tar:
            name = os.path.normpath(member.name)
            if name.startswith(('..', '/')) or name == '.':
                if name == '.':
                    continue
                raise SystemExit(f'kept: the archive names a path outside the tree: {member.name}')
            path = os.path.join(directory, name)
            if member.isdir():
                continue
            if not (member.isreg() or member.issym()):
                continue                         # git archive writes files, links and directories, and a comment header
            held.add(name)
            # every directory above it is a directory: a file or link in the way goes
            above = os.path.dirname(path)
            if not os.path.isdir(above) or os.path.islink(above):
                walk = directory
                for part in os.path.dirname(name).split(os.sep):
                    walk = os.path.join(walk, part)
                    if os.path.islink(walk) or (os.path.lexists(walk) and not os.path.isdir(walk)):
                        os.remove(walk)
                os.makedirs(above, exist_ok=True)
            source = tar.extractfile(member) if member.isreg() else None
            if same(member, source, path):
                if member.isreg() and stat.S_IMODE(os.lstat(path).st_mode) != member.mode & 0o777:
                    os.chmod(path, member.mode & 0o777)      # a mode alone: the bytes' time stays
                counts['same'] += 1
                continue
            clear(path)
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


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    done = bring(sys.argv[1], sys.argv[2])
    print(f"kept: source brought to the archive: {done['written']} written, {done['removed']} removed, {done['same']} the same")
