# SPDX-License-Identifier: GPL-2.0-only
"""The SoC: the fuses and the temperature sensor, the graphics supply's power domain, the
timers on the isolated core, and looking inside the kernel with tracefs. What the machine
holds is read from the machine itself over its monitor, so nothing here restates xz-emu's
tables."""
import json
import re
import time

from ..machine import HUNG_S
from . import case

OCOTP_SHADOW = 0x021BC400  # the fuse controller's shadow registers, a word each 0x10 apart
ANA1 = 0x0E  # the temperature sensor's calibration word
NVMEM = "/sys/bus/nvmem/devices/imx-ocotp0/nvmem"
ZONE = "/sys/class/thermal/thermal_zone0"
GPUS = ("130000.gpu", "134000.gpu")
GPC_REFUSALS = ("no-register", "read-only", "user-access", "pdn-without-pcr", "dvfsc-write")
TRACING = "/sys/kernel/tracing"


def millicelsius(ana1, count):
    """imx_thermal's formula for the i.MX6Q from the calibration word (its imx_init_calib)."""
    n1 = ana1 >> 20
    c1 = 10_000_000 * 1000 // (15423 * n1 - 4148468)
    c2 = n1 * c1 + 28581
    return c2 - count * c1


@case("fuses.words")
def fuses_words(ctx):
    """The fuse driver reads the machine's fuse words: all 128, as the fuse controller's
    shadow registers hold them."""
    m = ctx.m
    out = m.out(f"od -An -v -tx4 {NVMEM}").split()
    words = [int(w, 16) for w in out]
    shadow = [m.qmp.word(OCOTP_SHADOW + 0x10 * i) for i in range(128)]
    differ = [i for i in range(min(len(words), 128)) if words[i] != shadow[i]]
    ok = len(words) == 128 and not differ
    return ok, f"{len(words)} words read; differing from the machine's: {differ[:8] or 'none'}; nonzero: " + \
        ", ".join(f"{i:#04x}={w:#010x}" for i, w in enumerate(words) if w)


@case("fuses.revision")
def fuses_revision(ctx):
    """The kernel names the unit's silicon revision, read from the machine's revision word."""
    rev = ctx.m.qmp.word(0x020C8260)  # the anatop digital program register
    want = f"silicon rev {(rev >> 8 & 0xFF) + 1}.{rev & 0xFF}"
    line = re.search(r"CPU identified as \S+, silicon rev \S+", ctx.m.console())
    return line is not None and want in line[0], f"the kernel: {line[0] if line else 'nothing'}; the machine's word {rev:#010x}"


@case("thermal.binds")
def thermal_binds(ctx):
    """The thermal driver binds on the calibration word and reports the temperature its
    formula gives for the die's count."""
    m = ctx.m
    ana1 = m.qmp.word(OCOTP_SHADOW + 0x10 * ANA1)
    count = m.qmp.get("/machine/tempmon", "die-count")
    zone = m.out(f"cat {ZONE}/type {ZONE}/temp").split()
    want = millicelsius(ana1, count)
    return zone == ["imx_thermal_zone", str(want)], f"zone {' '.join(zone)}; the formula from {ana1:#010x} and count {count}: {want}"


@case("thermal.warmer")
def thermal_warmer(ctx):
    """A warmer die, set on the machine, reads warmer, and cools again."""
    m = ctx.m
    count = m.qmp.get("/machine/tempmon", "die-count")
    before = int(m.out(f"cat {ZONE}/temp"))
    m.qmp.set("/machine/tempmon", "die-count", count - 30)
    warm = int(m.out(f"sleep 0.2; cat {ZONE}/temp"))
    m.qmp.set("/machine/tempmon", "die-count", count)
    again = int(m.out(f"sleep 0.2; cat {ZONE}/temp"))
    return warm > before and again == before, f"{before} at count {count}; {warm} at {count - 30}; {again} back at {count}"


def gpc(m):
    return {n: m.qmp.get("/machine/gpc", "count-" + n) for n in GPC_REFUSALS + ("pu-off", "pu-on")}


def supplied(c, gap):
    """The domain is on when it went off fewer times more than on than at rest (`gap`, from
    `resting`): the counts run on over a restart of the machine, which leaves the domain on
    without a count, so only their difference against the rest's says where it stands."""
    return c["pu-off"] - c["pu-on"] < gap


def resting(ctx):
    """The counts with neither core used, once they have stood still, and their gap."""
    m = ctx.m
    for gpu in GPUS:
        use(ctx, gpu, False)
    c = gpc(m)
    end = time.time() + 5
    while time.time() < end:
        m.passes(0.4)
        again = gpc(m)
        idle = all(m.out(f"cat /sys/bus/platform/devices/{g}/power/runtime_status") == "suspended" for g in GPUS)
        if again == c and idle:
            break
        c = again
    return c, c["pu-off"] - c["pu-on"]


def settle(m, test, seconds):
    end = time.time() + seconds
    while True:
        c = gpc(m)
        if test(c) or time.time() > end:
            return c
        m.passes(0.1)


