# SPDX-License-Identifier: GPL-2.0-only
"""xzemu: the kernel's own cases on the emulator, one property each, on a key of the store.

    uv run --project xz xzemu KEY [CASE...] [--wait SECONDS] [--host-clock] [--list]

Every case, or the named ones (a name or a group: `link`, `nand.ecc`, ...). One PASS or FAIL line
a case with what it read, then the counts, the host's load at the start and the time taken;
exit 0 only if every case passed. What it boots and how: xz/docs/kernel/notes/emu-cases.md."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from xzk import source, store
from xzk.cli import services

from . import changed, guest, nand
from .cases import BOOTS, CASES, Context
from .machine import Machine

HERE = Path(__file__).resolve().parent
XZ = HERE.parents[2]
REPO = XZ.parent
CACHE = XZ / ".cache" / "xzemu"
VARIANTS = ("utility", "recovery", "release")
BOOT_S = 240
# The emulator build the cases are written against: a tag of xz-emu's store, and the commit it
# is. The cases name what that build's machine does (the five microcontrollers as models of
# their firmware, their counts over the monitor), so a run takes that build and no other: a
# checkout's build moves under its own project's work. A new tag is a change here, with the
# cases that it moves.
EMU_TAG = "v20261226-2"
EMU_COMMIT = "003e311"
EMU_STORE = None     # the emulator's store, when a test names one: else emulator/ in the build directory


def emulator():
    """xz-emu's command and a phrase saying which build it is: tag EMU_TAG of the emulator's
    store, or the build of the checkout or worktree $ZLKTR_EMU_DIR names. xz-emu takes its lease
    through zlktr-services, which it finds by $ZLKTR_SERVICES_DIR: set here, if it is not, to the
    checkout xzk uses."""
    os.environ.setdefault("ZLKTR_SERVICES_DIR", str(services()))
    named = os.environ.get("ZLKTR_EMU_DIR")
    if named:
        path = Path(named) / ".venv" / "bin" / "zlktr-emu"
        if not path.exists():
            sys.exit(f"xzemu: no zlktr-emu command at {path}: `uv sync` there, or unset ZLKTR_EMU_DIR for the store's {EMU_TAG}")
        return path, f"xz-emu of ZLKTR_EMU_DIR={named}, not the store's {EMU_TAG} ({EMU_COMMIT}) the cases are written against"
    try:
        home = (EMU_STORE or store.build_directory() / "emulator") / EMU_TAG
    except store.Refused as refusal:
        sys.exit(f"xzemu: {refusal}")
    path = home / ".venv" / "bin" / "zlktr-emu"
    try:
        manifest = json.loads((home / "manifest.json").read_text())
    except (OSError, ValueError):
        manifest = None
    if manifest is None or not path.exists():
        sys.exit(f"xzemu: xz-emu {EMU_TAG} ({EMU_COMMIT}), the build the cases need, is not in the emulator's store at {home}: "
                 "xz-emu's release puts it there; or set ZLKTR_EMU_DIR to a checkout that has that build")
    if manifest.get("tag") != EMU_TAG or not str(manifest.get("commit", "")).startswith(EMU_COMMIT):
        sys.exit(f"xzemu: {home} says it is {manifest.get('tag')} at {manifest.get('commit')}, not {EMU_TAG} at {EMU_COMMIT}")
    return path, f"xz-emu {EMU_TAG}, commit {manifest['commit'][:12]}"


def built_from(run):
    """The QEMU build a started machine runs, as its machine.json names it."""
    try:
        build = json.loads((Path(run) / "machine.json").read_text()).get("qemu_build") or {}
    except (OSError, ValueError):
        return "its build not named in machine.json"
    return f"QEMU built from xz-emu {str(build.get('commit'))[:12]}{', modified' if build.get('modified') else ''}"


def chosen(names):
    if not names:
        return list(CASES)
    picked = [c for c in CASES if any(c == n or c.startswith(n + ".") for n in names)]
    unknown = [n for n in names if not any(c == n or c.startswith(n + ".") for c in CASES)]
    if unknown:
        sys.exit(f"xzemu: no such case: {', '.join(unknown)} (see --list)")
    return picked


def not_of(record, repo):
    """Why a key's kernel is not this checkout's, or None when it is: the same inputs of a build in
    its commit, and none of them changed since. A change of the harness alone keeps the key."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout

    dirty = set(git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0"))
    dirty |= set(git("ls-files", "--others", "--exclude-standard", "-z", "--full-name", ":/").split("\0"))
    left = sorted(f for f in dirty if f and not store.tooling(f))
    if left:
        return f"not committed, so in no build: {' '.join(left)}"
    if store.inputs(git("ls-tree", "-r", "--full-tree", "HEAD")) != record["source"]["inputs"]:
        return "this commit's kernel is another: xzk build makes it, or names it"
    return None


def groups(names):
    """The groups of these cases, one that is not whole with its count."""
    of = {}
    for n in CASES:
        of.setdefault(n.split(".")[0], []).append(n in names)
    return " ".join(g if all(there) else f"{g}({sum(there)} of {len(there)})" for g, there in of.items() if any(there))


class RunDir:
    """A machine's run directory under the cache, reached by a short link in /tmp (the
    sockets' paths are limited to 104 bytes)."""

    def __init__(self, name):
        runs = CACHE / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        self.real = Path(tempfile.mkdtemp(prefix=f"{name}.", dir=runs))
        self.path = Path(tempfile.mkdtemp(prefix="xzemu.", dir="/tmp"))
        self.path.rmdir()
        os.symlink(self.real, self.path)

    def close(self, keep):
        self.path.unlink(missing_ok=True)
        if keep:
            (self.real / "nand.img").unlink(missing_ok=True)
            return self.real
        shutil.rmtree(self.real, ignore_errors=True)
        return None


def run_boot(boot, names, ctx, wait):
    """Start a machine for `boot` ("utility" or "recovery"), run the named cases on it in order,
    and stop it. Returns the results, and the seconds waited until there was a machine (the
    emulator's lease, nearly all of it)."""
    waited = 0
    results = []
    rd = RunDir(boot)
    image = rd.path / "nand.img"
    nand.make(image)
    variant = ctx.variants[boot]
    m = Machine(rd.path, ctx.emu, variant / "zImage", variant / "imx6q-xdj-xz-emu.dtb", ctx.initrd, image, counted=ctx.counted)
    ok = False
    try:
        asked = time.time()
        m.start(wait)
        waited = time.time() - asked
        print(f"{boot} machine started at {time.strftime('%H:%M:%S')}, process {m.proc.pid}, SSH port {m.port}, {built_from(rd.path)}", flush=True)
        up = m.wait_agent(time.time() + BOOT_S)
        if not up:
            for name in names:
                results.append(report(name, False, f"the {boot} machine's agent did not answer within {BOOT_S} s", 0))
            return results, waited
        ctx.machine = m
        ctx.boot = boot
        ctx.booted()
        for name in names:
            results.append(run_case(name, ctx))
            if not m.alive():
                break
            if m.sh("true", 10)[0] != 0:
                # a case left the machine without its agent: start it again for the next
                if not m.reboot(BOOT_S):
                    break
                ctx.booted()
        done = {r[0] for r in results}
        for name in names:
            if name not in done:
                results.append(report(name, False, "not run: the machine was lost by a case before it", 0))
        ok = all(r[1] for r in results)
        return results, waited
    finally:
        m.stop()
        left = rd.close(keep=not ok)
        if left:
            print(f"{boot} machine's run directory kept (without its NAND image): {left}", flush=True)


def report(name, ok, detail, took):
    """A case's line. The host's seconds at its end are what the run paid for it, never what
    the case claims."""
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail} [{took:.0f} s]", flush=True)
    return name, ok, detail


