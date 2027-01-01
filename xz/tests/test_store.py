# SPDX-License-Identifier: GPL-2.0-only
"""The store and xzk with a stand-in build: no Docker, no kernel."""
import errno
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from xzk import cli, release, store
from xzk import source as commits

COMPILER = 'arm-linux-gnueabihf-gcc (Debian 14.2.0-19) 14.2.0'


def fake_build(out, variants):
    for variant in variants:
        base = Path(out) / variant
        base.mkdir(parents=True)
        for name in store.KINDS | store.VARIANT_KINDS.get(variant, {}):
            (base / name).write_text(f'{variant} {name}')
        (base / 'config').write_text(f'CONFIG_ARM=y\nCONFIG_CC_VERSION_TEXT="{COMPILER}"\n')
        (base / 'version.txt').write_text('7.3.4\n')
    (Path(out) / 'toolchain.txt').write_text(COMPILER + '\n')

RUN_BUILD = cli.run_build          # the fixture below puts a stand-in in its place


@pytest.fixture
def source(tmp_path, monkeypatch):
    repo = tmp_path / 'xz-linux'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', '-b', 'xdj-xz/7.3', str(repo)], check=True)
    (repo / 'Makefile').write_text('VERSION = 7\nPATCHLEVEL = 3\nSUBLEVEL = 4\nEXTRAVERSION =\n')
    subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'v7.3.4'], check=True)
    monkeypatch.setattr(cli, 'SOURCE', repo)
    monkeypatch.setattr(store, 'STORE', tmp_path / 'store')
    monkeypatch.setattr(cli, 'image', lambda: 'sha256:' + 'a' * 64)
    calls = []

    def run(out, variants, digest, commit, fresh=False):
        calls.append(variants)
        fake_build(out, variants)
    monkeypatch.setattr(cli, 'run_build', run)
    return repo, calls


def test_a_build_is_published_once_under_its_key_and_its_commit(source, capsys):
    repo, calls = source
    assert cli.main(['build', '--variants', 'utility', 'recovery']) == 0
    build_key = capsys.readouterr().out.strip()
    commit = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    tree = store.inputs(subprocess.run(['git', '-C', str(repo), 'ls-tree', '-r', '--full-tree', commit], capture_output=True, text=True).stdout)
    assert build_key == store.key(tree, 'sha256:' + 'a' * 64, ['recovery', 'utility'])
    record = json.loads((store.STORE / build_key / 'manifest.json').read_text())
    assert record['source'] == {'commit': commit, 'inputs': tree, 'branch': 'xdj-xz/7.3', 'upstream': 'v7.3.4', 'modified': False}
    assert record['toolchain']['compiler'] == COMPILER and set(record['variants']) == {'utility', 'recovery'}
    assert (store.STORE / 'by-commit' / commit).resolve() == (store.STORE / build_key).resolve()
    assert not [p for p in store.STORE.iterdir() if p.name.startswith('.')]
    assert cli.main(['build', '--variants', 'recovery', 'utility']) == 0
    assert 'already in the store' in capsys.readouterr().out and len(calls) == 1


def test_a_consumer_names_a_key_or_commit_and_gets_checked_files(source, capsys):
    repo, _ = source
    cli.main(['build', '--variants', 'utility'])
    build_key = capsys.readouterr().out.strip()
    commit = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    for name in (build_key, build_key[:12], commit, commit[:12]):
        assert cli.main(['path', name, 'utility']) == 0
        assert capsys.readouterr().out.strip() == str(store.STORE / build_key / 'utility')
    assert cli.main(['require', commit, 'utility', 'zImage', 'imx6q-xdj-xz-emu.dtb']) == 0
    assert cli.main(['require', build_key, 'release']) == 1 and 'no release variant' in capsys.readouterr().err
    (store.STORE / build_key / 'utility' / 'zImage').write_text('changed')
    assert cli.main(['require', build_key, 'utility']) == 1 and 'not the file the manifest records' in capsys.readouterr().err
    assert cli.main(['require', build_key, 'utility', 'config']) == 0
    assert cli.main(['path', 'f' * 12, 'utility']) == 1 and 'neither a key nor a commit' in capsys.readouterr().err


