# SPDX-License-Identifier: GPL-2.0-only
"""The kept source directory, brought to a commit's archive by content."""
import io
import os
import tarfile

from xzk import kept

OLD = 1_000_000_000          # a time long before any run of these cases


def archive(path, files, links=None, modes=None):
    """A tar as `git archive` writes one: every member at the commit's time."""
    with tarfile.open(path, 'w') as tar:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size, member.mtime, member.mode = len(data), OLD + 5, (modes or {}).get(name, 0o644)
            tar.addfile(member, io.BytesIO(data))
        for name, target in (links or {}).items():
            member = tarfile.TarInfo(name)
            member.type, member.linkname, member.mtime = tarfile.SYMTYPE, target, OLD + 5
            tar.addfile(member)
    return path


def age(root):
    """Every file and directory given an old time, as objects built from them would see it."""
    for folder, folders, names in os.walk(root):
        for name in names + folders:
            os.utime(os.path.join(folder, name), (OLD, OLD), follow_symlinks=False)


def test_a_file_whose_bytes_are_unchanged_keeps_its_time_and_a_changed_one_is_newer(tmp_path):
    source = tmp_path / 'src'
    first = archive(tmp_path / 'a.tar', {'Makefile': b'one\n', 'kernel/sched/core.c': b'sched\n', 'drivers/gone.c': b'gone\n',
                                         'scripts/run.sh': b'#!/bin/sh\n'},
                    links={'include/dt': '../scripts'})
    assert kept.bring(first, source) == {'written': 5, 'removed': 0, 'same': 0}
    assert (source / 'kernel/sched/core.c').read_bytes() == b'sched\n' and os.readlink(source / 'include/dt') == '../scripts'
    age(source)
    (source / 'xz').mkdir()
    (source / 'xz/__pycache__').mkdir()
    (source / 'xz/__pycache__/left.pyc').write_bytes(b'left by a build')
    second = archive(tmp_path / 'b.tar', {'Makefile': b'one\n', 'kernel/sched/core.c': b'changed\n', 'drivers/new.c': b'new\n',
                                          'scripts/run.sh': b'#!/bin/sh\n'},
                     links={'include/dt': '../scripts'}, modes={'scripts/run.sh': 0o755})
    assert kept.bring(second, source) == {'written': 2, 'removed': 2, 'same': 3}
    # unchanged bytes: the time objects were built against
    assert (source / 'Makefile').stat().st_mtime == OLD
    assert (source / 'include/dt').lstat().st_mtime == OLD
    # changed and new: newer than anything built before, not the commit's time
    for name in ('kernel/sched/core.c', 'drivers/new.c'):
        assert (source / name).stat().st_mtime > OLD + 5
    assert (source / 'kernel/sched/core.c').read_bytes() == b'changed\n'
    # what the archive does not hold is gone, with the directories left empty
    assert not (source / 'drivers/gone.c').exists() and not (source / 'xz').exists()
    # a mode alone changes without the time
    assert (source / 'scripts/run.sh').stat().st_mode & 0o777 == 0o755
    assert (source / 'scripts/run.sh').stat().st_mtime == OLD


def test_a_file_and_a_directory_trade_places(tmp_path):
    source = tmp_path / 'src'
    kept.bring(archive(tmp_path / 'a.tar', {'tools/gen': b'a file\n', 'docs/index/one': b'1\n'}), source)
    kept.bring(archive(tmp_path / 'b.tar', {'tools/gen/main.c': b'now a directory\n', 'docs/index': b'now a file\n'},
                       links={'docs/link': 'index'}), source)
    assert (source / 'tools/gen/main.c').read_bytes() == b'now a directory\n'
    assert (source / 'docs/index').read_bytes() == b'now a file\n'
    kept.bring(archive(tmp_path / 'c.tar', {'docs/link': b'a link became a file\n'}), source)
    assert (source / 'docs/link').read_bytes() == b'a link became a file\n' and not (source / 'tools').exists()


def test_a_bringing_that_died_is_finished_by_the_next(tmp_path):
    source = tmp_path / 'src'
    kept.bring(archive(tmp_path / 'a.tar', {'a.c': b'a\n', 'b.c': b'b\n'}), source)
    (source / 'b.c').write_bytes(b'half writ')          # as a killed run leaves a file
    (source / 'b.c.xzk-new').write_bytes(b'left over')
    (source / 'a.c.xzk-new').write_bytes(b'left over')
    assert kept.bring(tmp_path / 'a.tar', source) == {'written': 1, 'removed': 1, 'same': 1}
    assert (source / 'b.c').read_bytes() == b'b\n' and sorted(p.name for p in source.iterdir()) == ['a.c', 'b.c']


