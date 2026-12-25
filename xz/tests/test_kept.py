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


A, B = 'a' * 40, 'b' * 40


def test_a_part_archive_is_taken_only_by_the_commit_it_was_made_from(tmp_path):
    source = tmp_path / 'src'
    whole = archive(tmp_path / 'a.tar', {'Makefile': b'one\n', 'drivers/gone/only.c': b'gone\n', 'kernel/core.c': b'core\n'})
    assert kept.source(whole, source, A) == {'written': 3, 'removed': 0, 'same': 0}
    assert (source / kept.COMMIT).read_text().strip() == A
    age(source)
    # what differs between the two commits, and the names the second no longer has
    part = archive(tmp_path / 'b.tar', {'Makefile': b'two\n', 'lib/new.c': b'new\n'})
    assert kept.source(part, source, B, base=A, removed=['drivers/gone/only.c']) == {'written': 2, 'removed': 1, 'same': 0}
    assert (source / 'Makefile').read_bytes() == b'two\n' and (source / 'lib/new.c').is_file()
    assert not (source / 'drivers').exists()                         # the directory left empty goes too
    assert (source / 'kernel/core.c').stat().st_mtime == OLD         # untouched: its objects stand
    assert (source / kept.COMMIT).read_text().strip() == B
    # made from another commit than the directory holds: refused, and nothing is touched
    other = archive(tmp_path / 'c.tar', {'Makefile': b'three\n'})
    assert kept.source(other, source, 'c' * 40, base=A, removed=['kernel/core.c']) is None
    assert (source / 'Makefile').read_bytes() == b'two\n' and (source / 'kernel/core.c').is_file()
    assert (source / kept.COMMIT).read_text().strip() == B
    # a whole archive takes any directory, and its commit's name is not taken for a file to remove
    assert kept.source(whole, source, A) == {'written': 2, 'removed': 1, 'same': 1}
    assert (source / kept.COMMIT).read_text().strip() == A


def test_a_part_archive_is_refused_after_a_bringing_that_died_and_by_a_directory_never_brought(tmp_path):
    source = tmp_path / 'src'
    part = archive(tmp_path / 'b.tar', {'Makefile': b'two\n'})
    assert kept.source(part, source, B, base=A, removed=[]) is None and not (source / 'Makefile').exists()
    whole = archive(tmp_path / 'a.tar', {'Makefile': b'one\n', 'README': 'ü'.encode()})
    kept.source(whole, source, A)
    cut = archive(tmp_path / 'cut.tar', {'Makefile': b'x' * 2000})
    (tmp_path / 'cut.tar').write_bytes(cut.read_bytes()[:700])       # the archive ends inside a member
    try:
        kept.source(cut, source, B, base=A, removed=[])
    except Exception:
        pass
    assert not (source / kept.COMMIT).exists()                       # no commit is claimed for what is half brought
    assert kept.source(part, source, B, base=A, removed=[]) is None
    assert kept.source(whole, source, A)['same'] >= 1


def test_a_part_archive_trades_a_file_and_a_directory_and_names_nothing_outside(tmp_path):
    source = tmp_path / 'src'
    kept.source(archive(tmp_path / 'a.tar', {'tools': b'a file\n', 'docs/a.txt': b'a\n', 'docs/b.txt': b'b\n'}), source, A)
    part = archive(tmp_path / 'b.tar', {'tools/build.sh': b'#!/bin/sh\n', 'docs': b'now a file\n'})
    assert kept.source(part, source, B, base=A, removed=['tools', 'docs/a.txt', 'docs/b.txt'])['written'] == 2
    assert (source / 'tools/build.sh').is_file() and (source / 'docs').read_bytes() == b'now a file\n'
    (tmp_path / 'beside').write_text('not the tree\'s')
    for name in ('../beside', '/etc/hosts', 'docs/../../beside', kept.COMMIT):
        try:
            kept.source(archive(tmp_path / 'c.tar', {}), source, A, base=B, removed=[name])
        except SystemExit as refusal:
            assert 'kept:' in str(refusal)
        else:
            raise AssertionError(f'{name} was taken')
    assert (tmp_path / 'beside').is_file()