def test_only_a_clean_tree_is_built(source, capsys):
    repo, calls = source
    (repo / 'Makefile').write_text('VERSION = 8\n')
    assert cli.main(['build']) == 1 and 'changes' in capsys.readouterr().err and not calls


def test_a_build_that_leaves_less_or_another_compiler_publishes_nothing(source, monkeypatch, capsys):
    repo, _ = source

    def short(out, variants, *rest):
        fake_build(out, variants)
        (Path(out) / variants[0] / 'imx6q-xdj-xz-emu.dtb').unlink()
    monkeypatch.setattr(cli, 'run_build', short)
    assert cli.main(['build', '--variants', 'utility']) == 1 and 'left no imx6q-xdj-xz-emu.dtb' in capsys.readouterr().err

    def other(out, variants, *rest):
        fake_build(out, variants)
        (Path(out) / 'toolchain.txt').write_text('another compiler\n')
    monkeypatch.setattr(cli, 'run_build', other)
    assert cli.main(['build', '--variants', 'utility']) == 1 and 'not the toolchain.txt compiler' in capsys.readouterr().err
    assert not store.STORE.exists() or not any(store.STORE.iterdir())


def test_the_utility_variant_alone_has_its_further_trees(source, monkeypatch, capsys):
    assert cli.main(['build', '--variants', 'utility', 'release']) == 0
    build_key = capsys.readouterr().out.strip()
    record = json.loads((store.STORE / build_key / 'manifest.json').read_text())
    kinds = {v: {a['kind'] for a in record['variants'][v]['artifacts']} for v in ('utility', 'release')}
    assert {'diagnostic-tree', 'emulator-diagnostic-tree'} <= kinds['utility']
    assert not {'diagnostic-tree', 'emulator-diagnostic-tree'} & kinds['release']
    assert cli.main(['require', build_key, 'utility', 'imx6q-xdj-xz-emu-diagnostic.dtb']) == 0
    assert cli.main(['require', build_key, 'release', 'imx6q-xdj-xz-emu-diagnostic.dtb']) == 1
    capsys.readouterr()

    def without(out, variants, *rest):
        fake_build(out, variants)
        (Path(out) / 'utility' / 'imx6q-xdj-xz-diagnostic.dtb').unlink()
    monkeypatch.setattr(cli, 'run_build', without)
    (cli.SOURCE / 'Makefile').write_text((cli.SOURCE / 'Makefile').read_text().replace('VERSION = 7', 'VERSION = 9'))
    subprocess.run(['git', '-C', str(cli.SOURCE), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'kernel'], check=True)
    assert cli.main(['build', '--variants', 'utility']) == 1 and 'left no imx6q-xdj-xz-diagnostic.dtb' in capsys.readouterr().err


def test_a_manifest_that_is_not_its_entrys_is_refused(source, capsys):
    cli.main(['build', '--variants', 'utility'])
    build_key = capsys.readouterr().out.strip()
    path = store.STORE / build_key / 'manifest.json'
    record = json.loads(path.read_text())
    record['key'] = 'b' * 64
    path.write_text(json.dumps(record))
    assert cli.main(['require', build_key, 'utility']) == 1 and 'not this entry' in capsys.readouterr().err


def test_a_change_to_xzk_alone_keeps_the_key(source, capsys):
    repo, calls = source
    cli.main(['key'])
    before = capsys.readouterr().out.strip()
    cli.main(['build'])                                  # built at the first commit
    capsys.readouterr()
    (repo / 'xz' / 'src').mkdir(parents=True)
    (repo / 'xz' / 'src' / 'tool.py').write_text('a change to the tool')
    (repo / 'xz' / 'README.md').write_text('a change to its documentation')
    (repo / 'README.md').write_text('the project, for whoever opens the repository')
    subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'tooling'], check=True)
    cli.main(['key'])
    assert capsys.readouterr().out.strip() == before
    assert cli.main(['build']) == 0 and 'already in the store' in capsys.readouterr().out and len(calls) == 1
    commit = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    assert (store.STORE / 'by-commit' / commit).resolve() == (store.STORE / before).resolve()
    (repo / 'drivers').mkdir(exist_ok=True)
    (repo / 'drivers' / 'README.md').write_text("a README.md below the root is the kernel's")
    subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'drivers'], check=True)
    cli.main(['key'])
    below = capsys.readouterr().out.strip()
    assert below != before
    before = below
    (repo / 'Makefile').write_text('VERSION = 8\n')
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'kernel'], check=True)
    cli.main(['key'])
    assert capsys.readouterr().out.strip() != before


