# SPDX-License-Identifier: GPL-2.0-only
"""The kernel store: one build per set of inputs, each written once, with a manifest.

    $ZLKTR_BUILD_DIR/kernel/<key>/manifest.json
    $ZLKTR_BUILD_DIR/kernel/<key>/<variant>/zImage, config, System.map, version.txt,
                               imx6q-xdj-xz.dtb, imx6q-xdj-xz-emu.dtb, drivers.json
                               (utility also: the diagnostic and emulator diagnostic trees; recovery also: its two diagnostic trees)
    $ZLKTR_BUILD_DIR/kernel/by-commit/<commit> -> ../<key>

The key is the SHA-256 of the build's inputs, the build image's digest and the variant list, all
known before anything is built. The inputs are the commit's tree without xzk's own files (TOOLING),
so a change to this tool or its documentation never makes a new key for the same kernel. The image
fixes the compiler; its version text is recorded in the manifest and must be the same in every
variant. Only a clean tree is built into the store.

A consumer names a key or a commit and is refused unless the manifest says that key, the source was
not modified, and every artifact it uses has the manifest's hash. Nothing is found by "latest".
"""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path


def build_directory():
    """The machine's build directory: $ZLKTR_BUILD_DIR, an absolute directory that is there.
    Never defaulted: a build directory of one checkout's own holds outputs no other sees. The
    umbrella's tools/env names it from the machine's setting (git config zlktr.build)."""
    named = os.environ.get('ZLKTR_BUILD_DIR')
    if not named:
        raise Refused('no build directory is named: run this through the umbrella\'s tools/env (it reads the machine\'s '
                      'git config zlktr.build), or set ZLKTR_BUILD_DIR to an absolute directory for this command')
    path = Path(named)
    if not path.is_absolute():
        raise Refused(f'ZLKTR_BUILD_DIR must be an absolute directory: {named}')
    if not path.is_dir():
        raise Refused(f'ZLKTR_BUILD_DIR names {named}, which is not a directory (the umbrella\'s tools/prepare-machine makes it on a new host)')
    return path


def kernel():
    """The store of builds: kernel/ in the build directory (or STORE, when a test names one)."""
    return Path(STORE) if STORE else build_directory() / 'kernel'


STORE = None
VARIANTS = ('release', 'utility', 'recovery')
# The output files every variant has, and their kinds (the kernel has no module support: nothing else).
KINDS = {'zImage': 'kernel', 'config': 'kernel-config', 'System.map': 'system-map', 'version.txt': 'version',
         'imx6q-xdj-xz.dtb': 'hardware-tree', 'imx6q-xdj-xz-emu.dtb': 'emulator-tree', 'drivers.json': 'drivers'}
# The further files one variant has, required there and absent from the others.
VARIANT_KINDS = {'utility': {'imx6q-xdj-xz-diagnostic.dtb': 'diagnostic-tree',
                             'imx6q-xdj-xz-emu-diagnostic.dtb': 'emulator-diagnostic-tree'},
                 'recovery': {'imx6q-xdj-xz-recovery-diagnostic.dtb': 'recovery-diagnostic-tree',
                              'imx6q-xdj-xz-emu-recovery-diagnostic.dtb': 'emulator-recovery-diagnostic-tree'}}
KEY = re.compile(r'[0-9a-f]{64}')
HEX = re.compile(r'[0-9a-f]{7,64}')
# xzk's own files and the documentation: not inputs of the kernel build. A path ending in `/`
# covers its directory; any other is that one file (the root README.md, not every README.md)
TOOLING = ('xz/src/', 'xz/tests/', 'xz/pyproject.toml', 'xz/uv.lock', 'xz/.gitignore', 'xz/README.md', 'xz/docs/',
           'AGENTS.md', 'CLAUDE.md', 'README.md', '.github/')


def tooling(path):
    return any(path.startswith(t) if t.endswith('/') else path == t for t in TOOLING)


def inputs(listing):
    """The SHA-256 of a `git ls-tree -r --full-tree` listing without xzk's own files."""
    kept = [line for line in listing.splitlines() if not tooling(line.split('\t', 1)[1])]
    return hashlib.sha256('\n'.join(kept).encode()).hexdigest()


