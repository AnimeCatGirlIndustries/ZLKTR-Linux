# SPDX-License-Identifier: GPL-2.0-only
"""The machine's store of kernel commits, on generated repositories: no network, no kernel."""
import hashlib
import os
import subprocess
import tarfile
import threading
from pathlib import Path

import pytest

from xzk import cli, source, store

FILES = {'Makefile': 'VERSION = 7\nPATCHLEVEL = 3\nSUBLEVEL = 4\nEXTRAVERSION =\n', 'xz/build.sh': 'true\n',
         'drivers/misc/mculink/dev.c': '/* link */\n', 'kernel/big.c': hashlib.shake_256(b'big').hexdigest(200_000)}    # 400 kB that do not compress away


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def published(tmp_path, monkeypatch):
    """A kernel repository with one commit, and the stores beside it."""
    repo = tmp_path / 'published'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'xdj-xz/7.3')
    for name, text in FILES.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'kernel')
    monkeypatch.setattr(store, 'STORE', tmp_path / 'build' / 'kernel')
    (tmp_path / 'build').mkdir()
    return repo


def clone(published, path):
    git(published.parent, 'clone', '-q', str(published), str(path))
    return path


def sparse(published, path, commit):
    """A checkout as tools/kernel-checkout makes it: from the store, sparse, borrowing its objects."""
    path.mkdir()
    git(path, 'init', '-q')
    git(path, 'remote', 'add', 'origin', str(source.path()))
    git(path, 'remote', 'set-url', '--push', 'origin', str(published))
    (path / '.git/objects/info/alternates').write_text(f'{source.path()}/objects\n')
    git(path, 'config', 'core.alternateRefsPrefixes', 'refs/none/')
    git(path, 'sparse-checkout', 'set', '--no-cone', '/*', '!/*/', '/xz/', '/drivers/misc/mculink/')
    git(path, 'fetch', '-q', '--depth', '1', 'origin', f'+refs/commits/{commit}:refs/remotes/origin/commits/{commit}')
    git(path, 'checkout', '-q', '--detach', commit)
    assert git(path, 'count-objects').startswith('0 objects')
    return path


def edit(checkout, text):
    (checkout / 'drivers/misc/mculink/dev.c').write_text(text)
    git(checkout, 'commit', '-qam', text)
    return git(checkout, 'rev-parse', 'HEAD')


def packed(repo):
    """Bytes of the store's packs and loose objects."""
    fields = dict(line.split(': ') for line in git(repo, 'count-objects', '-v').splitlines())
    return (int(fields['size']) + int(fields['size-pack'])) * 1024


def test_two_checkouts_commits_are_held_unpushed_and_archived_as_a_full_clone_would(published, tmp_path):
    first = edit(clone(published, tmp_path / 'one'), '/* one */\n')
    second = edit(clone(published, tmp_path / 'two'), '/* two */\n')
    source.hold(first, tmp_path / 'one')
    after_first = packed(source.path())
    source.hold(second, tmp_path / 'two')
    # the second transfer is the difference, not the tree again
    assert packed(source.path()) - after_first < len(FILES['kernel/big.c']) // 4
    for commit, checkout in ((first, tmp_path / 'one'), (second, tmp_path / 'two')):
        assert git(source.path(), 'rev-parse', f'refs/commits/{commit}') == commit
        assert commit in (source.path() / 'shallow').read_text().split()      # at depth 1
        archive = tmp_path / f'{commit}.tar'
        source.archive(commit, archive)
        want = subprocess.run(['git', '-C', str(checkout), 'archive', '--format=tar', commit], capture_output=True, check=True).stdout
        assert archive.read_bytes() == want
    assert git(source.path(), 'config', 'gc.pruneExpire') == 'never'     # checkouts borrow its objects
    # neither commit was pushed
    assert git(published, 'rev-list', '--all', '--count') == '1'


def test_a_held_commit_is_not_fetched_again(published, tmp_path):
    checkout = clone(published, tmp_path / 'one')
    commit = git(checkout, 'rev-parse', 'HEAD')
    source.hold(commit, checkout)
    (tmp_path / 'one').rename(tmp_path / 'gone')
    source.hold(commit, tmp_path / 'one')


def test_a_sparse_checkouts_unpushed_commit_is_held_whole(published, tmp_path):
    base = git(published, 'rev-parse', 'HEAD')
    source.hold(base, published)
    checkout = sparse(published, tmp_path / 'task', base)
    assert not (checkout / 'kernel').exists()
    commit = edit(checkout, '/* task */\n')
    source.hold(commit, checkout)
    archive = tmp_path / 'source.tar'
    source.archive(commit, archive)
    with tarfile.open(archive) as data:
        assert data.extractfile('kernel/big.c').read().decode() == FILES['kernel/big.c']
        assert data.extractfile('drivers/misc/mculink/dev.c').read() == b'/* task */\n'
    assert source.show(commit, 'kernel/big.c').decode() == FILES['kernel/big.c']


