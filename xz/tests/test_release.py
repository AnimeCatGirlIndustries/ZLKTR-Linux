# SPDX-License-Identifier: GPL-2.0-only
"""A store build as a release's assets, and fetched back into an empty store."""
import hashlib
import io
import json
import tarfile

import pytest

from xzk import release, store

KEY = 'ab' * 32


def entry(root):
    """A store entry of one variant, two files, with its manifest."""
    base = root / KEY
    (base / 'utility').mkdir(parents=True)
    artifacts = []
    for name, data in (('zImage', b'kernel'), ('imx6q-xdj-xz-emu.dtb', b'tree')):
        (base / 'utility' / name).write_bytes(data)
        artifacts.append(dict(path=f'utility/{name}', kind=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
    record = dict(schema=1, kind='kernel', key=KEY, source=dict(commit='c' * 40, inputs='d' * 64, branch='b', upstream='v7.3.4',
                  modified=False), variants=dict(utility=dict(release='7.3.4', artifacts=artifacts)))
    (base / 'manifest.json').write_text(json.dumps(record))
    return base, record


def published(tmp_path):
    built, record = entry(tmp_path / 'built')
    assets = tmp_path / 'releases' / release.tag(KEY)
    assets.mkdir(parents=True)
    release.assets(built, record, assets)
    return tmp_path / 'releases'


def test_a_published_build_is_fetched_into_an_empty_store_and_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(release, 'BASE', str(published(tmp_path)))
    fetched = release.fetch(KEY, tmp_path / 'store')
    assert fetched == tmp_path / 'store' / KEY
    found, record = store.require(KEY, 'utility', store=tmp_path / 'store')
    assert found.resolve() == fetched.resolve() and record['key'] == KEY
    assert store.resolve('c' * 40, tmp_path / 'store').resolve() == fetched.resolve()     # its commit names it too
    assert release.fetch(KEY, tmp_path / 'store') == fetched                               # once


def test_a_release_whose_file_is_not_the_manifests_is_refused_and_leaves_nothing(tmp_path, monkeypatch):
    base = published(tmp_path)
    archive = base / release.tag(KEY) / 'utility.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:              # the same names, other bytes
        for name, data in (('utility/zImage', b'KERNEL'), ('utility/imx6q-xdj-xz-emu.dtb', b'tree')):
            info = tarfile.TarInfo(name)
            info.size = len(data)

            tar.addfile(info, io.BytesIO(data))
    monkeypatch.setattr(release, 'BASE', str(base))
    with pytest.raises(store.Refused, match='not the file the manifest records'):
        release.fetch(KEY, tmp_path / 'store')
    assert not (tmp_path / 'store' / KEY).exists() and not list((tmp_path / 'store').glob('.*fetch*'))


def test_a_release_of_another_build_or_none_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(release, 'BASE', str(published(tmp_path)))
    with pytest.raises(store.Refused, match='no release'):
        release.fetch('cd' * 32, tmp_path / 'store')
    with pytest.raises(store.Refused, match='whole key'):
        release.fetch('abab', tmp_path / 'store')


def test_a_rebuild_is_compared_file_by_file_with_the_published_build_of_its_inputs(tmp_path, monkeypatch):
    built, record = entry(tmp_path / 'built')
    monkeypatch.setattr(release, 'releases_matching', lambda inputs: [record] if inputs == 'd' * 64 else [])
    out = tmp_path / 'out' / 'utility'
    out.mkdir(parents=True)
    (out / 'zImage').write_bytes(b'kernel')
    (out / 'imx6q-xdj-xz-emu.dtb').write_bytes(b'TREE')
    states = {path: state for _, _, path, state in release.reproduce(tmp_path / 'out', 'd' * 64)}
    assert states == {'utility/zImage': 'same', 'utility/imx6q-xdj-xz-emu.dtb': 'differs'}
    assert release.reproduce(tmp_path / 'out', 'e' * 64) == []