class Refused(Exception):
    """Something the store does not give or take; the text says why."""


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        for block in iter(lambda: file.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def key(tree, image, variants):
    """The store key of a build: what it is built from, all known before it is built."""
    if not KEY.fullmatch(tree):
        raise Refused(f'not an input digest: {tree}')
    unknown = [v for v in variants if v not in VARIANTS]
    if unknown or not variants:
        raise Refused(f'unknown variant(s): {", ".join(unknown) or "none given"}')
    text = json.dumps({'inputs': tree, 'image': image, 'variants': sorted(variants)}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def artifacts(directory, variant):
    """[{path, kind, bytes, sha256}] of one variant's outputs; refused when a required file is missing."""
    base = Path(directory) / variant
    kinds = KINDS | VARIANT_KINDS.get(variant, {})
    missing = [name for name in kinds if not (base / name).is_file()]
    if missing:
        raise Refused(f'{variant}: the build left no {", ".join(missing)}')
    found = list(kinds.items())
    return [dict(path=f'{variant}/{name}', kind=kind, bytes=(base / name).stat().st_size, sha256=sha256(base / name))
            for name, kind in found]


def manifest(directory, *, build_key, commit, tree, branch, upstream, image, variants, holder):
    """The manifest of a finished build in `directory`, checked against what the build left."""
    toolchain = (Path(directory) / 'toolchain.txt').read_text().strip() if (Path(directory) / 'toolchain.txt').is_file() else ''
    if not toolchain:
        raise Refused('the build left no toolchain.txt (CONFIG_CC_VERSION_TEXT)')
    each = {}
    for variant in variants:
        config = (Path(directory) / variant / 'config')
        cc = next((line.split('=', 1)[1].strip('"') for line in config.read_text().splitlines()
                   if line.startswith('CONFIG_CC_VERSION_TEXT=')), None) if config.is_file() else None
        if cc != toolchain:
            raise Refused(f'{variant} was built by "{cc}", not the toolchain.txt compiler "{toolchain}"')
        each[variant] = dict(release=(Path(directory) / variant / 'version.txt').read_text().strip(),
                             artifacts=artifacts(directory, variant))
    return dict(schema=1, kind='kernel', key=build_key,
                source=dict(commit=commit, inputs=tree, branch=branch, upstream=upstream, modified=False),
                toolchain=dict(image=image, compiler=toolchain),
                built=dict(by=holder, reproducible=True, source_date_epoch=0), variants=each)


def publish(directory, record, store=None):
    """Move a finished build into the store under its key, once; link its commit to it. Returns the entry."""
    store = Path(store or kernel())
    target = store / record['key']
    (Path(directory) / 'manifest.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    try:
        os.rename(directory, target)
    except OSError:
        if not target.exists():
            raise
        # another build of the same key was first
        if not (target / 'manifest.json').is_file():
            raise Refused(f'{target} is there with no manifest: no build of xzk\'s. Look at it, move it away, and build again') from None
        shutil.rmtree(directory, ignore_errors=True)      # what is not this user's to remove is the caller's
    link(record['source']['commit'], record['key'], store)
    return target


def link(commit, build_key, store=None):
    """by-commit/<commit> -> <key>: a commit whose inputs have a build names that build."""
    links = Path(store or kernel()) / 'by-commit'
    links.mkdir(exist_ok=True)
    temporary = links / f'.{commit}.{os.getpid()}'
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(Path('..') / build_key)
    os.replace(temporary, links / commit)


def resolve(name, store=None):
    """The store entry a key or a commit names, whole or by a prefix of at least 7 hex digits that fits
    exactly one entry."""
    store = Path(store or kernel())
    if not HEX.fullmatch(name):
        raise Refused(f'not a key or a commit: {name}')
    entries = {p.resolve() for p in store.iterdir() if KEY.fullmatch(p.name) and p.name.startswith(name)} if store.is_dir() else set()
    links = store / 'by-commit'
    entries |= {p.resolve() for p in links.iterdir() if p.name.startswith(name)} if links.is_dir() else set()
    if len(entries) != 1:
        raise Refused(f'{name}: {"neither a key nor a commit of a build" if not entries else "fits more than one build"} in the store')
    entry = entries.pop()
    if not (entry / 'manifest.json').is_file():
        raise Refused(f'{name}: no build in the store')
    return entry


def json_variants(entry):
    """The variants a store entry's manifest lists."""
    return sorted(json.loads((Path(entry) / 'manifest.json').read_text())['variants'])


def require(name, variant, names=(), store=None):
    """(entry, manifest) after the consumer's checks: the manifest names its own key, the source was not
    modified, and each artifact used (all of the variant's, by default) has the manifest's hash."""
    entry = resolve(name, store)
    record = json.loads((entry / 'manifest.json').read_text())
    if record.get('schema') != 1 or record.get('kind') != 'kernel' or record.get('key') != entry.name:
        raise Refused(f'{entry}: the manifest is not this entry\'s')
    if record['source']['modified']:
        raise Refused(f'{entry}: built from a modified tree')
    if variant not in record['variants']:
        raise Refused(f'{entry.name[:12]} has no {variant} variant (it has {", ".join(record["variants"])})')
    listed = {a['path'].split('/', 1)[1]: a for a in record['variants'][variant]['artifacts']}
    wanted = list(names) or list(listed)
    for item in wanted:
        artifact = listed.get(item)
        if artifact is None:
            raise Refused(f'{variant} has no {item}')
        path = entry / artifact['path']
        if not path.is_file() or path.stat().st_size != artifact['bytes'] or sha256(path) != artifact['sha256']:
            raise Refused(f'{path} is not the file the manifest records')
    return entry, record
