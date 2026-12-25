# SPDX-License-Identifier: GPL-2.0-only
"""The store and xzk with a stand-in build: no Docker, no kernel."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from xzk import cli, release, store
from xzk import source as commits

COMPILER = 'arm-linux-gnueabihf-gcc (Debian 14.2.0-19) 14.2.0'


def fake_build(out, variants, build_key, digest):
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
    monkeypatch.setattr(cli, 'xs', lambda: Path('xs'))
    calls = []

    def run(out, variants, build_key, digest, commit, fresh=False):
        calls.append(variants)
        fake_build(out, variants, build_key, digest)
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

    def short(out, variants, build_key, digest, commit, fresh=False):
        fake_build(out, variants, build_key, digest)
        (Path(out) / variants[0] / 'imx6q-xdj-xz-emu.dtb').unlink()
    monkeypatch.setattr(cli, 'run_build', short)
    assert cli.main(['build', '--variants', 'utility']) == 1 and 'left no imx6q-xdj-xz-emu.dtb' in capsys.readouterr().err

    def other(out, variants, build_key, digest, commit, fresh=False):
        fake_build(out, variants, build_key, digest)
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

    def without(out, variants, k, d, commit, fresh=False):
        fake_build(out, variants, k, d)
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


def test_a_worktree_finds_xs_beside_the_main_checkout(source, monkeypatch):
    repo, _ = source
    monkeypatch.delenv('ZLKTR_SERVICES_DIR', raising=False)
    worktree = repo / '.claude' / 'worktrees' / 'audio'
    subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '-q', '-b', 'audio', str(worktree)], check=True)
    monkeypatch.setattr(cli, 'SOURCE', worktree)
    assert cli.services() == repo.parent / 'zlktr-services'
    monkeypatch.setenv('ZLKTR_SERVICES_DIR', '/elsewhere')
    assert cli.services() == Path('/elsewhere')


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


def test_a_services_checkout_that_is_not_synced_is_refused_with_its_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('ZLKTR_SERVICES_DIR', str(tmp_path / 'zlktr-services'))
    with pytest.raises(store.Refused, match=r'\(cd .*/zlktr-services && uv sync --locked\)'):
        cli.xs()
    (tmp_path / 'zlktr-services/.venv/bin').mkdir(parents=True)
    (tmp_path / 'zlktr-services/.venv/bin/xs').write_text('')
    assert cli.xs() == tmp_path / 'zlktr-services/.venv/bin/xs'


def test_a_build_refuses_an_unsynced_services_before_it_makes_anything(source, monkeypatch, tmp_path, capsys):
    monkeypatch.undo()                       # the source fixture's stand-ins, taken up again one by one
    repo = tmp_path / 'xz-linux'
    monkeypatch.setattr(cli, 'SOURCE', repo)
    monkeypatch.setattr(store, 'STORE', tmp_path / 'store')
    monkeypatch.setenv('ZLKTR_SERVICES_DIR', str(tmp_path / 'zlktr-services'))
    monkeypatch.setattr(cli, 'image', lambda: pytest.fail('the image was made before the refusal'))
    assert cli.main(['build']) == 1
    assert 'uv sync --locked' in capsys.readouterr().err
    assert not (tmp_path / 'store').exists() and not (repo / 'build').exists()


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


def test_a_build_reads_the_commit_and_never_the_checkout(source, tmp_path):
    import tarfile

    repo, _ = source
    commit = cli.git('rev-parse', 'HEAD')
    (repo / 'Makefile').write_text('changed after admission')
    with cli.build_mounts(commit, 'sha256:image', virtualized=True) as (mounts, command):
        archive = Path(mounts[0].removesuffix(':/source.tar:ro'))
        assert archive.is_absolute()
        with tarfile.open(archive) as data:
            assert data.extractfile('Makefile').read().startswith(b'VERSION = 7')
        assert not any(str(repo) in mount for mount in mounts)
        # the one file mounted from a checkout is xzk's own kept.py: tooling, outside the key
        assert [m.split(':')[1] for m in mounts] == ['/source.tar', '/kept.py', '/src', '/kobj']
    assert not archive.exists()


def test_a_build_keeps_its_source_and_objects_for_the_next(source, tmp_path):
    repo, _ = source
    commit = cli.git('rev-parse', 'HEAD')
    work = tmp_path / 'kernel-work'
    # a virtualized host: volumes, where the compiler's file traffic stays in the virtual machine
    with cli.build_mounts(commit, 'sha256:image', virtualized=True) as (mounts, command):
        assert mounts[1:] == [f'{Path(cli.kept.__file__).resolve()}:/kept.py:ro', 'xz-kbuild-src:/src', 'xz-kbuild-obj:/kobj']
        # the kept objects are tied to the image: kept.py is told which made this build
        assert command == ['sh', '-ec', f'python3 /kept.py /source.tar /src /kobj sha256:image {commit} && exec sh /src/xz/build.sh']
    # elsewhere: directories of the build directory, beside the store, never the checkout's
    with cli.build_mounts(commit, 'sha256:image', virtualized=False) as (mounts, command):
        assert mounts[-2:] == [f'{work}/src:/src', f'{work}/kobj:/kobj']
        assert (work / 'src').is_dir() and (work / 'kobj').is_dir()
    assert not (repo / 'build').exists() and sorted(p.name for p in work.iterdir()) == ['kobj', 'src']
    with cli.build_mounts(commit, 'sha256:image', virtualized=False, fresh=True) as (_, command):
        assert command[-1].startswith('rm -f /src/.xzk-commit && find /src /kobj -mindepth 1 -delete && python3 /kept.py')


def test_an_archive_left_by_a_killed_build_is_removed_by_the_next_and_a_running_builds_is_not(source, tmp_path, monkeypatch):
    commit = cli.git('rev-parse', 'HEAD')
    work = tmp_path / 'kernel-work'
    work.mkdir()
    gone = subprocess.Popen(['true'])
    gone.wait()
    monkeypatch.setattr(cli, 'container', lambda: False)
    for name in (f'staging-{gone.pid}', f'staging-{os.getppid()}', 'staging-odd', f'staging-{os.getpid()}'):
        (work / name).mkdir()
        (work / name / 'source.tar').write_bytes(b'the whole kernel')
    with cli.build_mounts(commit, 'sha256:image', virtualized=True):
        assert sorted(p.name for p in work.iterdir()) == sorted([f'staging-{os.getpid()}', f'staging-{os.getppid()}'])
    assert [p.name for p in work.iterdir()] == [f'staging-{os.getppid()}']
    # while a build's container exists nothing of another's is removed: its xzk may be gone and it still reads
    (work / f'staging-{gone.pid}').mkdir()
    monkeypatch.setattr(cli, 'container', lambda: True)
    with cli.build_mounts(commit, 'sha256:image', virtualized=True):
        assert (work / f'staging-{gone.pid}').is_dir()


def test_a_build_has_one_container_by_name_and_removes_what_a_killed_build_left(source, monkeypatch, tmp_path):
    monkeypatch.delenv('ZLKTR_BUILD_JOBS', raising=False)
    monkeypatch.delenv('ZLKTR_WIDE', raising=False)
    monkeypatch.setattr(cli, 'xs', lambda: Path('/services/xs'))
    line = cli.build_line(tmp_path, ['release'], 'k' * 64, 'sha256:image', ['a:/src'], ['sh', '-ec', 'build'])
    # all of it under the lease: the lease's holder alone may remove a container on the kept directories
    assert line[:7] == ['/services/xs', 'lease', 'run', 'kernel-build', '--for', 'xzk build kkkkkkkkkkkk', '--']
    assert line[7:11] == ['sh', '-c', 'docker rm -f xz-kbuild >/dev/null 2>&1; exec docker run "$@"', 'sh']
    # an init, so a signal that ends docker run ends the build and not only its client
    # and one that reaches every process in it, make and its compilers, not the shell alone
    assert line[11:16] == ['--rm', '--init', '-e', 'TINI_KILL_PROCESS_GROUP=1', '--name']
    assert line[16:19] == ['xz-kbuild', '--cidfile', str(tmp_path / 'kernel-work' / f'staging-{os.getpid()}' / 'cid')]
    assert '--label' not in line and '--cpuset-cpus' not in line
    assert line[-4:] == ['sha256:image', 'sh', '-ec', 'build']
    # under the umbrella's wrapper it carries the wrapper's label, to be paused with it
    monkeypatch.setenv('ZLKTR_WIDE', '4242')
    line = cli.build_line(tmp_path, ['release'], 'k' * 64, 'sha256:image', [], ['true'])
    assert line[line.index('--label') + 1] == 'zlktr.wide=4242'


def test_a_job_cap_in_the_environment_bounds_the_containers_processors(monkeypatch):
    monkeypatch.delenv('ZLKTR_BUILD_JOBS', raising=False)
    assert cli.processors() == []
    monkeypatch.setenv('ZLKTR_BUILD_JOBS', '2')
    assert cli.processors() == ['--cpuset-cpus', '0-1']
    monkeypatch.setenv('ZLKTR_BUILD_JOBS', '1')
    assert cli.processors() == ['--cpuset-cpus', '0']
    # never more than Docker has, which it would refuse to start on
    monkeypatch.setenv('ZLKTR_BUILD_JOBS', '16')
    assert cli.processors(has=8) == ['--cpuset-cpus', '0-7']
    assert cli.processors(has=None) == ['--cpuset-cpus', '0-15']
    for wrong in ('0', '-1', 'two', ''):
        monkeypatch.setenv('ZLKTR_BUILD_JOBS', wrong)
        if wrong:
            with pytest.raises(store.Refused, match='ZLKTR_BUILD_JOBS'):
                cli.processors()
        else:
            assert cli.processors() == []


def test_the_next_build_sends_what_differs_from_the_last_and_falls_back_to_the_whole(source, tmp_path, monkeypatch):
    import tarfile

    repo, _ = source
    first = cli.git('rev-parse', 'HEAD')
    with cli.build_mounts(first, 'sha256:image', virtualized=True) as (mounts, command):
        # nothing is known of the kept source yet: the whole commit
        assert command[-1] == f'python3 /kept.py /source.tar /src /kobj sha256:image {first} && exec sh /src/xz/build.sh'
        assert [m.split(':')[1] for m in mounts] == ['/source.tar', '/kept.py', '/src', '/kobj']
    (repo / 'Makefile').write_text('VERSION = 7\nPATCHLEVEL = 3\nSUBLEVEL = 4\nEXTRAVERSION =\n# more\n')
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'more'], check=True)
    second = cli.git('rev-parse', 'HEAD')
    with cli.build_mounts(second, 'sha256:image', virtualized=True) as (mounts, command):
        assert command[-1] == f'python3 /kept.py /source.tar /src /kobj sha256:image {second} {first} /removed && exec sh /src/xz/build.sh'
        assert [m.split(':')[1] for m in mounts] == ['/source.tar', '/removed', '/kept.py', '/src', '/kobj']
        with tarfile.open(mounts[0].removesuffix(':/source.tar:ro')) as data:
            assert data.getnames() == ['Makefile']
    # asked for whole, or fresh: the whole commit whatever is remembered
    for said in ({'part': False}, {'fresh': True}):
        with cli.build_mounts(second, 'sha256:image', virtualized=True, **said) as (mounts, command):
            assert '/removed' not in command[-1] and len(mounts) == 4
    # the container says the kept source is not at that commit: the same build again with the whole archive
    ran = []

    def line(out, variants, key, digest, mounts, command, has=None):
        ran.append(command[-1])
        return [sys.executable, '-c', f'raise SystemExit({cli.kept.NOT_AT_BASE if len(ran) == 1 else 0})']
    monkeypatch.setattr(cli, 'build_line', line)
    monkeypatch.setattr(cli, 'dockers_processors', lambda: None)
    RUN_BUILD(tmp_path / 'out', ['release'], 'k' * 64, 'sha256:image', second)
    assert len(ran) == 2 and '/removed' in ran[0] and '/removed' not in ran[1]
    # a build that fails with that status and was sent the whole archive is a failed build, not run again
    ran.clear()
    with pytest.raises(store.Refused):
        RUN_BUILD(tmp_path / 'out', ['release'], 'k' * 64, 'sha256:image', second, fresh=True)
    assert len(ran) == 1