def use(ctx, gpu, on):
    ctx.m.out(f"echo {'on' if on else 'auto'} > /sys/bus/platform/devices/{gpu}/power/control")


@case("pd.on-when-used")
def pd_on_when_used(ctx):
    """The graphics supply is switched on through the power controller while a core is used
    (the core's device held active)."""
    m = ctx.m
    idle, gap = resting(ctx)
    use(ctx, GPUS[1], True)
    on = settle(m, lambda c: supplied(c, gap), 3)
    status = m.out(f"cat /sys/bus/platform/devices/{GPUS[1]}/power/runtime_status")
    use(ctx, GPUS[1], False)
    ok = supplied(on, gap) and on["pu-on"] > idle["pu-on"] and status == "active"
    return ok, f"at rest: on {idle['pu-on']} times, off {idle['pu-off']}; with the 2D core held active ({status}): on {on['pu-on']}, off {on['pu-off']}"


@case("pd.off-when-idle")
def pd_off_when_idle(ctx):
    """Off when neither graphics core is used, on again for the next use."""
    m = ctx.m
    _, gap = resting(ctx)
    seen = []
    for gpu in GPUS:
        use(ctx, gpu, True)
        on = settle(m, lambda c: supplied(c, gap), 3)
        use(ctx, gpu, False)
        off = settle(m, lambda c: not supplied(c, gap), 3)
        seen.append((gpu, supplied(on, gap), not supplied(off, gap), on["pu-on"], off["pu-off"]))
    ok = all(s[1] and s[2] for s in seen) and seen[1][3] > seen[0][3]
    return ok, "; ".join(f"{g}: on while used {a}, off once idle {b} (on {n} times, off {f})" for g, a, b, n, f in seen)


@case("pd.untouched-off")
def pd_untouched_off(ctx):
    """No graphics core register is touched while its supply is off, and the power controller
    refused nothing."""
    m = ctx.m
    unpowered = {core: m.qmp.get("/machine/" + core, "unpowered") for core in ("gpu2d", "gpu3d")}
    refused = {k: v for k, v in gpc(m).items() if v and k in GPC_REFUSALS}
    return not any(unpowered.values()) and not refused, f"accesses while off {unpowered}; refused {refused or 'nothing'}"


@case("timers.isolated-wake")
def timers_isolated_wake(ctx):
    """A thread alone on core 3 at real-time priority, sleeping one period at a time, wakes on
    time: 300 sleeps of 23 ms, a median under 10 ms late and fewer than one in five over 10 ms
    (the worst wake is the host's on a busy host, and not bounded)."""
    out = ctx.m.out("xzt sleeps 3 85 300 23", timeout=60)
    w = dict(zip(out.split()[0::2], out.split()[1::2], strict=False))
    try:
        ok = w["pinned"] == "1" and w["fifo"] == "1" and w["count"] == "300" and int(w["median_us"]) < 10_000 \
            and int(w["over10ms"]) < 60
    except (KeyError, ValueError):
        ok = False
    return ok, out


def cpu_list(text):
    """The processors of a list as the kernel writes one: "0-1,3"."""
    cpus = set()
    for part in text.strip().split(","):
        lo, _, hi = part.partition("-")
        cpus.update(range(int(lo), int(hi or lo) + 1))
    return cpus


def irqs_sent_to(m):
    """The processors the kernel's interrupts are sent to by default: the command line's
    irqaffinity, as /proc/irq/default_smp_affinity's mask."""
    mask = int(m.out("cat /proc/irq/default_smp_affinity").strip().replace(",", ""), 16)
    return {cpu for cpu in range(mask.bit_length()) if mask >> cpu & 1}


@case("irq.threads-placed")
def irq_threads_placed(ctx):
    """Every interrupt thread may run only where the kernel's interrupts are sent (the command
    line's irqaffinity): none on the isolated processor. That holds for the threads of a
    chained domain's interrupts too (the IPU's, a GPIO bank's), which no interrupt chip gives
    an affinity."""
    m = ctx.m
    sent = irqs_sent_to(m)
    isolated = m.out("cat /sys/devices/system/cpu/isolated").strip()
    out = m.out("for p in /proc/[0-9]*; do read c < $p/comm || continue; case $c in irq/*) "
                "echo $c $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' $p/status);; esac; done 2>/dev/null")
    threads = [line.split() for line in out.splitlines() if len(line.split()) == 2]
    outside = [f"{name} on {cpus}" for name, cpus in threads if not cpu_list(cpus) <= sent]
    ok = bool(threads) and not outside
    return ok, (f"{len(threads)} interrupt threads; interrupts are sent to processors {sorted(sent)}, isolated: {isolated or 'none'}; "
                + (f"{len(outside)} allowed elsewhere: {', '.join(outside[:8])}{' ...' if len(outside) > 8 else ''}" if outside else "none allowed elsewhere"))


@case("probing.tracers")
def probing_tracers(ctx):
    """The function tracer and the latency tracers are offered."""
    offered = ctx.m.out(f"cat {TRACING}/available_tracers").split()
    return all(t in offered for t in ("function", "osnoise", "timerlat")), " ".join(offered)