def test_the_recovery_variant_alone_has_its_diagnostic_trees(source, capsys):
    assert cli.main(['build', '--variants', 'recovery', 'release']) == 0
    build_key = capsys.readouterr().out.strip()
    record = json.loads((store.STORE / build_key / 'manifest.json').read_text())
    names = {v: {a['path'].split('/', 1)[1] for a in record['variants'][v]['artifacts']} for v in ('recovery', 'release')}
    wanted = {'imx6q-xdj-xz-recovery-diagnostic.dtb', 'imx6q-xdj-xz-emu-recovery-diagnostic.dtb'}
    assert wanted <= names['recovery'] and not wanted & names['release']


def test_the_build_directory_is_the_environments_and_never_defaulted(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(store, 'STORE', None)
    (tmp_path / 'outputs with spaces').mkdir()
    monkeypatch.setenv('ZLKTR_BUILD_DIR', str(tmp_path / 'outputs with spaces'))
    assert store.build_directory() == tmp_path / 'outputs with spaces'
    assert store.kernel() == tmp_path / 'outputs with spaces' / 'kernel'
    for value, said in ((None, 'tools/env'), ('', 'tools/env'), ('build', 'absolute'), (str(tmp_path / 'absent'), 'not a directory')):
        if value is None:
            monkeypatch.delenv('ZLKTR_BUILD_DIR')
        else:
            monkeypatch.setenv('ZLKTR_BUILD_DIR', value)
        with pytest.raises(store.Refused, match=said):
            store.build_directory()
    # a verb that needs the store refuses; one that does not runs
    monkeypatch.delenv('ZLKTR_BUILD_DIR')
    assert cli.main(['path', '0' * 64, 'utility']) == 1
    said = capsys.readouterr().err
    assert 'tools/env' in said and 'zlktr.build' in said


def test_every_verb_that_writes_the_store_refuses_without_a_build_directory(source, monkeypatch, capsys):
    monkeypatch.setattr(store, 'STORE', None)
    monkeypatch.delenv('ZLKTR_BUILD_DIR', raising=False)
    # the build refuses before it makes its image
    with monkeypatch.context() as clean:
        clean.setattr(cli, 'git', lambda *args: '' if args[0] == 'status' else 'c' * 40)
        clean.setattr(cli, 'image', lambda: pytest.fail('the image was made before the refusal'))
        assert cli.main(['build']) == 1
    assert cli.main(['fetch', '0' * 64]) == 1
    assert capsys.readouterr().err.count('zlktr.build') == 2
    for reads in (commits.path, lambda: release.fetch('0' * 64)):
        with pytest.raises(store.Refused, match='zlktr.build'):
            reads()
    # comparing a build's output with the published ones reads no store
    monkeypatch.setattr(release, 'reproduce', lambda out, inputs: [])
    assert cli.main(['reproduce', 'out']) == 0


def test_a_fetch_makes_its_store_and_none_of_its_parents(monkeypatch, tmp_path):
    record = {'schema': 1, 'kind': 'kernel', 'key': '0' * 64, 'variants': {}}
    monkeypatch.setattr(release, 'read', lambda address: json.dumps(record).encode())
    with pytest.raises(FileNotFoundError):
        release.fetch('0' * 64, tmp_path / 'absent' / 'kernel')
    assert not (tmp_path / 'absent').exists()


def test_a_key_needs_no_build_directory(source, monkeypatch, capsys):
    monkeypatch.setattr(store, 'STORE', None)
    monkeypatch.delenv('ZLKTR_BUILD_DIR', raising=False)
    assert cli.main(['key']) == 0 and store.KEY.fullmatch(capsys.readouterr().out.strip())


def test_importing_the_emulator_cases_needs_no_build_directory(monkeypatch):
    import importlib
    import sys
    monkeypatch.delenv('ZLKTR_BUILD_DIR', raising=False)
    monkeypatch.syspath_prepend(str(Path(__file__).parent / 'emu'))
    for name in [n for n in sys.modules if n == 'xzemu' or n.startswith('xzemu.')]:
        monkeypatch.delitem(sys.modules, name)
    importlib.import_module('xzemu.cli')


DOCKER = """#!{python}
# A stand-in Docker: a container is a file of its name's, holding its command line and its state.
import json, pathlib, shutil, sys
here = pathlib.Path({here!r}); verb, *args = sys.argv[1:]
named = lambda i: next((p for p in here.glob('c-*') if json.loads(p.read_text())['id'] == i), None)
if verb == 'info':
    print(8)
elif verb == 'create':
    name = args[args.index('--name') + 1]
    try:
        with open(here / f'c-{{name}}', 'x') as made:
            made.write(json.dumps({{'id': f'id-{{name}}', 'line': args, 'label': args[args.index('--label') + 1].split('=')[1], 'state': 'created'}}))
    except FileExistsError:
        sys.exit(f'Error: Conflict. The container name "/{{name}}" is already in use by container "x".')
    print(f'id-{{name}}')
elif verb == 'ps':
    for p in here.glob('c-*'):
        made = json.loads(p.read_text()); print(made['id'], made['label'])
elif verb == 'start':
    if (here / 'refuse').exists():
        sys.exit('Error: no room to start')
    p = named(args[-1]); made = json.loads(p.read_text()); made['state'] += '+'; p.write_text(json.dumps(made))
    staged = next(a for a in made['line'] if a.endswith(':/staged:ro')).split(':')[0]
    n = len(list(here.glob('ran-*'))); shutil.copytree(staged, here / f'ran-{{n}}')
    (here / f'ran-{{n}}/line').write_text(json.dumps(made['line']))
    statuses = here / 'statuses'; left = statuses.read_text().split() if statuses.exists() else []
    sys.exit(int(left[n]) if n < len(left) else 0)
elif verb == 'inspect':
    p = named(args[-1]); print(json.loads(p.read_text())['state'] if p else '')
elif verb == 'stop':
    (here / f'stopped-{{args[-1]}}').touch()
elif verb == 'run':
    (here / 'emptied').write_text(args[args.index('-v') + 1])
elif verb == 'rm':
    p = named(args[-1]); p and p.unlink()
"""


@pytest.fixture
def docker(source, tmp_path, monkeypatch):
    """A build's own commands on a stand-in Docker. Each start leaves ran-N: what the container was given."""
    here = tmp_path / 'docker'
    here.mkdir()
    (here / 'docker').write_text(DOCKER.format(python=sys.executable, here=str(here)))
    (here / 'docker').chmod(0o755)
    monkeypatch.setenv('PATH', f'{here}:{os.environ["PATH"]}')
    monkeypatch.delenv('ZLKTR_BUILD_JOBS', raising=False)
    monkeypatch.setattr(cli, 'run_build', RUN_BUILD)
    monkeypatch.setattr(cli.sys, 'platform', 'darwin')
    return here


def container(here, number, process):
    """The container of a build by another xzk, which is process."""
    (here / f'c-xz-kbuild-{number}').write_text(json.dumps({'id': f'other-{number}', 'line': [], 'label': str(process), 'state': 'running'}))


def live():
    """An xzk that runs: this test's parent."""
    return f'{os.getppid()}-{cli.started(os.getppid())}'


def ended():
    process = subprocess.Popen(['sleep', '60'])
    name = f'{process.pid}-{cli.started(process.pid)}'
    process.kill()
    process.wait()
    return name


def line(here, n=0):
    return json.loads((here / f'ran-{n}' / 'line').read_text())


def mounts(here, n=0):
    given = line(here, n)
    return [given[i + 1] for i, word in enumerate(given) if word == '-v']


def test_a_build_reads_the_commit_and_never_the_checkout(docker, source, tmp_path):
    import tarfile

    repo, _ = source
    commit = cli.git('rev-parse', 'HEAD')
    (repo / 'Makefile').write_text('changed after admission')
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit)
    with tarfile.open(docker / 'ran-0/source.tar') as data:
        assert data.extractfile('Makefile').read().startswith(b'VERSION = 7')
    assert not any(str(repo) in mount for mount in mounts(docker))
    # the one file from a checkout is xzk's own kept.py: tooling, outside the key
    assert (docker / 'ran-0/kept.py').read_text() == Path(cli.kept.__file__).read_text()
    # the kept objects are tied to the image: kept.py is told which made this build
    assert (docker / 'ran-0/run').read_text() == (f'python3 /staged/kept.py /staged/source.tar /src /kobj sha256:image {commit}\n'
                                                  'exec sh /src/xz/build.sh\n')
    # an init, so a signal that ends the client ends the build, and one that reaches make and its compilers
    given = line(docker)
    assert given[:3] == ['--init', '-e', 'TINI_KILL_PROCESS_GROUP=1'] and '--cpuset-cpus' not in given
    assert given[-4:] == ['sha256:image', 'sh', '-e', '/staged/run']
    # nothing is left: no container, no archive
    assert not list(docker.glob('c-*')) and not list((tmp_path / 'kernel-work').iterdir())


