# SPDX-License-Identifier: GPL-2.0-only
"""xzk: the XDJ-XZ kernel's builds.

    xzk build [--variants V ...] [--fresh]  build this checkout's commit into the store; prints the key
    xzk key [COMMIT] [--variants V ...]      the key a build would have; builds nothing
    xzk path KEY|COMMIT VARIANT             the variant's directory, after the consumer's checks
    xzk require KEY|COMMIT VARIANT [FILE ...]   the consumer's checks alone: exit 0, or 1 and why
    xzk publish KEY|COMMIT                  the build as a GitHub release of ZLKTR-Linux (tag kernel-<key12>)
    xzk fetch KEY                           a published build into the store, every file checked
    xzk reproduce OUT                       build.sh's OUT against every published build of this commit's inputs

A build runs xz/build.sh in the build image (xz/kbuild.Dockerfile), into a temporary
directory in the store, which becomes the entry once its manifest is written. It starts at once,
whatever else builds, but for a wait while another writes its commit to the store of commits.
xz/build.sh is given VARIANTS and OUT, and writes OUT/<variant>/... and OUT/toolchain.txt.
"""
import argparse
import itertools
import os
import re
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from xzk import kept, release, source, store

SOURCE = Path(os.environ.get("XZK_SOURCE", Path(__file__).resolve().parents[3]))
IMAGE_TAG = 'xz-kbuild'


def git(*args):
    return subprocess.run(['git', '-C', str(SOURCE), *args], capture_output=True, text=True, check=True).stdout.strip()


def image():
    """The build image's digest: built from xz/kbuild.Dockerfile (cached after the first time)."""
    done = subprocess.run(['docker', 'build', '-q', '-t', IMAGE_TAG, '-f', str(SOURCE / 'xz' / 'kbuild.Dockerfile'), str(SOURCE / 'xz')],
                          capture_output=True, text=True)
    if done.returncode:
        raise store.Refused(f'the build image did not build: {done.stderr.strip()[-300:]}')
    return done.stdout.strip()


# The source and object directories a build keeps for the next, so that a build compiles what
# changed and not the whole kernel. They are numbered pairs, each with one user at a time: the
# container of that number, for Docker gives a name to one container only. A build takes the
# first number whose name it gets, so it never waits for another. On a virtualized host a pair
# is two Docker volumes, where the compiler's file traffic stays inside the virtual machine;
# elsewhere two directories of the machine's build directory, beside the kernel store.
CONTAINER = 'xz-kbuild-'  # and its number
ENDS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
BUILDER = 'xzk.builder'   # the container's label: the process of the xzk that made it
STAGING = 'build-'        # in kernel-work: what a build gives its container, named by xzk's process (`staging-` was an older xzk's, which removes each it finds)
ROOM = 8 * 10**9          # bytes free before a build: its archive, a new pair of kept directories and its output
OUTPUT = re.compile(r'\.[0-9a-f]{12}-([0-9]+-\w*)')      # in the store: a build's output until it is whole, named by both


def docker(*args):
    return subprocess.run(['docker', *args], capture_output=True, text=True)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def started(pid):
    """When a process started, as one word, or '' when that cannot be read. A process number is
    used again; a number and its start are not. On Linux the kernel's own count, since what ps
    makes of it can move by a second."""
    try:
        boot = Path('/proc/sys/kernel/random/boot_id').read_text()[:8]
        return boot + Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[19]
    except OSError:
        try:
            said = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True, text=True, env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'})
        except OSError:
            return ''
        return re.sub(r'\W+', '', said.stdout)


def this():
    """This xzk, as its container's label and its directories name it."""
    return f'{os.getpid()}-{started(os.getpid())}'


def left(process):
    """Whether what this process made is left over: it is gone. One whose start cannot be read, now or when it named itself, is taken for alive."""
    pid, _, start = process.partition('-')
    return not (pid.isdecimal() and alive(int(pid)) and (not start or started(int(pid)) in (start, '')))


def end(container):
    """End a container and remove it. First asked to, so that make takes back the file it is in
    the middle of: a kept object cut short would pass for a whole one in the next build."""
    try:
        docker('stop', '-t', '10', container)
    finally:                    # a signal that ends this xzk cuts that wait short: asked again, which is nothing once it has stopped
        docker('stop', '-t', '10', container)
        docker('rm', '-f', container)


def discard(out, digest):
    """Remove a build's output directory. Where Docker runs as root its files are root's: then a container empties it."""
    shutil.rmtree(out, ignore_errors=True)
    if out.exists():
        docker('run', '--rm', '-v', f'{out}:/out', digest, 'find', '/out', '-mindepth', '1', '-delete')
        shutil.rmtree(out, ignore_errors=True)


