# SPDX-License-Identifier: GPL-2.0-only
"""xzk: the XDJ-XZ kernel's builds.

    xzk build [--variants V ...]            build this checkout's commit into the store; prints the key
    xzk key [COMMIT] [--variants V ...]      the key a build would have; builds nothing
    xzk path KEY|COMMIT VARIANT             the variant's directory, after the consumer's checks
    xzk require KEY|COMMIT VARIANT [FILE ...]   the consumer's checks alone: exit 0, or 1 and why
    xzk publish KEY|COMMIT                  the build as a GitHub release of ZLKTR-Linux (tag kernel-<key12>)
    xzk fetch KEY                           a published build into the store, every file checked
    xzk reproduce OUT                       build.sh's OUT against every published build of this commit's inputs

A build runs xz/build.sh in the build image (xz/kbuild.Dockerfile), under zlktr-services' kernel-build
lease, into a temporary directory in the store, which becomes the entry once its manifest is written.
xz/build.sh is given VARIANTS and OUT, and writes OUT/<variant>/... and OUT/toolchain.txt.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from xzk import kept, release, source, store

SOURCE = Path(os.environ.get("XZK_SOURCE", Path(__file__).resolve().parents[3]))
IMAGE_TAG = 'xz-kbuild'


def git(*args):
    return subprocess.run(['git', '-C', str(SOURCE), *args], capture_output=True, text=True, check=True).stdout.strip()


def services():
    """The zlktr-services checkout: $ZLKTR_SERVICES_DIR; else, in the ZLKTR umbrella, its submodule beside this one
    (the superproject git names); else the checkout beside this repository's main checkout (found through git's
    common directory, so a worktree finds it too)."""
    if os.environ.get('ZLKTR_SERVICES_DIR'):
        return Path(os.environ['ZLKTR_SERVICES_DIR'])
    umbrella = git('rev-parse', '--show-superproject-working-tree')
    if umbrella:
        return Path(umbrella) / 'zlktr-services'
    return Path(git('rev-parse', '--path-format=absolute', '--git-common-dir')).parent.parent / 'zlktr-services'


def xs():
    """zlktr-services' xs, for the kernel-build lease. A checkout whose environment is not synced is refused with
    the command that syncs it, which touches nothing else."""
    command = services() / '.venv' / 'bin' / 'xs'
    if not command.is_file():
        raise store.Refused(f'{services()} has no synced environment, and its xs takes the lease: '
                            f'(cd {services()} && uv sync --locked)')
    return command


def image():
    """The build image's digest: built from xz/kbuild.Dockerfile (cached after the first time)."""
    done = subprocess.run(['docker', 'build', '-q', '-t', IMAGE_TAG, '-f', str(SOURCE / 'xz' / 'kbuild.Dockerfile'), str(SOURCE / 'xz')],
                          capture_output=True, text=True)
    if done.returncode:
        raise store.Refused(f'the build image did not build: {done.stderr.strip()[-300:]}')
    return done.stdout.strip()


# The source and object directories a build keeps for the next, so that a build compiles what
# changed and not the whole kernel. One user at a time: they are written only inside the
# container, which runs under the kernel-build lease. On a virtualized host they are Docker
# volumes, where the compiler's file traffic stays inside the virtual machine; elsewhere they
# are directories of the machine's build directory, beside the kernel store.
KEPT_SOURCE, KEPT_OBJECTS = 'xz-kbuild-src', 'xz-kbuild-obj'


@contextmanager
def build_mounts(commit, *, virtualized, fresh=False):
    """The container's mounts and command for a build of commit: the store's archive of it,
    the kept source directory brought to that archive by content (xzk/kept.py) and the kept
    objects. The checkout is never mounted: the build's source is the commit. `fresh` empties
    both kept directories first."""
    source.hold(commit, SOURCE)
    work = store.kernel().with_name('kernel-work')
    work.mkdir(exist_ok=True)
    if virtualized:
        kept_source, kept_objects = KEPT_SOURCE, KEPT_OBJECTS
    else:
        kept_source, kept_objects = work / 'src', work / 'kobj'
        for directory in (kept_source, kept_objects):
            directory.mkdir(exist_ok=True)
    steps = ['find /src /kobj -mindepth 1 -delete'] if fresh else []
    steps += ['python3 /kept.py /source.tar /src', 'exec sh /src/xz/build.sh']
    with tempfile.TemporaryDirectory(dir=work) as staging:
        archive = Path(staging) / 'source.tar'
        source.archive(commit, archive)
        yield [f'{archive}:/source.tar:ro', f'{Path(kept.__file__).resolve()}:/kept.py:ro',
               f'{kept_source}:/src', f'{kept_objects}:/kobj'], ['sh', '-ec', ' && '.join(steps)]


def processors():
    """Docker's arguments for the job cap $ZLKTR_BUILD_JOBS names, if it names one: the
    container is given that many processors, which is what build.sh's `nproc` then counts.
    The umbrella's tools set it while a timed run holds the emulator or the unit is held."""
    named = os.environ.get('ZLKTR_BUILD_JOBS')
    if not named:
        return []
    if not named.isdecimal() or int(named) < 1:
        raise store.Refused(f'ZLKTR_BUILD_JOBS names {named}, which is not a count of jobs')
    return ['--cpuset-cpus', '0' if int(named) == 1 else f'0-{int(named) - 1}']