def test_a_build_keeps_its_source_and_objects_for_the_next(docker, source, tmp_path, monkeypatch):
    commit, work = cli.git('rev-parse', 'HEAD'), tmp_path / 'kernel-work'
    # a virtualized host: volumes, where the compiler's file traffic stays in the virtual machine
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit)
    assert mounts(docker)[2:] == ['xz-kbuild-src-1:/src', 'xz-kbuild-obj-1:/kobj']
    # elsewhere: directories of the build directory, beside the store, never the checkout's
    monkeypatch.setattr(cli.sys, 'platform', 'linux')
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit, fresh=True)
    assert mounts(docker, 1)[2:] == [f'{work}/xz-kbuild-src-1:/src', f'{work}/xz-kbuild-obj-1:/kobj']
    assert sorted(p.name for p in work.iterdir()) == ['xz-kbuild-obj-1', 'xz-kbuild-src-1']
    assert (docker / 'ran-1/run').read_text().startswith('rm -f /src/.xzk-commit\nfind /src /kobj -mindepth 1 -delete\npython3 ')


def test_a_build_beside_others_takes_the_first_free_number_and_waits_for_none(docker, source, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('ZLKTR_BUILD_JOBS', '2')
    container(docker, 1, live())
    container(docker, 3, live())
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', cli.git('rev-parse', 'HEAD'))
    assert mounts(docker)[2:] == ['xz-kbuild-src-2:/src', 'xz-kbuild-obj-2:/kobj']
    given = line(docker)
    assert given[given.index('--cpuset-cpus') + 1] == '2,3'      # not those of the build beside it
    assert sorted(p.name for p in docker.glob('c-*')) == ['c-xz-kbuild-1', 'c-xz-kbuild-3']     # a live build's are not touched
    assert 'kept directories 2' in capsys.readouterr().err


def test_what_a_killed_build_left_is_removed_and_a_running_builds_is_not(docker, source, tmp_path):
    gone, work = ended(), tmp_path / 'kernel-work'
    again = f'{os.getppid()}-anothertime'              # its process number is in use again, by another
    work.mkdir()
    container(docker, 1, gone)
    container(docker, 2, live())
    container(docker, 3, again)
    store.STORE.mkdir()
    for name in (f'.{"0" * 12}-{gone}', f'.{"0" * 12}-{live()}', f'.{"0" * 12}-ab_12xyz', 'by-commit'):
        (store.STORE / name).mkdir()
    for name in (f'build-{gone}', f'build-{live()}', 'build-odd', f'build-{again}', 'staging-1-older'):
        (work / name).mkdir()
        (work / name / 'source.tar').write_bytes(b'the whole kernel')
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', cli.git('rev-parse', 'HEAD'))
    assert mounts(docker)[2] == 'xz-kbuild-src-1:/src'
    assert [p.name for p in docker.glob('c-*')] == ['c-xz-kbuild-2']
    assert sorted(p.name for p in work.iterdir()) == [f'build-{live()}', 'staging-1-older']
    # asked to end before it is removed: make takes back the file it is in the middle of
    assert sorted(p.name for p in docker.glob('stopped-*')) == ['stopped-id-xz-kbuild-1', 'stopped-other-1', 'stopped-other-3']
    # an output of a live build, of an older xzk's and what is no output stay
    assert sorted(p.name for p in store.STORE.iterdir()) == sorted([f'.{"0" * 12}-{live()}', f'.{"0" * 12}-ab_12xyz', 'by-commit'])


@pytest.mark.parametrize('verb', ['rm', 'ps'])
def test_what_a_killed_build_left_stays_while_its_container_may_be_there(docker, source, tmp_path, verb):
    gone, work = ended(), tmp_path / 'kernel-work'
    work.mkdir()
    container(docker, 1, gone)
    store.STORE.mkdir()
    out = store.STORE / f'.{"0" * 12}-{gone}'
    for directory in (out, work / f'build-{gone}'):
        directory.mkdir()
    script = (docker / 'docker').read_text()
    (docker / 'docker').write_text(script.replace(f"elif verb == '{verb}':", f"elif verb == '{verb}' and args[-1] != 'id-xz-kbuild-2':\n    sys.exit('no')\nelif verb == '{verb}':"))
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', cli.git('rev-parse', 'HEAD'))
    assert out.is_dir() and [p.name for p in work.iterdir()] == [f'build-{gone}']
    (docker / 'docker').write_text(script)                 # Docker answers again
    cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', cli.git('rev-parse', 'HEAD'))
    assert not out.exists() and not list(work.iterdir())


def test_a_process_whose_start_cannot_be_read_is_taken_for_alive(monkeypatch):
    assert cli.started(os.getpid()) and not cli.left(cli.this())
    monkeypatch.setattr(cli, 'started', lambda pid: '')
    assert not cli.left(f'{os.getppid()}-sometime') and cli.left('odd')
    # nor by the build itself, when it named itself: another that can read it does not end it
    monkeypatch.undo()
    assert not cli.left(f'{os.getppid()}-')
    monkeypatch.setenv('PATH', '/nowhere')                 # no ps
    assert cli.this().startswith(f'{os.getpid()}-')


@pytest.fixture
def signals():
    now = {number: signal.getsignal(number) for number in cli.ENDS}
    yield
    for number, was in now.items():
        signal.signal(number, was)


def test_a_build_is_ended_by_a_signal_and_not_by_one_its_caller_had_ignored(source, monkeypatch, signals):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)       # nohup
    monkeypatch.setattr(cli, 'run_build', lambda *rest: os.kill(os.getpid(), signal.SIGHUP) or os.kill(os.getpid(), signal.SIGTERM))
    with pytest.raises(SystemExit) as ended_by:
        cli.main(['build'])
    assert ended_by.value.code == 128 + signal.SIGTERM


