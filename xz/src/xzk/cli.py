# SPDX-License-Identifier: GPL-2.0-only
"""xzk: the XDJ-XZ kernel's builds.

    xzk build [--variants V ...] [--fresh]  build this checkout's commit into the store; prints the key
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
import shutil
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
# build's container, of which there is one, by name, started under the kernel-build lease. On
# a virtualized host they are Docker volumes, where the compiler's file traffic stays inside
# the virtual machine; elsewhere they are directories of the machine's build directory,
# beside the kernel store.
KEPT_SOURCE, KEPT_OBJECTS = 'xz-kbuild-src', 'xz-kbuild-obj'
# The build's container. A build that was killed can leave its container compiling on the
# kept directories with the lease already free; the next build, holding the lease, removes
# whatever has this name before it starts its own.
CONTAINER = 'xz-kbuild'
STAGING = 'staging-'      # in kernel-work: a build's archive of its commit, named by xzk's process


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def container():
    """Whether a build's container exists, running or not."""
    try:
        return bool(subprocess.run(['docker', 'ps', '-aq', '--filter', f'name=^{CONTAINER}$'], capture_output=True, text=True).stdout.strip())
    except OSError:
        return False                             # no Docker here: no container, and the build itself says so next


def staged():
    """This xzk's own directory in kernel-work, for the length of one build: the commit's archive and the container's id."""
    return store.kernel().with_name('kernel-work') / f'{STAGING}{os.getpid()}'


@contextmanager
def build_mounts(commit, digest, *, virtualized, fresh=False, part=True):
    """The container's mounts and command for a build of commit in the image digest: the
    store's archive of the commit, the kept source directory brought to that archive by
    content and the kept objects, emptied unless that image made them (xzk/kept.py). Nothing
    of the checkout's source is mounted: the build's source is the commit; kept.py is this
    xzk's own, tooling outside the key. `fresh` empties both kept directories first.

    With `part`, and a commit the store remembers the kept source was last sent, the archive is
    only what differs from that commit; kept.py takes it only if the directory itself says that
    commit, and otherwise ends with kept.NOT_AT_BASE, at which run_build sends the whole."""
    source.hold(commit, SOURCE)
    work = store.kernel().with_name('kernel-work')
    work.mkdir(exist_ok=True)
    if virtualized:
        kept_source, kept_objects = KEPT_SOURCE, KEPT_OBJECTS
    else:
        kept_source, kept_objects = work / 'src', work / 'kobj'
        for directory in (kept_source, kept_objects):
            directory.mkdir(exist_ok=True)
    # the source's record of its commit goes first: an emptying that dies leaves a directory that claims none
    steps = [f'rm -f /src/{kept.COMMIT}', 'find /src /kobj -mindepth 1 -delete'] if fresh else []
    # an archive left by an xzk that was killed is the whole kernel, and nothing else removes it
    # (not while a build's container exists: one whose xzk alone was killed still reads its archive)
    staging = staged()
    running = container()
    for left in work.glob(f'{STAGING}*'):
        process = left.name.removeprefix(STAGING)
        if left == staging or not running and not (process.isdecimal() and alive(int(process))):
            shutil.rmtree(left, ignore_errors=True)      # its own name too: left by an earlier process of this number
    staging.mkdir()
    try:
        archive, removed = staging / 'source.tar', staging / 'removed'
        base = source.kept() if part and not fresh else None
        gone = source.part(base, commit, archive) if base else None
        mounts, bring = [f'{archive}:/source.tar:ro'], f'python3 /kept.py /source.tar /src /kobj {digest} {commit}'
        if gone is None:
            source.archive(commit, archive)
        else:
            removed.write_bytes(b''.join(os.fsencode(name) + b'\0' for name in gone))
            mounts.append(f'{removed}:/removed:ro')
            bring += f' {base} /removed'
        source.kept(commit)
        steps += [bring, 'exec sh /src/xz/build.sh']
        yield [*mounts, f'{Path(kept.__file__).resolve()}:/kept.py:ro',
               f'{kept_source}:/src', f'{kept_objects}:/kobj'], ['sh', '-ec', ' && '.join(steps)]
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def processors(has=None):
    """Docker's arguments for the job cap $ZLKTR_BUILD_JOBS names, if it names one: the
    container is given that many processors, which is what build.sh's `nproc` then counts,
    and never more than Docker has (`has`), which it would refuse. The umbrella's tools/wide
    sets the cap beside other use of the host."""
    named = os.environ.get('ZLKTR_BUILD_JOBS')
    if not named:
        return []
    if not (named.isascii() and named.isdecimal()) or int(named) < 1:
        raise store.Refused(f'ZLKTR_BUILD_JOBS names {named}, which is not a count of jobs')
    count = min(int(named), has or int(named))
    return ['--cpuset-cpus', '0' if count == 1 else f'0-{count - 1}']