def test_nothing_is_written_through_a_link_by_a_part_the_record_or_a_file_being_written(tmp_path):
    import pytest
    source, beside = tmp_path / 'src', tmp_path / 'beside'
    beside.mkdir()
    (beside / 'theirs.c').write_text('not the tree\'s')
    # a removed name below what is now a link is not the tree's to remove
    kept.source(archive(tmp_path / 'a.tar', {'old/theirs.c': b'a\n', 'Makefile': b'one\n'}), source, A)
    (source / 'old/theirs.c').unlink()
    (source / 'old').rmdir()
    os.symlink(beside, source / 'old')
    kept.source(archive(tmp_path / 'b.tar', {}), source, B, base=A, removed=['old/theirs.c'])
    assert (beside / 'theirs.c').is_file()
    # the archive may not hold the record's name, and a link with the name of a file being written is replaced, not followed
    for links in ({kept.COMMIT: str(beside / 'record')}, {'Makefile.xzk-new': str(beside / 'written')}):
        with pytest.raises(SystemExit, match='own record'):
            kept.source(archive(tmp_path / 'c.tar', {'Makefile': b'two\n'}, links=links), source, A)
    # nor a directory of such a name: a file written beside it would take the directory away
    for name in ('Makefile.xzk-new/x', kept.COMMIT + '/x'):
        with pytest.raises(SystemExit, match='own record'):
            kept.source(archive(tmp_path / 'c.tar', {'Makefile': b'two\n', name: b'x\n'}), source, A)
    with pytest.raises(SystemExit, match='no path of the tree'):
        kept.source(archive(tmp_path / 'c.tar', {}), source, A, base=A, removed=['Makefile.xzk-new'])
    # links left under the tool's own names, by whatever means, are replaced and never followed: a part, then a whole archive
    kept.source(archive(tmp_path / 'd.tar', {'Makefile': b'one\n'}), source, A)
    for name in ('Makefile' + kept.NEW, kept.COMMIT + kept.NEW):
        os.symlink(beside / 'written', source / name)
    kept.source(archive(tmp_path / 'e.tar', {'Makefile': b'three\n'}), source, B, base=A, removed=[])
    assert (source / 'Makefile').read_bytes() == b'three\n' and not (source / (kept.COMMIT + kept.NEW)).is_symlink()
    assert sorted(p.name for p in beside.iterdir()) == ['theirs.c'] and (source / kept.COMMIT).read_text().strip() == B


def test_the_command_takes_a_part_only_at_its_base_and_says_so_by_its_status(tmp_path):
    import subprocess
    import sys
    source, objects = tmp_path / 'src', tmp_path / 'kobj'

    def run(tar, commit, *part):
        return subprocess.run([sys.executable, kept.__file__, str(tar), str(source), str(objects), 'sha256:image', commit, *part],
                              capture_output=True, text=True)
    assert run(archive(tmp_path / 'a.tar', {'Makefile': b'one\n', 'gone name.c': b'x\n'}), A).returncode == 0
    (tmp_path / 'removed').write_bytes(b'gone name.c\0')
    part = archive(tmp_path / 'b.tar', {'Makefile': b'two\n'})
    refused = run(part, B, 'c' * 40, str(tmp_path / 'removed'))
    assert refused.returncode == kept.NOT_AT_BASE and (source / 'Makefile').read_bytes() == b'one\n'
    taken = run(part, B, A, str(tmp_path / 'removed'))
    assert taken.returncode == 0 and '1 written, 1 removed' in taken.stdout
    assert sorted(p.name for p in source.iterdir()) == [kept.COMMIT, 'Makefile']
    assert run(part, B, A).returncode != 0          # a base without its list of removed names: the usage, nothing done
