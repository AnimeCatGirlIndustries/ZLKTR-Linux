# SPDX-License-Identifier: GPL-2.0-only
"""The machine's store of kernel commits, on generated repositories: no network, no kernel."""
import hashlib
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
    """A checkout as tools/kernel-checkout makes it: from the store, sparse, without blobs."""
    path.mkdir()
    git(path, 'init', '-q')
    git(path, 'remote', 'add', 'origin', f'file://{source.path()}')
    git(path, 'remote', 'set-url', '--push', 'origin', str(published))
    git(path, 'config', 'remote.origin.promisor', 'true')
    git(path, 'config', 'remote.origin.partialclonefilter', 'blob:none')
    git(path, 'sparse-checkout', 'set', '--no-cone', '/*', '!/*/', '/xz/', '/drivers/misc/mculink/')
    git(path, 'fetch', '-q', '--depth', '1', '--filter=blob:none', 'origin', commit)
    git(path, 'checkout', '-q', '--detach', commit)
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
        archive = tmp_path / f'{commit}.tar'
        source.archive(commit, archive)
        want = subprocess.run(['git', '-C', str(checkout), 'archive', '--format=tar', commit], capture_output=True, check=True).stdout
        assert archive.read_bytes() == want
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
    with cli.build_mounts(commit, virtualized=True) as (mounts, command):
        archive = mounts[0].removesuffix(':/source.tar:ro')
        with tarfile.open(archive) as data:
            assert data.extractfile('kernel/big.c').read().decode() == FILES['kernel/big.c']
            assert data.extractfile('drivers/misc/mculink/dev.c').read() == b'/* built */\n'
        assert '/src/xz/build.sh' in command[-1]
    assert not Path(archive).exists()      # the archive is the build's own and goes with it


def test_a_sparse_checkout_is_never_mounted_as_the_source(published, tmp_path, monkeypatch):
    base = git(published, 'rev-parse', 'HEAD')
    source.hold(base, published)
    checkout = sparse(published, tmp_path / 'task', base)
    monkeypatch.setattr(cli, 'SOURCE', checkout)
    with cli.build_mounts(base, virtualized=False) as (mounts, _):
        assert mounts[0].endswith(':/source.tar:ro')