@pytest.mark.parametrize('first', ['SIGINT', 'SIGTERM'])
def test_a_second_signal_does_not_leave_the_container(docker, source, monkeypatch, signals, first):
    def twice(container):
        os.kill(os.getpid(), getattr(signal, first))
    def again(*args):
        if args[0] == 'stop':
            os.kill(os.getpid(), signal.SIGTERM)
            os.kill(os.getpid(), signal.SIGINT)
        return plain(*args)
    plain = cli.docker
    monkeypatch.setattr(cli, 'start', twice)
    monkeypatch.setattr(cli, 'docker', again)
    with pytest.raises(SystemExit) as ended_by:
        cli.main(['build'])
    assert ended_by.value.code == 128 + getattr(signal, first)
    assert not list(docker.glob('c-*')) and not list((store.STORE.with_name('kernel-work')).iterdir())


def test_a_build_is_refused_on_a_disk_with_too_little_room(docker, source, monkeypatch, capsys):
    monkeypatch.setattr(cli.shutil, 'disk_usage', lambda path: type('', (), {'free': cli.ROOM - 1})())
    assert cli.main(['build']) == 1
    assert 'GB free' in capsys.readouterr().err and not [p for p in store.STORE.iterdir() if p.name.startswith('.')]


def test_what_killed_builds_left_is_removed_before_the_room_is_asked(docker, source, monkeypatch):
    left = store.STORE.with_name('kernel-work') / f'{cli.STAGING}{ended()}'
    left.mkdir(parents=True)
    monkeypatch.setattr(cli.shutil, 'disk_usage', lambda path: type('', (), {'free': 0 if left.exists() else cli.ROOM})())
    cli.main(['build'])
    assert (docker / 'ran-0').exists()


