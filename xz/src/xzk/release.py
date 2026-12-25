# SPDX-License-Identifier: GPL-2.0-only
"""A build in the store as a GitHub release, and back.

A release is tagged `kernel-<first 12 hex digits of the key>` on the build's commit. Its assets are
the build's manifest.json and one <variant>.tar.gz a variant, holding exactly the files the manifest
lists for it (`<variant>/<file>`). `fetch` takes them by plain HTTPS, needing no login, into a
temporary directory in the store, checks every file against the manifest, and only then makes it the
entry `<key>`; so a consumer's `xzk path` works on a machine that never built a kernel.
"""
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from xzk import store

REPOSITORY = os.environ.get('XZK_RELEASES', 'AnimeCatGirlIndustries/ZLKTR-Linux')
# where fetch reads a release's assets: <base>/<tag>/<asset>; a directory works too (tests)
BASE = os.environ.get('XZK_RELEASE_URL', f'https://github.com/{REPOSITORY}/releases/download')


def tag(build_key):
    return f'kernel-{build_key[:12]}'


def assets(entry, record, out):
    """manifest.json and <variant>.tar.gz of a store entry, written into `out`; returns their paths."""
    out = Path(out)
    paths = [out / 'manifest.json']
    shutil.copyfile(Path(entry) / 'manifest.json', paths[0])
    for variant, each in sorted(record['variants'].items()):
        path = out / f'{variant}.tar.gz'
        with tarfile.open(path, 'w:gz') as archive:
            for artifact in each['artifacts']:
                info = archive.gettarinfo(str(Path(entry) / artifact['path']), arcname=artifact['path'])
                info.uid = info.gid = 0
                info.uname = info.gname = ''
                info.mtime = 0
                with open(Path(entry) / artifact['path'], 'rb') as file:
                    archive.addfile(info, file)
        paths.append(path)
    return paths


def read(url):
    if '://' not in url:
        return Path(url).read_bytes()
    with urllib.request.urlopen(url, timeout=600) as answer:
        return answer.read()


def fetch(build_key, store_dir=None):
    """The release of `build_key` into the store, checked; returns the entry. A key already there is kept."""
    if not store.KEY.fullmatch(build_key):
        raise store.Refused(f'fetch takes a whole key (64 hex digits): {build_key}')
    root = Path(store_dir or store.kernel())
    if (root / build_key / 'manifest.json').is_file():
        return root / build_key
    base = f'{BASE.rstrip("/")}/{tag(build_key)}'
    try:
        record = json.loads(read(f'{base}/manifest.json'))
    except Exception as failure:
        raise store.Refused(f'no release of {build_key[:12]} at {base}: {failure}') from None
    if record.get('schema') != 1 or record.get('kind') != 'kernel' or record.get('key') != build_key:
        raise store.Refused(f'the release {tag(build_key)} holds another build\'s manifest')
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f'.{build_key[:12]}-fetch-', dir=root))
    try:
        for variant, each in sorted(record['variants'].items()):
            listed = {a['path']: a for a in each['artifacts']}
            with tarfile.open(fileobj=io.BytesIO(read(f'{base}/{variant}.tar.gz')), mode='r:gz') as archive:
                members = archive.getmembers()
                if sorted(m.name for m in members) != sorted(listed) or not all(m.isfile() for m in members):
                    raise store.Refused(f'{variant}.tar.gz does not hold exactly the files the manifest lists')
                for member in members:
                    target = work / member.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as source, open(target, 'wb') as sink:
                        shutil.copyfileobj(source, sink)
            for path, artifact in listed.items():
                if (work / path).stat().st_size != artifact['bytes'] or store.sha256(work / path) != artifact['sha256']:
                    raise store.Refused(f'{path} in the release is not the file the manifest records')
        return store.publish(work, record, root)
    finally:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)


def publish(name, remote='origin', source=None):
    """The store build `name` (key or commit) as a GitHub release; returns the tag. Every variant is
    checked against its manifest first. The tag is pushed to `remote`; `gh` makes the release."""
    entry = store.resolve(name)
    record = None
    for variant in store.json_variants(entry):
        _, record = store.require(entry.name, variant)
    build_key, commit = record['key'], record['source']['commit']
    name_of_tag = tag(build_key)
    git = ['git', '-C', str(source)] if source else ['git']
    subprocess.run([*git, 'push', '--no-verify', remote, f'{commit}:refs/tags/{name_of_tag}'], check=True)
    with tempfile.TemporaryDirectory() as out:
        files = [str(p) for p in assets(entry, record, out)]
        notes = (f'Kernel build {build_key} of commit {commit} ({record["source"]["upstream"]} with this '
                 f'branch\'s commits), variants {", ".join(sorted(record["variants"]))}. Each file\'s SHA-256 is in '
                 f'manifest.json; `uv run --project xz xzk fetch {build_key}` takes it into a store and checks it.')
        subprocess.run(['gh', 'release', 'create', name_of_tag, *files, '--repo', REPOSITORY,
                        '--title', f'Kernel {build_key[:12]}', '--notes', notes, '--verify-tag'], check=True)
    return name_of_tag


def releases_matching(inputs):
    """The published manifests whose source inputs are `inputs` (the commit's tree without xzk's files)."""
    request = urllib.request.Request(f'https://api.github.com/repos/{REPOSITORY}/releases?per_page=100',
                                     headers={'Accept': 'application/vnd.github+json'})
    if os.environ.get('GITHUB_TOKEN'):
        request.add_header('Authorization', f'Bearer {os.environ["GITHUB_TOKEN"]}')
    with urllib.request.urlopen(request, timeout=60) as answer:
        listed = json.loads(answer.read())
    found = []
    for item in listed:
        if not item.get('tag_name', '').startswith('kernel-'):
            continue
        asset = next((a for a in item.get('assets', []) if a['name'] == 'manifest.json'), None)
        if asset is None:
            continue
        record = json.loads(read(asset['browser_download_url']))
        if record.get('source', {}).get('inputs') == inputs:
            found.append(record)
    return found


def reproduce(out, inputs):
    """Compare a build's output directory (build.sh's OUT) with every published build of the same inputs:
    [(key, variant, file, 'same'|'differs'|'missing')]."""
    results = []
    for record in releases_matching(inputs):
        for variant, each in sorted(record['variants'].items()):
            for artifact in each['artifacts']:
                path = Path(out) / artifact['path']
                state = 'missing' if not path.is_file() else ('same' if store.sha256(path) == artifact['sha256'] else 'differs')
                results.append((record['key'], variant, artifact['path'], state))
    return results