def containers():
    """Every build's container: its id and the process of the xzk that made it. None when Docker does not say."""
    said = docker('ps', '-a', '--filter', f'label={BUILDER}', '--format', f'{{{{.ID}}}} {{{{.Label "{BUILDER}"}}}}')
    return None if said.returncode else [line.partition(' ')[::2] for line in said.stdout.splitlines()]


def clear_left(work, digest):
    """Remove what an xzk that is gone left: its container, which may still compile, by its own id
    so that a number taken again meanwhile is not touched; and only once that is gone its archive,
    the whole kernel, and its output."""
    for container, process in containers() or []:
        if left(process):
            end(container)
    remaining = containers()
    if remaining is None:
        return
    still = {process for _, process in remaining}
    for staging in work.glob(f'{STAGING}*'):
        process = staging.name.removeprefix(STAGING)
        if left(process) and process not in still:
            shutil.rmtree(staging, ignore_errors=True)
    for out in store.kernel().glob('.*'):
        made = OUTPUT.fullmatch(out.name)
        if made and left(made[1]) and made[1] not in still:
            discard(out, digest)


@contextmanager
def staged(digest):
    """This xzk's own directory in kernel-work, for the length of one build: all its container reads from the host."""
    work = store.kernel().with_name('kernel-work')
    work.mkdir(exist_ok=True)
    clear_left(work, digest)
    free = shutil.disk_usage(work).free
    if free < ROOM:
        raise store.Refused(f'{work} has {free / 10**9:.1f} GB free: a build starts with {ROOM // 10**9}')
    staging = work / f'{STAGING}{this()}'
    staging.mkdir()
    try:
        yield staging
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def directories(number, *, virtualized):
    """The kept source and object directories of a number: what Docker mounts."""
    names = [f'{CONTAINER}src-{number}', f'{CONTAINER}obj-{number}']
    if virtualized:
        return names
    made = [store.kernel().with_name('kernel-work') / name for name in names]
    for directory in made:
        directory.mkdir(exist_ok=True)
    return made


def prepare(staging, number, commit, digest, *, fresh=False, part=True):
    """Put into staging what the container of this number runs: the store's archive of the commit,
    and `run`, which brings the kept source directory to that archive by content, empties the kept
    objects unless this image made them (xzk/kept.py) and builds. Nothing of the checkout's source
    is there: the build's source is the commit; kept.py is this xzk's own, tooling outside the key.
    `fresh` empties both kept directories first.

    With `part`, and a commit the store remembers this number's source was last sent, the archive
    is only what differs from that commit; kept.py takes it only if the directory itself says that
    commit, and otherwise ends with kept.NOT_AT_BASE, at which run_build sends the whole. Returns
    whether it is a part."""
    # the source's record of its commit goes first: an emptying that dies leaves a directory that claims none
    steps = [f'rm -f /src/{kept.COMMIT}', 'find /src /kobj -mindepth 1 -delete'] if fresh else []
    # a second try finds the first's files, in a directory its container has seen: none is written over
    for before in staging.iterdir():
        before.unlink()
    base = source.kept(number) if part and not fresh else None
    archive = staging / 'part.tar'
    dropped = source.part(base, commit, archive) if base else None
    if dropped is None:
        archive = staging / 'source.tar'
        source.archive(commit, archive)
    bring = f'python3 /staged/kept.py /staged/{archive.name} /src /kobj {digest} {commit}'
    if dropped is not None:
        (staging / 'removed').write_bytes(b''.join(os.fsencode(name) + b'\0' for name in dropped))
        bring += f' {base} /staged/removed'
    source.kept(number, commit)
    shutil.copyfile(kept.__file__, staging / 'kept.py')
    (staging / 'run').write_text('\n'.join([*steps, bring, 'exec sh /src/xz/build.sh', '']))
    return dropped is not None


def processors(number=1, has=None):
    """Docker's arguments for the job cap $ZLKTR_BUILD_JOBS names, if it names one: the
    container is given that many processors, which is what build.sh's `nproc` then counts,
    and never more than Docker has (`has`), which it would refuse. Builds beside each other
    get different ones while there are enough. The umbrella's tools/wide sets the cap beside
    other use of the host."""
    named = os.environ.get('ZLKTR_BUILD_JOBS')
    if not named:
        return []
    if not (named.isascii() and named.isdecimal()) or int(named) < 1:
        raise store.Refused(f'ZLKTR_BUILD_JOBS names {named}, which is not a count of jobs')
    count = min(int(named), has or int(named))
    first = (number - 1) * count if has else 0
    return ['--cpuset-cpus', ','.join(str((first + n) % (has or count)) for n in range(count))]