def test_a_commit_only_the_published_repository_has_is_taken_from_there(published, tmp_path):
    checkout = clone(published, tmp_path / 'one')
    later = edit(published, '/* landed later */\n')
    source.hold(later, checkout)
    assert source.show(later, 'drivers/misc/mculink/dev.c') == b'/* landed later */\n'


def test_a_commit_nobody_has_is_refused(published, tmp_path):
    with pytest.raises(store.Refused, match='0123456'):
        source.hold('0123456' + 'a' * 33, published)


def test_writers_take_turns(published, tmp_path, monkeypatch):
    checkout = clone(published, tmp_path / 'one')
    commit = git(checkout, 'rev-parse', 'HEAD')
    lock = source.path().with_name(source.path().name + '.lock')
    lock.mkdir(parents=True)
    done = threading.Event()
    worker = threading.Thread(target=lambda: (source.hold(commit, checkout), done.set()))
    worker.start()
    assert not done.wait(1.5)          # waits while another writer holds the store
    lock.rmdir()
    assert done.wait(20)
    worker.join()
    assert not lock.exists()
    monkeypatch.setattr(source, 'LOCK_WAIT', 1)
    lock.mkdir()
    other = edit(checkout, '/* later */\n')
    with pytest.raises(store.Refused, match='being written'):
        source.hold(other, checkout)


def test_a_build_on_a_virtualized_host_reads_the_store(published, tmp_path, monkeypatch):
    base = git(published, 'rev-parse', 'HEAD')
    source.hold(base, published)
    checkout = sparse(published, tmp_path / 'task', base)
    commit = edit(checkout, '/* built */\n')
    monkeypatch.setattr(cli, 'SOURCE', checkout)
    with cli.build_mounts(commit, 'sha256:image', virtualized=True) as (mounts, command):
        archive = mounts[0].removesuffix(':/source.tar:ro')
        with tarfile.open(archive) as data:
            assert data.extractfile('kernel/big.c').read().decode() == FILES['kernel/big.c']
            assert data.extractfile('drivers/misc/mculink/dev.c').read() == b'/* built */\n'
        assert '/src/xz/build.sh' in command[-1]
    assert not Path(archive).exists()      # the archive is the build's own and goes with it


def test_a_lock_left_by_a_process_that_is_gone_is_named_with_the_remedy(published, tmp_path):
    lock = source.path().with_name(source.path().name + '.lock')
    lock.mkdir()
    gone = subprocess.Popen(['true'])
    gone.wait()
    (lock / 'pid').write_text(f'{gone.pid}\n')
    with pytest.raises(store.Refused, match=f'process {gone.pid}.*rm -r'):
        source.hold(git(published, 'rev-parse', 'HEAD'), published)
    assert lock.exists()


def test_a_writer_names_itself_while_it_holds_the_store(published):
    with source.writing():
        lock = source.path().with_name(source.path().name + '.lock')
        assert int((lock / 'pid').read_text()) == os.getpid()
    assert not lock.exists()


@pytest.mark.parametrize('name', ['HEAD', 'abc1234', 'xdj-xz/7.3'])
def test_only_a_whole_commit_id_is_held(published, name):
    with pytest.raises(store.Refused, match='whole commit id'):
        source.hold(name, published)
    assert not source.path().exists()


def test_nothing_is_made_where_the_build_directory_is_not(published, tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'STORE', tmp_path / 'absent' / 'kernel')
    with pytest.raises(store.Refused, match='absent'):
        source.hold(git(published, 'rev-parse', 'HEAD'), published)
    assert not (tmp_path / 'absent').exists()


def test_a_directory_there_that_is_not_the_store_is_refused(published):
    source.path().mkdir()
    with pytest.raises(store.Refused, match='not the store'):
        source.hold(git(published, 'rev-parse', 'HEAD'), published)
    with pytest.raises(store.Refused, match='not in the store'):
        source.show(git(published, 'rev-parse', 'HEAD'), 'Makefile')


def test_a_full_checkouts_build_also_puts_its_commit_in_the_store(published, tmp_path, monkeypatch):
    checkout = clone(published, tmp_path / 'full')
    commit = edit(checkout, '/* native */\n')
    monkeypatch.setattr(cli, 'SOURCE', checkout)
    with cli.build_mounts(commit, 'sha256:image', virtualized=False) as (mounts, _):
        assert mounts[0].endswith(':/source.tar:ro') and not any(str(checkout) in mount for mount in mounts)
    assert source.show(commit, 'drivers/misc/mculink/dev.c') == b'/* native */\n'


def test_a_borrowing_checkout_whose_base_the_store_lacks_is_refused_and_nothing_kept(published, tmp_path):
    base = git(published, 'rev-parse', 'HEAD')
    source.hold(base, published)
    checkout = sparse(published, tmp_path / 'task', base)
    commit = edit(checkout, '/* task */\n')
    git(source.path(), 'update-ref', '-d', f'refs/commits/{base}')
    git(source.path(), 'gc', '-q', '--prune=now')
    with pytest.raises(store.Refused, match='push the commit'):
        source.hold(commit, checkout)
    assert not source.held(commit)