def run_build(out, variants, build_key, digest, commit, fresh=False):
    """xz/build.sh in the build image, writing into out under the kernel-build lease."""
    with build_mounts(commit, virtualized=sys.platform == 'darwin', fresh=fresh) as (mounts, command):
        line = [str(xs()), 'lease', 'run', 'kernel-build', '--for', f'xzk build {build_key[:12]}', '--',
                'docker', 'run', '--rm', *processors(), '-v', f'{out}:/out']
        for mount in mounts:
            line.extend(['-v', mount])
        line.extend(['-e', f'VARIANTS={" ".join(variants)}', '-e', 'OUT=/out', '-e', 'KOBJ=/kobj', digest, *command])
        done = subprocess.run(line)
    if done.returncode == 75:
        raise store.Refused('another holder has the kernel-build lease: xs lease status says who')
    if done.returncode:
        raise store.Refused(f'xz/build.sh failed (exit {done.returncode})')


def upstream_version(commit):
    """Read the committed kernel version even in a shallow checkout without tags."""
    fields = dict(re.findall(r'^(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)[ \t]*=[ \t]*(.*)$',
                             git('show', f'{commit}:Makefile'), re.MULTILINE))
    try:
        version = [str(int(fields[key])) for key in ('VERSION', 'PATCHLEVEL', 'SUBLEVEL')]
    except (KeyError, ValueError) as error:
        raise store.Refused('invalid kernel version in Makefile') from error
    return 'v' + '.'.join(version) + fields.get('EXTRAVERSION', '').strip()


def build(variants, fresh=False):
    if git('status', '--porcelain'):
        raise store.Refused('the checkout has changes: only a clean tree is built into the store')
    # refused here, before anything is made: no build directory named, a Services that cannot take the lease
    kernels = store.kernel()
    xs()
    commit, digest = git('rev-parse', 'HEAD'), image()
    tree = store.inputs(git('ls-tree', '-r', '--full-tree', commit))
    build_key = store.key(tree, digest, variants)
    if (kernels / build_key / 'manifest.json').is_file():
        store.link(commit, build_key)        # the same inputs at another commit: that commit names the build too
        return build_key, False
    upstream = upstream_version(commit)
    kernels.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=f'.{build_key[:12]}-', dir=kernels))
    try:
        run_build(out, variants, build_key, digest, commit, fresh)
        record = store.manifest(out, build_key=build_key, commit=commit, tree=tree, branch=git('rev-parse', '--abbrev-ref', 'HEAD'),
                                upstream=upstream, image=digest, variants=variants,
                                holder=os.environ.get('ZLKTR_HOLDER', 'unnamed'))
        store.publish(out, record)
    finally:
        if out.exists():
            subprocess.run(['rm', '-rf', str(out)], check=False)
    return build_key, True


def main(argv=None):
    parser = argparse.ArgumentParser(prog='xzk', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = parser.add_subparsers(dest='verb', required=True)
    built = verbs.add_parser('build', help='build this checkout into the store')
    built.add_argument('--variants', nargs='+', default=list(store.VARIANTS), choices=store.VARIANTS)
    built.add_argument('--fresh', action='store_true', help='empty the kept source and object directories first')
    keyed = verbs.add_parser('key', help='the key a build would have')
    keyed.add_argument('commit', nargs='?')
    keyed.add_argument('--variants', nargs='+', default=list(store.VARIANTS), choices=store.VARIANTS)
    for name in ('path', 'require'):
        sub = verbs.add_parser(name)
        sub.add_argument('name', help='a store key or a commit')
        sub.add_argument('variant', choices=store.VARIANTS)
        if name == 'require':
            sub.add_argument('files', nargs='*', help='only these files of the variant (default: all)')
    published = verbs.add_parser('publish', help='a build as a GitHub release')
    published.add_argument('name', help='a store key or a commit')
    fetched = verbs.add_parser('fetch', help='a published build into the store')
    fetched.add_argument('key', help='the whole key')
    again = verbs.add_parser('reproduce', help="a build's output against the published builds of the same inputs")
    again.add_argument('out', help="build.sh's OUT directory")
    args = parser.parse_args(argv)
    try:
        if args.verb == 'build':
            build_key, made = build(args.variants, args.fresh)
            print(build_key if made else f'{build_key} (already in the store)')
        elif args.verb == 'key':
            listing = git('ls-tree', '-r', '--full-tree', git('rev-parse', args.commit or 'HEAD'))
            print(store.key(store.inputs(listing), image(), args.variants))
        elif args.verb == 'publish':
            print(release.publish(args.name, source=SOURCE))
        elif args.verb == 'fetch':
            print(release.fetch(args.key))
        elif args.verb == 'reproduce':
            inputs = store.inputs(git('ls-tree', '-r', '--full-tree', git('rev-parse', 'HEAD')))
            results = release.reproduce(args.out, inputs)
            for build_key, _, path, state in results:
                print(f'{build_key[:12]} {path}: {state}')
            if not results:
                print(f'no published build has these inputs ({inputs[:12]}): nothing to compare')
            if any(state != 'same' for *_, state in results):
                raise store.Refused('a file differs from the published build of the same inputs')
        elif args.verb == 'path':
            entry, _ = store.require(args.name, args.variant)
            print(entry / args.variant)
        else:
            store.require(args.name, args.variant, args.files)
    except store.Refused as refusal:
        print(f'xzk: {refusal}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