def test_a_link_above_a_path_is_never_written_through(tmp_path):
    source, outside = tmp_path / 'src', tmp_path / 'outside'
    (outside / 'b').mkdir(parents=True)
    first = archive(tmp_path / 'a.tar', {'x/b/c': b'x c\n', 'x/b/d': b'x d\n'}, links={'a': 'x', 'out': str(outside)})
    kept.bring(first, source)
    # the links become directories two levels above their files, in either order in the archive
    for order in (('a/b/c', 'x/b/c'), ('x/b/c', 'a/b/c')):
        files = {name: (b'a c\n' if name.startswith('a') else b'x c\n') for name in order}
        second = archive(tmp_path / 'b.tar', files | {'x/b/d': b'x d\n', 'out/b/c': b'ours\n'})
        kept.bring(second, source)
        assert (source / 'a/b/c').read_bytes() == b'a c\n' and not (source / 'a').is_symlink()
        assert (source / 'x/b/c').read_bytes() == b'x c\n'
        assert (source / 'out/b/c').read_bytes() == b'ours\n' and not (outside / 'b/c').exists()
        kept.bring(first, source)


def test_a_name_that_only_begins_with_dots_is_a_file_and_a_member_it_cannot_write_is_refused(tmp_path):
    import pytest
    kept.bring(archive(tmp_path / 'a.tar', {'..config': b'dots\n'}), tmp_path / 'src')
    assert (tmp_path / 'src/..config').read_bytes() == b'dots\n'
    with pytest.raises(SystemExit, match='outside'):
        kept.bring(archive(tmp_path / 'b.tar', {'../up': b''}), tmp_path / 'src')
    with tarfile.open(tmp_path / 'c.tar', 'w') as tar:
        member = tarfile.TarInfo('one')
        member.size = 1
        tar.addfile(member, io.BytesIO(b'1'))
        hard = tarfile.TarInfo('two')
        hard.type, hard.linkname = tarfile.LNKTYPE, 'one'
        tar.addfile(hard)
    with pytest.raises(SystemExit, match='two'):
        kept.bring(tmp_path / 'c.tar', tmp_path / 'src')


def test_kept_objects_are_emptied_for_another_image_and_when_one_is_later_than_the_present(tmp_path):
    import time
    objects = tmp_path / 'kobj'
    assert kept.objects(objects, 'sha256:one') == 'no objects are kept for this build image'
    (objects / 'arm-release').mkdir()
    (objects / 'arm-release/main.o').write_bytes(b'object')
    assert kept.objects(objects, 'sha256:one') is None
    assert (objects / 'arm-release/main.o').exists()
    # an object from a clock that ran ahead: a source written now would not be newer than it
    ahead = time.time() + 3600
    os.utime(objects / 'arm-release/main.o', (ahead, ahead))
    assert 'later than the present' in kept.objects(objects, 'sha256:one')
    assert not (objects / 'arm-release').exists()
    (objects / 'arm-release').mkdir()
    (objects / 'arm-release/main.o').write_bytes(b'object')
    assert 'build image' in kept.objects(objects, 'sha256:two')
    assert not (objects / 'arm-release').exists()
    assert kept.objects(objects, 'sha256:two') is None


def test_a_name_that_is_a_directory_and_then_a_link_in_one_archive_is_not_written_through(tmp_path):
    source, outside = tmp_path / 'src', tmp_path / 'outside'
    outside.mkdir()
    with tarfile.open(tmp_path / 'a.tar', 'w') as tar:
        for name, link in (('a/x', None), ('a', str(outside)), ('a/y', None)):
            member = tarfile.TarInfo(name)
            if link:
                member.type, member.linkname = tarfile.SYMTYPE, link
                tar.addfile(member)
            else:
                member.size = 1
                tar.addfile(member, io.BytesIO(b'1'))
    kept.bring(tmp_path / 'a.tar', source)
    assert not list(outside.iterdir()) and (source / 'a/y').read_bytes() == b'1'