def test_a_lock_removed_under_its_writer_is_said_not_raised(published, capsys):
    with source.writing():
        lock = source.path().with_name(source.path().name + '.lock')
        (lock / 'pid').unlink()
        lock.rmdir()
    assert 'was removed while' in capsys.readouterr().err


def test_what_differs_between_two_held_commits_is_archived_alone(published, tmp_path):
    base = git(published, 'rev-parse', 'HEAD')
    source.hold(base, published)
    checkout = clone(published, tmp_path / 'task')
    edit(checkout, '/* built */\n')
    git(checkout, 'rm', '-q', 'kernel/big.c')
    (checkout / 'lib').mkdir(exist_ok=True)
    (checkout / 'lib/new file.c').write_text('new\n')
    git(checkout, 'add', '-A')
    git(checkout, 'commit', '-qm', 'more')
    commit = git(checkout, 'rev-parse', 'HEAD')
    source.hold(commit, checkout)
    assert source.part(base, commit, tmp_path / 'part.tar') == ['kernel/big.c']
    with tarfile.open(tmp_path / 'part.tar') as data:
        assert sorted(m.name for m in data if m.isfile()) == ['drivers/misc/mculink/dev.c', 'lib/new file.c']
    # the same commit: an archive of nothing, never the whole tree
    assert source.part(commit, commit, tmp_path / 'none.tar') == []
    with tarfile.open(tmp_path / 'none.tar') as data:
        assert data.getnames() == []
    # a commit the store does not hold, or more names than one command line takes: no part, the whole archive is used
    assert source.part('0' * 40, commit, tmp_path / 'no.tar') is None
    assert source.part(base, commit, tmp_path / 'no.tar', most=1) is None


def test_the_store_remembers_which_commit_the_kept_source_was_brought_to(published, tmp_path):
    base = git(published, 'rev-parse', 'HEAD')
    assert source.kept() is None
    source.hold(base, published)
    assert source.kept() is None
    source.kept(base)
    assert source.kept() == base


def test_a_part_names_files_as_they_are_and_is_not_made_where_git_archive_would_differ(published, tmp_path, monkeypatch):
    base = git(published, 'rev-parse', 'HEAD')
    source.hold(base, published)
    checkout = clone(published, tmp_path / 'task')
    (checkout / ':').mkdir()
    (checkout / ':/foo').write_text('in the colon directory\n')
    (checkout / 'foo').write_text('at the top\n')
    git(checkout, 'mv', 'kernel/big.c', 'kernel/moved.c')
    git(checkout, 'add', '-A')
    git(checkout, 'commit', '-qm', 'a colon, a move')
    first = git(checkout, 'rev-parse', 'HEAD')
    (checkout / ':/foo').write_text('changed\n')
    git(checkout, 'commit', '-qam', 'the colon directory alone')
    second = git(checkout, 'rev-parse', 'HEAD')
    for commit in (first, second):
        source.hold(commit, checkout)
    # a move is a name gone and a name new
    assert source.part(base, first, tmp_path / 'one.tar') == ['kernel/big.c']
    with tarfile.open(tmp_path / 'one.tar') as data:
        assert sorted(m.name for m in data if m.isfile()) == [':/foo', 'foo', 'kernel/moved.c']
    # a name that begins with a colon is that file, not git's pattern for the top
    assert source.part(first, second, tmp_path / 'two.tar') == []
    with tarfile.open(tmp_path / 'two.tar') as data:
        assert [(m.name, data.extractfile(m).read()) for m in data if m.isfile()] == [(':/foo', b'changed\n')]
    # an attribute by which git archive leaves a file out or rewrites it: the whole archive
    (checkout / '.gitattributes').write_text('foo export-ignore\n')
    git(checkout, 'add', '-A')
    git(checkout, 'commit', '-qm', 'attributes')
    third = git(checkout, 'rev-parse', 'HEAD')
    source.hold(third, checkout)
    assert source.part(second, third, tmp_path / 'no.tar') is None
    assert source.part(third, second, tmp_path / 'no.tar') is None      # nor from such a commit: its file was left out
    assert source.part(first, second, tmp_path / 'no.tar', most=0) is None
    # more bytes of names than one command line is given, or a command the host refuses to start: the whole archive
    with monkeypatch.context() as short:
        short.setattr(source, 'PART_BYTES', 3)
        assert source.part(first, second, tmp_path / 'no.tar') is None
    assert source.part(first, second, tmp_path / 'yes.tar') == []
    started = []
    real = subprocess.run

    def too_long(line, **said):
        if 'archive' in line:
            started.append(line)
            raise OSError(7, 'Argument list too long')
        return real(line, **said)
    monkeypatch.setattr(source.subprocess, 'run', too_long)
    assert source.part(first, second, tmp_path / 'no.tar') is None and len(started) == 1