@case("probing.kprobe")
def probing_kprobe(ctx):
    """A kprobe event counts a function's calls through tracefs and the kernel goes on: one
    on ksys_read records five commands' reads, and is removed again."""
    rc, out = ctx.m.sh(f"cd {TRACING} && echo 'p:xzprobe ksys_read' > kprobe_events && echo > trace && "
                       "echo 1 > events/kprobes/xzprobe/enable && "
                       "for i in 1 2 3 4 5; do dd if=/proc/version of=/dev/null bs=64 count=1 2>/dev/null; done; "
                       "echo 0 > events/kprobes/xzprobe/enable; grep -c '^ *dd-[0-9]* .*xzprobe:' trace; "
                       "echo '-:xzprobe' >> kprobe_events; grep -c xzprobe kprobe_events; true")
    words = out.split()
    alive = ctx.m.sh("true")[0] == 0
    ok = rc == 0 and len(words) == 2 and words[0].isdigit() and int(words[0]) >= 5 and words[1] == "0" and alive
    return ok, f"reads recorded from dd, probes left: {' '.join(words)}; the kernel goes on: {alive}"


@case("machine.mark")
def machine_mark(ctx):
    """The machine's mark of its clock is the asker's own: asked of a stopped machine it does not
    come, and reads as not come even when asked with the number the last mark came with; it comes
    when the machine runs, at a time no earlier than the mark before; 0 is refused as a number.
    (The machine's, not the kernel's: what every case's bracket of the guest's clock stands on.)"""
    m = ctx.m
    first = m.mark()
    number = m.qmp.get("/machine", "clock-mark")
    m.qmp.cmd("stop")
    try:
        m.qmp.set("/machine", "clock-mark", number)
        time.sleep(0.2)  # a poll of the host's: the machine may be stopped
        stopped = m.qmp.get("/machine", "clock-mark")
        try:
            m.qmp.set("/machine", "clock-mark", 0)
            zero = "taken"
        except RuntimeError:
            zero = "refused"
    finally:
        m.qmp.cmd("cont")
    hung = time.time() + HUNG_S
    while time.time() < hung and m.qmp.get("/machine", "clock-mark") != number:
        time.sleep(0.001)  # a poll of the host's: the machine may be stopped
    came = m.qmp.get("/machine", "clock-mark")
    second = m.qmp.get("/machine", "clock-mark-ns") / 1e9
    after = m.mark()
    ok = number != 0 and stopped == 0 and zero == "refused" and came == number and first <= second <= after
    return ok, (f"asked again with the last mark's number of a stopped machine: reads {stopped} (0: not come); 0 as a number: {zero}; "
                f"running again it came: {came == number}, {second - first:.3f} s of the machine's clock after the mark before and "
                f"{after - second:.3f} s before the next")


ROUND_PASS_S = 1.0  # the kernel's last stop_machine pass of boot on a counted clock: 0.06 s with the round bounded, 8.9 s and more without


@case("machine.round")
def machine_round(ctx):
    """A counted machine's processors take bounded rounds of turns: the machine's `round-ns` reads
    what the start recorded and is at least 1,000 ns, a round of under 1,000 ns is refused and changes
    nothing, and the kernel's last stop_machine pass of boot (one processor flushing the TLB a page
    at a time, the others spinning: `Freeing unused kernel image` to `Run /init`) takes under a
    second of the kernel's clock. A machine on the host's clock has no bound and refuses the
    same, and the pass's time by the kernel's stamps is reported, not asserted. (The machine's, not
    the kernel's: without the bound a counted boot's clock differs from run to run.)"""
    m = ctx.m
    clock = json.loads((m.run / "machine.json").read_text())["clock"]
    reads = m.qmp.get("/machine", "round-ns")
    try:
        m.qmp.set("/machine", "round-ns", 999)
        small = f"taken (it then read {m.qmp.get('/machine', 'round-ns')} and was put back)"
        m.qmp.set("/machine", "round-ns", reads)  # the machine as it was found, for the cases after
    except RuntimeError:
        small = "refused"
    after = m.qmp.get("/machine", "round-ns")
    rc, log = m.sh("dmesg", 60)
    at = {}
    for line in log.splitlines():
        for key, text in (("freeing", "Freeing unused kernel image"), ("init", "Run /init as init process")):
            found = re.match(r"\[\s*([0-9.]+)\]", line)
            if text in line and found and key not in at:
                at[key] = float(found[1])
    if rc != 0 or len(at) != 2:
        return False, f"the kernel's log does not hold both lines of the pass (dmesg ended {rc}; found {sorted(at)})"
    took = at["init"] - at["freeing"]
    said = f"`round-ns` reads {reads} ns, 999 is {small} and it reads {after} after; the pass took {took:.3f} s of the kernel's clock"
    if not ctx.counted:
        return (clock.get("kind") == "host" and reads == 0 and small == "refused" and after == 0,
                said + "; on the host's clock: no bound, the time not asserted")
    return (clock.get("kind") == "counted" and reads == clock.get("round_ns") and reads >= 1000 and small == "refused"
            and after == reads and took < ROUND_PASS_S, said + f"; the start recorded {clock}")
