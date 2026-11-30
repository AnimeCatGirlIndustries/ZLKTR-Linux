#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""xzii's emulator check, frozen at xzii bfd982e7: boot xzii's frozen deck software on the XZ
machine with a kernel of the store and walk the table of cases in cases/__init__.py. Exit status
is the verdict; one PASS or FAIL line per assertion.

    uv run --project xz xz/tests/emu/frozen/check.py KEY [--keep] [--wait SECONDS] [--only <case>[,<case>...]] [--list] [--port N]

What it is, what it reads and its known failures: README.md in this directory.
"""
import argparse, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import frozen
import nandimg
import cases
from lib import Machine, TOOLS
import services, xzemu
from rundir import RunDir

BOOT_TIMEOUT_S = 180


def machine_files(variant):
    """The kernel and the emulator's tree of a variant from the kernel store, and xzii's frozen
    root of that variant."""
    return (frozen.kernel_file(variant, "zImage"), frozen.kernel_file(variant, "imx6q-xdj-xz-emu.dtb"),
            frozen.path(f"rootfs/{variant}/initramfs.cpio.gz"))
# The case run on its own machine, the recovery kernel and root, after the deck's cases
RECOVERY = "recovery"


def arguments(argv):
    """The check's options. --help prints the usage and an unknown option is refused, both before
    anything is asked of the builds or a machine is started."""
    p = argparse.ArgumentParser(prog="check.py", description="Boot xzii's frozen deck software on the XZ machine with a kernel of the store and walk the cases.",
                                epilog="xz/tests/emu/frozen/README.md.", allow_abbrev=False)
    p.add_argument("key", nargs="?", help="the kernel's key in the store (xzk path KEY VARIANT); not needed with --list")
    p.add_argument("--keep", action="store_true", help="leave the machine running after the cases")
    p.add_argument("--wait", type=int, metavar="SECONDS", default=0,
                   help="wait this long, in the emulator lease's queue, for a place, instead of stopping at once")
    p.add_argument("--sole", action="store_true",
                   help="take the host to itself: both of the emulator lease's places (timing cases beside a second machine are unmeasured)")
    p.add_argument("--only", metavar="CASE[,CASE...]", help="run only these cases (see --list)")
    p.add_argument("--list", action="store_true", help="name the cases and stop")
    p.add_argument("--port", type=int, metavar="N", help="the host port for the machine's SSH")
    return p.parse_args(argv)


def main(argv=None):
    a = arguments(sys.argv[1:] if argv is None else argv)
    if a.list:
        for name in cases.CASES + [RECOVERY]:
            print(f"{name}: {' '.join((cases.load(name).__doc__ or '').split())}")
        return 0
    keep, only = a.keep, a.only.split(",") if a.only is not None else None
    if a.key is None:
        sys.exit("check.py: the kernel's key is needed (see --help)")
    # the kernel from the store, after its checks; xzii's builds and facts from the frozen
    # store, each file against the manifest's hash
    refused = frozen.use_kernel(a.key)
    if refused:
        sys.exit(refused)
    wrong = frozen.verify()
    if wrong:
        sys.exit("the frozen store does not match its manifest:\n  " + "\n  ".join(wrong))
    # the machine is the emulator project's: its QEMU build, started by its command
    xzemu.require_build()
    table = cases.CASES
    if only is not None:
        unknown = [n for n in only if n not in table + [RECOVERY]]
        if unknown:
            sys.exit(f"no such case: {', '.join(unknown)} (see --list)")
    chosen = [n for n in table if only is None or n in only]
    recovery = only is None or RECOVERY in only

    rundir = RunDir(frozen.CACHE)
    work = str(rundir.path)
    port = a.port if a.port is not None else xzemu.free_port()
    m = Machine(work, port)
    for tool in TOOLS:
        subprocess.run(["zig", "cc", "-target", "arm-linux-musleabihf", "-mcpu=cortex_a9", "-static", "-O1",
                        "-o", m.path(tool), os.path.join(HERE, "guest", tool + ".c")], check=True)
    nandimg.make(m.path("nand.img"))
    machine = xzemu.direct(work, port, *machine_files("utility"), m.path("nand.img"), gpu_logs=True, wait=a.wait, sole=a.sole)
    q = subprocess.Popen(machine, stdout=subprocess.DEVNULL, stderr=open(m.path("qemu.stderr"), "wb"))
    try:
        # the machine starts once `xs` has a place of the lease for it (it queues, first come,
        # first served, for --wait SECONDS); refused, it exits with the holders named
        started(q, m.path("qemu.stderr"))
        # the host's clock, so a guest event can be matched to samples taken outside the machine
        print(f"machine started at {time.strftime('%H:%M:%S')} (host time), {host_load()}, {xzemu.build_hash()}, lease process {q.pid}", flush=True)
        print(f"kernel {a.key}, frozen store {frozen.STORE}", flush=True)
        deadline = time.time() + BOOT_TIMEOUT_S
        while time.time() < deadline and m.boots() == 0:
            if q.poll() is not None:
                sys.exit(f"the machine did not start: see {m.path('qemu.stderr')}")
            time.sleep(1)
        m.wait_boot(0, deadline)
        m.install_tools()
        m.connect()
        for name in chosen:
            m.drain()
            cases.load(name).run(m)
        if keep:
            print(f"left running: SSH on {port}, run directory {rundir.keep(q.pid)} (removed by this checkout's next run once the machine has gone)", flush=True)
            return 0 if m.ok else 1
        if recovery:
            stop(q)
            q = None
            m.ok &= boot_recovery(work, a.wait, a.sole)
    finally:
        if keep and q is not None and q.poll() is None:
            os._exit(0 if m.ok else 1)
        if q is not None:
            stop(q)
        left = rundir.close(m.ok)
        if left is not None:
            print(f"left for inspection, without its images: {left}")
    return 0 if m.ok else 1


def host_load():
    """The host's load averages, printed at each machine's start: the guest's clock is the
    host's, so a QEMU starved by the host's other work sees its timers jump, and a timing case
    that fails on a loaded host is read against this (docs/components/emulator/spec/README.md,
    The check)."""
    one, five, fifteen = os.getloadavg()
    return f"host load {one:.1f} {five:.1f} {fifteen:.1f} on {os.cpu_count()} processors"


def started(q, stderr):
    """Wait until the machine `q` holds its place of the emulator lease; stop with what it said
    when it ended first (a refusal names the holders)."""
    while q.poll() is None and not services.held_by(q.pid):
        time.sleep(1)
    if q.poll() is not None:
        sys.exit(f"the machine did not start: {open(stderr).read().strip() or 'see ' + stderr}")


def stop(q):
    q.terminate()
    try:
        q.wait(10)
    except subprocess.TimeoutExpired:
        q.kill()


def boot_recovery(work, wait, sole):
    """Boot the recovery kernel and root on a machine of their own, in `work`/recovery, run the
    recovery case on it and stop it. True when every assertion passed."""
    run = os.path.join(work, RECOVERY)
    os.makedirs(run, exist_ok=True)
    port = xzemu.free_port()
    r = Machine(run, port)
    nandimg.make(r.path("nand.img"))
    machine = xzemu.direct(run, port, *machine_files("recovery"), r.path("nand.img"), wait=wait, sole=sole)
    q = subprocess.Popen(machine, stdout=subprocess.DEVNULL, stderr=open(r.path("qemu.stderr"), "wb"))
    try:
        started(q, r.path("qemu.stderr"))
        print(f"recovery machine started at {time.strftime('%H:%M:%S')} (host time), {host_load()}, {xzemu.build_hash()}, lease process {q.pid}", flush=True)
        deadline = time.time() + BOOT_TIMEOUT_S
        while time.time() < deadline and r.ssh("true")[0] != 0:
            if q.poll() is not None:
                r.check(f"recovery: the machine starts (see {r.path('qemu.stderr')})", False)
                return False
            time.sleep(2)
        r.check("recovery: the recovery kernel and root start and answer on SSH", time.time() < deadline)
        if r.ok:
            r.connect()
            cases.load(RECOVERY).run(r)
    finally:
        stop(q)
    return r.ok


if __name__ == "__main__":
    sys.exit(main())