def dockers_processors():
    """How many processors Docker has (its virtual machine's, on a virtualized host); None when it does not say."""
    said = docker('info', '--format', '{{.NCPU}}').stdout.strip()
    return int(said) if said.isdecimal() and int(said) else None


def claim(out, variants, staging, digest, *, virtualized):
    """Make this build's container, not started, under the first number that is free. It has an
    init that passes a signal to every process in it, so an interrupt ends the build (an init that
    signals the shell alone leaves make compiling: seen, 2026-12-25). Returns the number and the
    container's id."""
    has = dockers_processors() if os.environ.get('ZLKTR_BUILD_JOBS') else None
    for number in itertools.count(1):
        source_directory, objects = directories(number, virtualized=virtualized)
        made = docker('create', '--init', '-e', 'TINI_KILL_PROCESS_GROUP=1', '--name', f'{CONTAINER}{number}',
                      '--label', f'{BUILDER}={this()}', *processors(number, has),
                      '-v', f'{out}:/out', '-v', f'{staging}:/staged:ro', '-v', f'{source_directory}:/src', '-v', f'{objects}:/kobj',
                      '-e', f'VARIANTS={" ".join(variants)}', '-e', 'OUT=/out', '-e', 'KOBJ=/kobj', digest, 'sh', '-e', '/staged/run')
        if made.returncode == 0:
            return number, made.stdout.strip()
        if 'already in use' not in made.stderr:
            raise store.Refused(f'Docker did not make the build\'s container: {made.stderr.strip()[-400:]}')


def start(container):
    """Run a made container to its end and return its status. Refused when Docker did not start it,
    whose own statuses are not told from the build's."""
    def begun():
        return docker('inspect', '-f', '{{.State.StartedAt}}', container).stdout.strip()
    before = begun()
    status = subprocess.run(['docker', 'start', '-a', container]).returncode
    if status and begun() in (before, ''):
        raise store.Refused("Docker did not start the build's container, or lost it: its own message is above")
    return status


def run_build(out, variants, digest, commit, fresh=False):
    """xz/build.sh in the build image, writing into out, in the kept directories of a number of its own."""
    source.hold(commit, SOURCE)
    with staged(digest) as staging:
        number, container = claim(out, variants, staging, digest, virtualized=sys.platform == 'darwin')
        try:
            if number > 1:
                print(f'xzk: {number - 1} other build{"s" if number > 2 else ""} on this host: this one is in kept directories {number}, '
                      'whole if they are new', file=sys.stderr)
            part = prepare(staging, number, commit, digest, fresh=fresh)
            status = start(container)
            if part and status == kept.NOT_AT_BASE:
                # the kept source was not at the commit the part was made from: the same build, the whole archive
                prepare(staging, number, commit, digest, part=False)
                status = start(container)
        finally:
            end(container)
    if status == 137:
        raise store.Refused('the build\'s container was killed (exit 137): out of memory, or by hand')
    if status:
        raise store.Refused(f'xz/build.sh failed (exit {status})')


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
    # refused here, before anything is made: no build directory named, no count of jobs
    kernels = store.kernel()
    processors()
    commit, digest = git('rev-parse', 'HEAD'), image()
    tree = store.inputs(git('ls-tree', '-r', '--full-tree', commit))
    build_key = store.key(tree, digest, variants)
    if (kernels / build_key / 'manifest.json').is_file():
        store.link(commit, build_key)        # the same inputs at another commit: that commit names the build too
        return build_key, False
    upstream = upstream_version(commit)
    kernels.mkdir(exist_ok=True)
    out = kernels / f'.{build_key[:12]}-{this()}'
    out.mkdir()
    try:
        run_build(out, variants, digest, commit, fresh)
        record = store.manifest(out, build_key=build_key, commit=commit, tree=tree, branch=git('rev-parse', '--abbrev-ref', 'HEAD'),
                                upstream=upstream, image=digest, variants=variants,
                                holder=os.environ.get('ZLKTR_HOLDER', 'unnamed'))
        store.publish(out, record)
    finally:
        if out.exists():
            discard(out, digest)
    return build_key, True


def ended(number, _):
    """End this xzk as a signal asks. What it made is removed on the way out, which a second signal must not cut short."""
    for each in ENDS:
        signal.signal(each, signal.SIG_IGN)
    sys.exit(128 + number)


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
            for number in ENDS:
                if signal.getsignal(number) != signal.SIG_IGN:        # nohup's
                    signal.signal(number, ended)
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