def test_a_signal_while_an_ended_build_is_cleaned_up_does_not_leave_the_container(docker, source, monkeypatch, signals):
    """And it is asked to end before it is removed, to the end of that wait: the signal cuts the first one short."""
    plain, asked, ended_ones = cli.docker, [], []

    def signalled(*args):
        if args[0] not in ('stop', 'rm'):
            return plain(*args)
        asked.append(args[0])
        if len(asked) == 1:
            os.kill(os.getpid(), signal.SIGTERM)
        said = plain(*args)
        ended_ones.append(args[0])
        return said
    monkeypatch.setattr(cli, 'docker', signalled)
    with pytest.raises(SystemExit) as ended_by:
        cli.main(['build'])
    assert ended_by.value.code == 128 + signal.SIGTERM
    assert asked == ['stop', 'stop', 'rm'] and ended_ones == ['stop', 'rm']
    assert not list(docker.glob('c-*')) and not list((store.STORE.with_name('kernel-work')).iterdir())


def test_an_entry_that_could_not_be_made_says_why(source, monkeypatch):
    def full(*_):
        raise OSError(errno.ENOSPC, 'No space left on device')
    monkeypatch.setattr(store.os, 'rename', full)
    with pytest.raises(OSError, match='No space left'):
        cli.main(['build', '--variants', 'utility'])