def run_case(name, ctx):
    c = CASES[name]
    began = time.time()
    try:
        ok, detail = c.fn(ctx)
    except Exception as e:  # a case that broke is a failed case, with where
        tb = traceback.extract_tb(e.__traceback__)[-1]
        ok, detail = False, f"the case raised {type(e).__name__}: {e} ({Path(tb.filename).name}:{tb.lineno})"
    return report(name, bool(ok), detail, time.time() - began)


def main(argv=None):
    p = argparse.ArgumentParser(prog="xzemu", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("key", nargs="?", help="a key (or commit) of the kernel store")
    p.add_argument("cases", nargs="*", help="cases or groups to run (default: all)")
    p.add_argument("--wait", type=int, default=0, metavar="SECONDS", help="queue this long for the emulator lease")
    p.add_argument("--host-clock", action="store_true", help="the machines on the host's clock, both of the emulator's places for each: to compare with; "
                   "as it comes a machine is on the emulator's counted clock and takes one place")
    p.add_argument("--changed", metavar="BASE", help="the cases that the files changed since BASE need (changed.py), beside any that are named")
    p.add_argument("--list", action="store_true", help="name every case and its property, and stop")
    a = p.parse_args(argv)
    if a.list:
        for name, c in CASES.items():
            print(f"{name} [{c.boot}]: {c.doc}")
        return 0
    if not a.key:
        p.error("the key is needed")
    started = time.time()
    load = os.getloadavg()
    names = chosen(a.cases) if a.cases or not a.changed else []
    if a.changed:
        try:
            listed = changed.files(REPO, a.changed)
        except ValueError as why:
            sys.exit(f"xzemu: {why}")
        if not listed:
            sys.exit(f"xzemu: nothing has changed since {a.changed}: no change to run the cases of")
        wanted, why = changed.cases(listed)
        print(f"xzemu: {len(listed)} files changed since {a.changed}:", *(f"  {line}" for line in why), sep="\n")
        names = [n for n in CASES if n in names or n in wanted]
        if not names:
            print("xzemu: no case is needed for them: nothing was run")
            return 0
        if len(names) < len(CASES):
            print(f"xzemu: a targeted run, {len(names)} of {len(CASES)} cases: {groups(names)}")
    variants, record = {}, None
    try:
        for v in VARIANTS:
            entry, record = store.require(a.key, v)
            variants[v] = entry / v
        # the cases read the built commit's files in the store of commits: have it there now,
        # not while a machine is up
        source.hold(record["source"]["commit"], REPO)
        why = not_of(record, REPO) if a.changed else None
        if why:
            sys.exit(f"xzemu: the change is not in key {entry.name[:12]}: {why}")
    except store.Refused as refusal:
        sys.exit(f"xzemu: {refusal}")
    ctx = Context(key=entry.name, record=record, variants=variants, repo=REPO, cache=CACHE, counted=not a.host_clock)
    which = "no machine needed"
    if any(CASES[n].boot != "none" for n in names):
        ctx.emu, which = emulator()
    print(f"xzemu: key {entry.name}, commit {record['source']['commit']}; {which}; host load {load[0]:.1f} {load[1]:.1f} {load[2]:.1f} "
          f"on {os.cpu_count()} processors at the start", flush=True)
    results, waited = [], 0
    for name in [n for n in names if CASES[n].boot == "none"]:
        results.append(run_case(name, ctx))
    for boot in BOOTS:
        wanted = [n for n in names if CASES[n].boot == boot]
        if not wanted:
            continue
        if ctx.initrd is None:
            ctx.initrd, said = guest.initramfs(CACHE)
            print(f"xzemu: {said}", flush=True)
        ran, queued = run_boot(boot, wanted, ctx, a.wait)
        results += ran
        waited += queued
    passed = sum(1 for r in results if r[1])
    failed = len(results) - passed
    print(f"xzemu: {passed} passed, {failed} failed, of {len(results)} cases; host load {load[0]:.1f} {load[1]:.1f} {load[2]:.1f} "
          f"at the start; {time.time() - started:.0f} s, {waited:.0f} s of it waiting for a machine", flush=True)
    if len(names) < len(CASES):
        print(f"xzemu: NOT the whole set: {len(CASES) - len(names)} cases were not run: {groups([n for n in CASES if n not in names])}", flush=True)
    return 0 if failed == 0 and results else 1


if __name__ == "__main__":
    sys.exit(main())
