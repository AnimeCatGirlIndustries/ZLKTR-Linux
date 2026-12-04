# SPDX-License-Identifier: GPL-2.0-only
"""xzemu: the kernel's own cases on the emulator, one property each, on a key of the store.

    uv run --project xz xzemu KEY [CASE...] [--wait SECONDS] [--list]

Every case, or the named ones (a name or a group: `link`, `nand.ecc`, ...). One PASS or FAIL line
a case with what it read, then the counts, the host's load at the start and the time taken;
exit 0 only if every case passed. What it boots and how: xz/docs/kernel/notes/emu-cases.md."""
import argparse
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

from xzk import store

from . import guest, nand
from .cases import BOOTS, CASES, Context
from .machine import Machine

HERE = Path(__file__).resolve().parent
XZ = HERE.parents[2]
REPO = XZ.parent
CACHE = XZ / ".cache" / "xzemu"
VARIANTS = ("utility", "recovery", "release")
BOOT_S = 240


def emulator():
    """xz-emu's command: $XZ_EMU's checkout, else `xz-emu` beside the main checkout."""
    named = os.environ.get("XZ_EMU")
    base = Path(named) if named else REPO.resolve()
    if not named:
        # the main checkout's parent: a worktree lies under the main checkout's .claude/
        common = (REPO / ".git")
        if common.is_file():
            gitdir = Path(common.read_text().split(":", 1)[1].strip())
            base = gitdir.parents[2]
        base = base.parent / "xz-emu"
    path = base / ".venv" / "bin" / "xz-emu"
    if not path.exists():
        sys.exit(f"xzemu: no xz-emu command at {path}: `uv sync` there, or set XZ_EMU to its checkout")
    return path


def chosen(names):
    if not names:
        return list(CASES)
    picked = [c for c in CASES if any(c == n or c.startswith(n + ".") for n in names)]
    unknown = [n for n in names if not any(c == n or c.startswith(n + ".") for c in CASES)]
    if unknown:
        sys.exit(f"xzemu: no such case: {', '.join(unknown)} (see --list)")
    return picked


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
    and stop it. Returns the results."""
    results = []
    rd = RunDir(boot)
    image = rd.path / "nand.img"
    nand.make(image)
    variant = ctx.variants[boot]
    m = Machine(rd.path, ctx.emu, variant / "zImage", variant / "imx6q-xdj-xz-emu.dtb", ctx.initrd, image)
    ok = False
    try:
        m.start(wait)
        print(f"{boot} machine started at {time.strftime('%H:%M:%S')}, process {m.proc.pid}, SSH port {m.port}", flush=True)
        up = m.wait_agent(time.time() + BOOT_S)
        if not up:
            for name in names:
                results.append(report(name, False, f"the {boot} machine's agent did not answer within {BOOT_S} s"))
            return results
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
                results.append(report(name, False, "not run: the machine was lost by a case before it"))
        ok = all(r[1] for r in results)
        return results
    finally:
        m.stop()
        left = rd.close(keep=not ok)
        if left:
            print(f"{boot} machine's run directory kept (without its NAND image): {left}", flush=True)


def report(name, ok, detail):
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
    return name, ok, detail


def run_case(name, ctx):
    c = CASES[name]
    try:
        ok, detail = c.fn(ctx)
    except Exception as e:  # a case that broke is a failed case, with where
        tb = traceback.extract_tb(e.__traceback__)[-1]
        ok, detail = False, f"the case raised {type(e).__name__}: {e} ({Path(tb.filename).name}:{tb.lineno})"
    return report(name, bool(ok), detail)


def main(argv=None):
    p = argparse.ArgumentParser(prog="xzemu", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("key", nargs="?", help="a key (or commit) of the kernel store")
    p.add_argument("cases", nargs="*", help="cases or groups to run (default: all)")
    p.add_argument("--wait", type=int, default=0, metavar="SECONDS", help="queue this long for the emulator lease")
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
    names = chosen(a.cases)
    variants, record = {}, None
    try:
        for v in VARIANTS:
            entry, record = store.require(a.key, v)
            variants[v] = entry / v
    except store.Refused as refusal:
        sys.exit(f"xzemu: {refusal}")
    print(f"xzemu: key {entry.name}, commit {record['source']['commit']}; host load {load[0]:.1f} {load[1]:.1f} {load[2]:.1f} "
          f"on {os.cpu_count()} processors at the start", flush=True)
    ctx = Context(key=entry.name, record=record, variants=variants, repo=REPO, cache=CACHE)
    results = []
    for name in [n for n in names if CASES[n].boot == "none"]:
        results.append(run_case(name, ctx))
    for boot in BOOTS:
        wanted = [n for n in names if CASES[n].boot == boot]
        if not wanted:
            continue
        if ctx.initrd is None:
            ctx.emu = emulator()
            ctx.initrd, said = guest.initramfs(CACHE)
            print(f"xzemu: {said}", flush=True)
        results += run_boot(boot, wanted, ctx, a.wait)
    passed = sum(1 for r in results if r[1])
    failed = len(results) - passed
    print(f"xzemu: {passed} passed, {failed} failed, of {len(results)} cases; host load {load[0]:.1f} {load[1]:.1f} {load[2]:.1f} "
          f"at the start; {time.time() - started:.0f} s", flush=True)
    return 0 if failed == 0 and results else 1


if __name__ == "__main__":
    sys.exit(main())