def test_a_directory_of_the_keys_name_with_no_manifest_is_no_entry(source, capsys):
    assert cli.main(['build', '--variants', 'utility']) == 0
    built = capsys.readouterr().out.strip()
    (store.STORE / built / 'manifest.json').unlink()
    shutil.rmtree(store.STORE / 'by-commit')
    assert cli.main(['build', '--variants', 'utility']) == 1
    assert 'with no manifest' in capsys.readouterr().err
    assert not (store.STORE / 'by-commit').exists() and not [p for p in store.STORE.iterdir() if p.name.startswith('.')]


def test_an_output_that_is_dockers_users_is_emptied_by_docker(docker, source, tmp_path, monkeypatch, capsys):
    """The second of two builds of one key, where the first's entry is there and its own files are root's."""
    def beside(out, variants, *rest):
        monkeypatch.setattr(cli, 'run_build', lambda out, variants, *rest: fake_build(out, variants))
        assert cli.main(['build', '--variants', 'utility']) == 0
        out.mkdir(exist_ok=True)
        fake_build(out, variants)
        (out / 'utility').chmod(0o500)
        roots.append(out)
    roots = []
    monkeypatch.setattr(cli, 'this', lambda: f'{os.getpid()}-{len(roots)}{len(list(store.STORE.iterdir())) if store.STORE.exists() else 0}')
    monkeypatch.setattr(cli, 'run_build', beside)
    try:
        assert cli.main(['build', '--variants', 'utility']) == 0
    finally:
        (roots[0] / 'utility').chmod(0o700)
    first, second = capsys.readouterr().out.split()
    assert first == second and (docker / 'emptied').read_text() == f'{roots[0]}:/out'


def test_a_build_that_fails_says_how_and_leaves_no_container(docker, source, tmp_path, monkeypatch):
    commit = cli.git('rev-parse', 'HEAD')
    (docker / 'statuses').write_text('2 137')
    for said in (r'xz/build.sh failed \(exit 2\)', 'killed'):
        with pytest.raises(store.Refused, match=said):
            cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit)
        assert not list(docker.glob('c-*'))
    # Docker would not start it: no word of build.sh, which never ran
    (docker / 'refuse').touch()
    with pytest.raises(store.Refused, match='did not start'):
        cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit)
    assert not list(docker.glob('c-*'))
    # interrupted while it compiles
    with monkeypatch.context() as interrupted:
        interrupted.setattr(cli, 'start', lambda container: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit)
    assert not list(docker.glob('c-*'))
    # a refusal of Docker's that is not a name in use is said, never tried again under the next number
    (docker / 'docker').write_text('#!/bin/sh\n[ "$1" != create ] || { echo no space left on device >&2; exit 1; }\n')
    with pytest.raises(store.Refused, match='no space left'):
        cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit)