def dockers_processors():
    """How many processors Docker has (its virtual machine's, on a virtualized host); None when it does not say."""
    said = subprocess.run(['docker', 'info', '--format', '{{.NCPU}}'], capture_output=True, text=True).stdout.strip()
    return int(said) if said.isdecimal() and int(said) else None


def build_line(out, variants, build_key, digest, mounts, command, has=None):
    """The command of a build: under the kernel-build lease, whatever container a killed build
    left is removed, then the build's own is started by name. It has an init that passes a
    signal to every process in it, so an interrupt that ends `docker run` ends the build (an
    init that signals the shell alone leaves make compiling: seen, 2026-12-25); its id is
    left in this xzk's staging directory. Under the umbrella's tools/wide it carries that
    wrapper's label ($ZLKTR_WIDE), by which it is paused for a timed run."""
    run = ['--rm', '--init', '-e', 'TINI_KILL_PROCESS_GROUP=1', '--name', CONTAINER, '--cidfile', str(staged() / 'cid'),
           *processors(has)]
    if os.environ.get('ZLKTR_WIDE'):
        run += ['--label', f"zlktr.wide={os.environ['ZLKTR_WIDE']}"]
    for mount in [f'{out}:/out', *mounts]:
        run += ['-v', mount]
    run += ['-e', f'VARIANTS={" ".join(variants)}', '-e', 'OUT=/out', '-e', 'KOBJ=/kobj', digest, *command]
    return [str(xs()), 'lease', 'run', 'kernel-build', '--for', f'xzk build {build_key[:12]}', '--',
            'sh', '-c', f'docker rm -f {CONTAINER} >/dev/null 2>&1; exec docker run "$@"', 'sh', *run]


def run_build(out, variants, build_key, digest, commit, fresh=False):
    """xz/build.sh in the build image, writing into out under the kernel-build lease."""
    for part in (True, False):
        with build_mounts(commit, digest, virtualized=sys.platform == 'darwin', fresh=fresh, part=part) as (mounts, command):
            try:
                done = subprocess.run(build_line(out, variants, build_key, digest, mounts, command, dockers_processors()))
            except BaseException:
                # interrupted: the lease is gone with its process, so the container, by its own id, goes too
                cid = staged() / 'cid'
                if cid.is_file() and cid.read_text().strip():
                    subprocess.run(['docker', 'rm', '-f', cid.read_text().strip()], capture_output=True)
                raise
            sent_part = any(mount.endswith(':/removed:ro') for mount in mounts)
        # the kept source was not at the commit the part was made from: the same build, the whole archive
        # (the lease was given back between the two: another holder may have it, and the build then ends 75)
        if not (sent_part and done.returncode == kept.NOT_AT_BASE):
            break
    if done.returncode == 75:
        raise store.Refused('nothing was built: the kernel-build lease was refused (exit 75), and the line above says why')
    if done.returncode == 125:
        raise store.Refused('Docker did not start the build\'s container (exit 125): its own message is above')
    if done.returncode == 137:
        raise store.Refused('the build\'s container was killed (exit 137): removed by another build started under the same lease, '
                            'or out of memory')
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
    processors()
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
    built.add_argument('--fresh', action='store_true', help='empty the kept source and object directories first, when a build is made: a key already in the store builds nothing')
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