def test_two_builds_of_one_key_both_finish_and_the_first_makes_the_entry(source, capsys, monkeypatch):
    def beside(out, variants, *rest):
        monkeypatch.setattr(cli, 'run_build', lambda out, variants, *rest: fake_build(out, variants))
        monkeypatch.setattr(cli, 'this', lambda: 'another')
        assert cli.main(['build', '--variants', 'utility']) == 0        # the other, started later and done first
        fake_build(out, variants)
        (Path(out) / 'utility' / 'late').write_text('the second')
    monkeypatch.setattr(cli, 'run_build', beside)
    assert cli.main(['build', '--variants', 'utility']) == 0
    first, second = capsys.readouterr().out.split()
    assert first == second and not (store.STORE / first / 'utility' / 'late').exists()
    assert not [p for p in store.STORE.iterdir() if p.name.startswith('.')]


def test_a_job_cap_in_the_environment_bounds_the_containers_processors(monkeypatch):
    monkeypatch.delenv('ZLKTR_BUILD_JOBS', raising=False)
    assert cli.processors() == []
    monkeypatch.setenv('ZLKTR_BUILD_JOBS', '2')
    assert cli.processors() == ['--cpuset-cpus', '0,1']
    assert [cli.processors(n, has=5)[1] for n in (1, 2, 3)] == ['0,1', '2,3', '4,0']
    # never more than Docker has, which it would refuse to start on
    monkeypatch.setenv('ZLKTR_BUILD_JOBS', '16')
    for number in (1, 2):
        assert cli.processors(number, has=4) == ['--cpuset-cpus', '0,1,2,3']
    for wrong in ('0', '-1', 'two', ''):
        monkeypatch.setenv('ZLKTR_BUILD_JOBS', wrong)
        if wrong:
            with pytest.raises(store.Refused, match='ZLKTR_BUILD_JOBS'):
                cli.processors()
        else:
            assert cli.processors() == []


def test_the_next_build_sends_what_differs_from_the_last_and_falls_back_to_the_whole(docker, source, tmp_path):
    import tarfile

    repo, _ = source
    first = cli.git('rev-parse', 'HEAD')
    build = lambda commit, **said: cli.run_build(tmp_path / 'out', ['release'], 'sha256:image', commit, **said)     # noqa: E731
    runs = lambda n: (docker / f'ran-{n}/run').read_text().splitlines()[-2]                                        # noqa: E731
    build(first)
    (repo / 'Makefile').write_text('VERSION = 7\nPATCHLEVEL = 3\nSUBLEVEL = 4\nEXTRAVERSION =\n# more\n')
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'more'], check=True)
    second = cli.git('rev-parse', 'HEAD')
    # the container says the kept source is not at that commit: the same build again, in the same container, the whole archive
    (docker / 'statuses').write_text(f'0 {cli.kept.NOT_AT_BASE} 0 {cli.kept.NOT_AT_BASE}')
    build(second)
    assert runs(1).endswith(f'sha256:image {second} {first} /staged/removed') and runs(2).endswith(f'sha256:image {second}')
    with tarfile.open(docker / 'ran-1/part.tar') as data:
        assert data.getnames() == ['Makefile']
    assert mounts(docker, 1) == mounts(docker, 2) and not (docker / 'ran-2/part.tar').exists()
    # a build that was sent the whole archive and fails with that status is a failed build, not run again
    with pytest.raises(store.Refused):
        build(second, fresh=True)
    assert len(list(docker.glob('ran-*'))) == 4
    # another number's directories are another's: nothing is known of them
    container(docker, 1, live())
    build(second)
    assert runs(4).endswith(f'sha256:image {second}')
    # and once it built there, something is: of that number's alone
    build(first)
    assert runs(5).endswith(f'sha256:image {first} {second} /staged/removed') and commits.kept(1) == second and commits.kept(2) == first
