# SPDX-License-Identifier: GPL-2.0-only
"""The cases that end the machine's run of the kernel: the watchdog's reset, a panic's restart,
the two power-offs, a stuck NAND chip that only a reset brings back. They run last on the
utility machine, each leaving it started again for the next; and the recovery variant's
console kept over a restart, on its own machine."""
import re
import secrets
import threading
import time

from .. import nand as image
from .. import tree
from ..machine import HUNG_S, RESET_S
from . import case
from .links import JOGS, Background, at_rest, content, facts, good, link_case, power_reply, stamp
from .nand import mtds, scratch


def detached(ctx, cmd):
    """A command whose end the agent will not see (the machine goes down under it)."""
    threading.Thread(target=lambda: ctx.m.sh(cmd, timeout=20), daemon=True).start()


def back(ctx):
    """Wait for the agent after the machine started again; the links at rest again."""
    up = ctx.m.wait_agent()
    if up:
        ctx.booted()
    return up


def last_frames(m):
    return m.qmp.get("/machine/mcu-erp", "last-frames")


def jogs_standing_by(m):
    """Each jog's model as its standby leaves it: the display dark, the four lights, the
    backlight and the ring off."""
    got = {j: m.far(j, "display-dark", "lights", "backlight", "ring") for j in JOGS}
    return all(g["display-dark"] and g["lights"] == 0 and g["backlight"] == 0 and not g["ring"] for g in got.values()), got


def watch_power_off(m, frames, seconds):
    """Read the far ends together until the supply goes (or the machine shuts down): how many
    readings saw the mute still open with the mixer prepared, so about to put the DSP in reset,
    or a jog standing by; the last frames sent, the machine's status, whether the supply is still
    on, and the jogs as they stood at the last reading with the supply on."""
    over = m.limit(seconds)
    status, supply, early, sent, jogs = "", True, 0, 0, (False, {})
    while status != "shutdown" and supply and not over():
        prepared_there = m.far("mixer", "prepared")["prepared"]
        standing = jogs_standing_by(m)
        sent = last_frames(m) - frames
        # the mute read after them: open now is open then
        early += bool((prepared_there or standing[0]) and m.qmp.get("/machine/mcu-erp", "mute-line"))
        status = m.status()
        supply = bool(m.qmp.get("/machine/mcu-erp", "supply"))
        if supply or not jogs[1]:
            jogs = standing
    # the supply read gone after the status was read: the machine stops a moment after the
    # supply goes, so read its status again until it does (or the watch's time is up)
    while not supply and status != "shutdown" and not over():
        time.sleep(0.05)  # a poll of the host's: the machine may be stopped
        status = m.status()
    return early, sent, status, supply, jogs


LAST_FRAME_LINES = ("power-off: the last frame is going to the power controller", "power-off: the mute is closed")


def said_in_order(text):
    """The driver's lines: the last frame goes, then the mute is closed, then the mixer and both
    jogs are prepared for standby."""
    lines = LAST_FRAME_LINES
    after = [f"the {label} is prepared for standby" for label in ("mixer",) + JOGS]
    return all(x in text for x in (*lines, *after)) and text.index(lines[0]) < text.index(lines[1]) < min(text.index(x) for x in after)


def mute_open(ctx):
    """The mute open, as a running deck has it: asked for and waited for where it is not."""
    from .power import up_open
    line = lambda: bool(ctx.m.qmp.get("/machine/mcu-erp", "mute-line"))  # noqa: E731
    if not line():
        up_open(ctx)
    return line()


@case("wdt.reset")
def wdt_reset(ctx):
    """Kicks that stop reset the machine one period later: a 5 s period, three kicks a second
    apart, then none."""
    m = ctx.m
    resets = m.resets()
    zero, width = m.uptime_at_zero()
    out = m.out("xzt wdt /dev/watchdog 5 3 1000", timeout=HUNG_S)

    # both ends on the guest's clock: the last kick's own stamp (CLOCK_MONOTONIC), and the uptime
    # the machine was reset at
    stamp = re.search(r"last kick at (\d+)", out)
    kicked = int(stamp.group(1)) / 1e9 if stamp else None
    at = m.wait_reset(resets, zero)
    took = at - kicked if at is not None and kicked is not None else None
    up = back(ctx)
    ok = "timeout 5" in out and took is not None and 4.5 <= took <= 5.5 and up
    return ok, (f"{' '.join(out.split()[:2])}; reset {took if took is None else round(took, 1)} s after the last kick "
                f"(the guest's clock, from the kick's own stamp, to {width * 1000:.0f} ms); started again: {up}")


@case("panic.restart")
def panic_restart(ctx):
    """A panic restarts the machine 10 s later (init exits: "Attempted to kill init"), and the
    utility kernel finds the panic in pstore after the restart (the ramoops region, every variant)."""
    m = ctx.m
    resets = m.resets()
    zero, width = m.uptime_at_zero()
    seen = len(m.console())
    m.out("touch /tmp/panic")
    said = m.until(lambda: "Kernel panic" in m.console()[seen:], RESET_S)
    at = m.wait_reset(resets, zero)
    line = next((x for x in m.console()[seen:].splitlines() if "Kernel panic" in x), "")
    # both ends on the guest's clocks: the line's own stamp (the kernel's log clock, which starts
    # within milliseconds of its uptime), and the uptime the machine was reset at
    stamp = re.search(r"\[\s*(\d+\.\d+)\] Kernel panic", line)
    took = at - float(stamp.group(1)) if at is not None and stamp else None
    up = back(ctx)
    # the panic's record and the console before it, kept across the reset in the ramoops region
    kept = m.out("cat /sys/fs/pstore/dmesg-ramoops-0 /sys/fs/pstore/console-ramoops-0 2>/dev/null | grep -c 'Kernel panic'") if up else ""
    ok = said and took is not None and 9.5 <= took <= 10.5 and up and kept.strip() not in ("", "0")
    return ok, (f"{line.strip()[:100]}; reset {took if took is None else round(took, 1)} s after the line's stamp, on the guest's clock to {width * 1000:.0f} ms; started again: {up}; "
                f"the panic in pstore after: {kept.strip() or 'no file'} lines")


RDAR = 0x02188010           # the FEC's receive ring: bit 24 set while it takes buffers from it
RDAR_ACTIVE = 1 << 24


@case("net.fec-stopped")
def net_fec_stopped(ctx):
    """The FEC receives nothing more once the kernel has shut its devices down, as it does before a
    kexec too: its receive ring, active with the interface up, is not after a halt. Left active it
    writes the next packet into memory the next kernel uses. With the interface down the halt ends
    the same way. Neither says WARNING, BUG or Oops, or that the FEC's transmit stop did not complete."""
    m = ctx.m
    before = m.qmp.word(RDAR)
    got = {}
    # the agent is reached through this interface: the line that takes it down halts as well
    for state, first in (("up", ""), ("down", "ifconfig eth0 down; ")):
        seen = len(m.console())
        detached(ctx, f"{first}echo eth0 is $(cat /sys/class/net/eth0/operstate) > /dev/kmsg; halt -f")
        halted = m.until(lambda seen=seen: "System halted" in m.console()[seen:], RESET_S)
        as_asked = f"eth0 is {state}" in m.console()[seen:]
        said = [x for x in m.console()[seen:].splitlines() if any(w in x for w in ("WARNING", "BUG", "Oops", "did not complete"))]
        got[state] = as_asked, bool(halted), m.qmp.word(RDAR), said
        m.qmp.cmd("system_reset")
        if not back(ctx):
            return False, f"not started again after the halt with the interface {state}"
    ok = before == RDAR_ACTIVE and all(x == (True, True, 0, []) for x in got.values())
    return ok, (f"the receive ring's register with the interface up {before:#010x}; the interface as asked, halted, the register after, warnings: "
                + "; ".join(f"{k}: {a}, {h}, {r:#010x}, {w}" for k, (a, h, r, w) in got.items()))


STATSTOP = 0x020EC008       # the SDMA's STATSTOP: a bit for each channel enabled


@case("sound.dma-stopped")
def sound_dma_stopped(ctx):
    """No sound DMA goes on once the kernel has shut its devices down, as it does before a kexec
    too: with a stream playing on each link and the record input read, their channels, enabled
    until then, are not after a halt. Left running they write into memory the next kernel uses."""
    m = ctx.m
    seen = len(m.console())
    detached(ctx, "for s in 'D0p p' 'D1p p' 'D1c c'; do xzt pcm /dev/snd/pcmC0$s 4410000 & done; sleep 2; "
                  "echo streams are open > /dev/kmsg; sleep 2; halt -f")
    opened = m.until(lambda: "streams are open" in m.console()[seen:], RESET_S)
    running = m.qmp.word(STATSTOP) & ~1
    halted = m.until(lambda: "System halted" in m.console()[seen:], RESET_S)
    after = m.qmp.word(STATSTOP)
    said = [x for x in m.console()[seen:].splitlines() if any(w in x for w in ("WARNING", "BUG", "Oops"))]
    m.qmp.cmd("system_reset")
    up = back(ctx)
    ok = opened and running.bit_count() == 3 and halted and after == 0 and not said and up
    return ok, (f"channels enabled with two streams playing and one recording {running:#010x}, after the halt {after:#010x}; "
                f"halted {bool(halted)}; warnings {said}; started again {up}")


# The restart words every variant takes, and what each leaves for the loader in SRC_GPR10: bits 4:2
# how to come back (1 normally, 2 to maintenance, 3 to go on with an update, 4 to maintenance
# because the deck's program would not stay up), bit 30 the boot ROM's choice of the loader's
# second copy.
RESTART_BITS = 0x4000001C
RESTARTS = {"normal": 0x4, "maintenance": 0x8, "update": 0xC, "failed": 0x10,
            "secondary": 0x40000004, "secondary-maintenance": 0x40000008, "secondary-update": 0x4000000C}


@case("restart.modes")
def restart_modes(ctx):
    """A restart with a word leaves the loader what the word says, in the bits of SRC_GPR10 that
    only a power-on clears, whatever the restart before it left, and the link driver's two bits
    beside them set as they were (the mute opened first, so that both are); a word that is no mode leaves what stood, and a restart with no word
    what `normal` does. Every variant's tree has the same words."""
    from .power import GPR10
    m = ctx.m
    trees = {v: next((p for _, p in ctx.tree(v) if "syscon-reboot-mode" in tree.strings(p, "compatible")), {}) for v in ctx.variants}
    words = {v: {name[5:]: tree.cells(p, name)[0] for name in p if name.startswith("mode-")} for v, p in trees.items()}
    same = all(w == RESTARTS for w in words.values()) and all(
        tree.cells(p, "offset") == [GPR10 - 0x020D8000] and tree.cells(p, "mask") == [RESTART_BITS] for p in trees.values())
    got, beside = {}, mute_open(ctx) and m.qmp.word(GPR10) & 3 == 3
    asked = [*RESTARTS, "no-such-mode", ""]
    want = [*RESTARTS.values(), RESTARTS["secondary-update"], RESTARTS["normal"]]
    for word in asked:
        resets = m.resets()
        detached(ctx, f"xzt restart {word}" if word else "reboot -f")
        if m.wait_reset(resets) is None or not back(ctx):
            return False, f"the restart {word!r} did not bring the machine back: {m.silence}"
        now = m.qmp.word(GPR10)
        got[word] = now & RESTART_BITS
        beside = beside and now & 3 == 3
    ok = same and list(got.values()) == want and beside
    return ok, (f"every variant's tree with the same words: {same}{'' if same else ' ' + str({v: sorted(w) for v, w in words.items()})}; left for the loader "
                + ", ".join(f"{w or 'no word'} {v:#x}" for w, v in got.items()) + f"; the link driver's bits kept {beside}")


ROOT_AT = 0x14000000        # where `xzt kexec` puts the root image


@case("kexec.recovery-stick")
def kexec_recovery_stick(ctx):
    """Recovery started by kexec from the running utility kernel, with a stick (a GPT on it)
    left in its socket: its kernel, its root and its tree are read from the stick, the
    running kernel shuts its devices down and starts it, and it finds the stick at the same path
    from the USB bus on and reads the release on it. It says no WARNING, BUG or Oops."""
    from . import devices

    m = ctx.m
    recovery, root = ctx.variants["recovery"], ctx.initrd.read_bytes()
    files = {"zImage": (recovery / "zImage").read_bytes(), "root": root,
             "tree": tree.with_initrd((recovery / "imx6q-xdj-xz-emu.dtb").read_bytes(), ROOT_AT, ROOT_AT + len(root))}
    with devices.stick_with_a_release(ctx, gpt=True, **files) as (image, digest):
        devices.plug(ctx, image)
        there, whole, before = devices.stick_reads(ctx, digest)
        loaded = m.sh("mount -t exfat -o ro /dev/sda1 /mnt && xzt kexec /mnt/zImage /mnt/root /mnt/tree; s=$?; umount /mnt; exit $s", 120)
        if not (there and whole and loaded[0] == 0):
            return False, f"the stick at {before or 'no path'}, its release whole: {whole}; the load: {loaded[0]} {loaded[1]}; not started"
        seen, resets = len(m.console()), m.resets()
        start = Background(ctx, "xzt kexec start", 20)
        m.until(lambda: "Booting Linux" in m.console()[seen:] or not start.t.is_alive(), 30)
        if "Booting Linux" not in m.console()[seen:]:
            return False, f"the release read and the kernel loaded; not started by kexec: {start.join()}"
        up = m.wait_agent(cmd="grep -c ' recovery ' /proc/cmdline", says="1")
        silence, no_reset = m.silence, m.resets() == resets
        again, whole_again, after = devices.stick_reads(ctx, digest) if up else (False, False, "")
    said = [x for x in m.console()[seen:].splitlines() if any(w in x for w in ("WARNING", "BUG", "Oops"))]
    back_up = m.reboot()
    if back_up:
        ctx.booted()
    ok = up and no_reset and again and whole_again and before == after and not said and back_up
    return ok, (f"the stick at {before}, its release whole; recovery up by kexec: {bool(up)}{'' if up else ', ' + silence}, no reset: {no_reset}; "
                f"the stick after at the same path: {bool(after) and before == after}, its release whole: {whole_again}; "
                f"warnings {said}; the utility kernel again: {back_up}")


KEPT = "xzemu-kept"           # the volume the kernels of `kexec.round` hand on


def variant_running(ctx):
    """Which variant runs, by what it has: recovery's word on the command line; the release
    kernel has no copy of its configuration."""
    return ctx.m.out("grep -q ' recovery ' /proc/cmdline && echo recovery || { [ -e /proc/config.gz ] && echo utility || echo release; }")


def system_works(ctx, mark):
    """What a kernel started by another has to find working, whoever ran before it: the lines
    that do not hold. `mark` is the file this one adds to the volume it hands on."""
    from .devices import drm_card
    m = ctx.m
    wrong = []
    checks = {
        "the volume, written by the one before and mounted as it went": (
            "[ -e /sys/class/ubi/ubi0 ] || xzt ubi attach $(sed -n 's/^mtd\\([0-9]*\\):.*\"ubi\"$/\\1/p' /proc/mtd); mkdir -p /run/kept; "
            f"mount -t ubifs ubi0:{KEPT} /run/kept && cd /run/kept && sha256sum -c sums && head -c 300000 /dev/urandom > {mark} && "
            f"sha256sum {mark} >> sums && sync"),
        "the picture": f"xzt drm {drm_card(ctx)} 100 4",
        "the touch controller": "grep -q TSC2007 /sys/class/input/event*/device/name",
        "the restart words": "[ -e /sys/class/reboot-mode/syscon-reboot-mode/reboot_modes ]",
    }
    links = ["erp", "mixer", *JOGS]
    if variant_running(ctx) != "recovery":
        checks["the sound card"] = "grep -q ALPHATHETA /sys/class/sound/card*/id"
    for what, cmd in checks.items():
        status, said = m.sh(cmd, 60)
        if status != 0:
            wrong.append(f"{what}: {status} {' '.join(said.split())[-160:]}")

    def counts():
        """Each link's counts: its transfers, and everything that went wrong with one."""
        words = {label: m.out(f"cat /sys/class/misc/mcu-{label}/stats").split() for label in links}
        return {label: (int(w[1]), w[2:]) for label, w in words.items()}
    if not m.until(lambda: all(n > 100 for n, _ in counts().values()), 15):     # a jog has no link for its first 6 s
        wrong.append(f"the links do not run: {counts()}")
    before = counts()
    m.passes(1)
    for label, (n, bad) in counts().items():
        if n < before[label][0] + 100 or bad != before[label][1]:
            wrong.append(f"{label}'s link in a second: {before[label]} to {(n, bad)}")
    return wrong


@case("kexec.round")
def kexec_round(ctx):
    """The kernels start each other by kexec, and each finds the deck working: utility to recovery
    and back, to recovery again, to release (on the test root) and back to recovery, with no reset
    between. In each: a UBIFS volume that the one before wrote and left mounted reads back whole and
    takes more; the display shows a picture and flips; the touch controller, the power controller's,
    the mixer's and the jogs' links, the sound card (not recovery) and the stick's files are there; the
    console has no WARNING, BUG or Oops."""
    from . import devices

    m = ctx.m
    root = ctx.initrd.read_bytes()
    files = {"root": root}
    for v, path in ctx.variants.items():
        files[f"{v}.k"] = (path / "zImage").read_bytes()
        files[f"{v}.t"] = tree.with_initrd((path / "imx6q-xdj-xz-emu.dtb").read_bytes(), ROOT_AT, ROOT_AT + len(root))
    went, said = ["utility"], ""
    made = m.out(f"xzt ubi mkvol /dev/ubi0 {KEPT} 16777216")
    first = m.sh(f"mkdir -p /run/kept && mount -t ubifs ubi0:{KEPT} /run/kept && cd /run/kept && head -c 300000 /dev/urandom > first && "
                 "sha256sum first > sums && sync")
    if not made.startswith("vol ") or first[0] != 0:
        return False, f"no volume to hand on: {made} {first}"
    with devices.stick_with_a_release(ctx, **files) as (image, _):
        devices.plug(ctx, image)
        seen, resets = len(m.console()), m.resets()
        for n, to in enumerate(("recovery", "utility", "recovery", "release", "recovery")):
            if not m.until(lambda: m.sh("test -b /dev/sda1")[0] == 0, 20, 0.5):
                said = f"{went[-1]} has no stick to read {to} from"
                break
            loaded = m.sh(f"mount -t exfat -o ro /dev/sda1 /mnt && xzt kexec /mnt/{to}.k /mnt/root /mnt/{to}.t; s=$?; umount /mnt; exit $s", 120)
            if loaded[0] != 0:
                said = f"{went[-1]} did not load {to}: {loaded}"
                break
            at = len(m.console())
            start = Background(ctx, "xzt kexec start", 20)
            m.until(lambda at=at, start=start: "Booting Linux" in m.console()[at:] or not start.t.is_alive(), 30)
            # the next kernel's first line comes after the last agent's end, so the agent that answers is its own
            if "Booting Linux" not in m.console()[at:] or not m.wait_agent():
                said = f"{went[-1]} did not start {to}: {start.result if not start.t.is_alive() else m.silence}"
                break
            went.append(variant_running(ctx))
            wrong = system_works(ctx, f"leg{n}") if went[-1] == to else [f"{to} was asked for"]
            if wrong:
                said = f"in {went[-1]}, started by {went[-2]}: " + "; ".join(wrong)
                break
        no_reset = m.resets() == resets
        loud = [x for x in m.console()[seen:].splitlines() if any(w in x for w in ("WARNING", "BUG", "Oops"))]
    back_up = m.reboot()
    if back_up:
        ctx.booted()
        vid = m.out(f"for d in /sys/class/ubi/ubi0_*; do [ \"$(cat $d/name)\" = {KEPT} ] && echo ${{d##*_}}; done")
        m.out(f"xzt ubi rmvol /dev/ubi0 {vid}")
    ok = went == ["utility", "recovery", "utility", "recovery", "release", "recovery"] and not said and no_reset and not loud and back_up
    return ok, (f"ran {' '.join(went)}; no reset {no_reset}; {said or 'everything found working in each'}; warnings {loud}; the utility kernel again {back_up}")


# the audio links' eight pads' mux registers: CSI0_DAT4 to DAT7, KEY_COL0, ROW0, COL1, ROW1
SOUND_PADS = (0x020E0268, 0x020E026C, 0x020E0270, 0x020E0274, 0x020E01F8, 0x020E01FC, 0x020E0200, 0x020E0204)
# those of them that only receive, the clocks and the data in: their pad control registers
SOUND_INPUTS = (0x020E0638, 0x020E0640, 0x020E0644, 0x020E05C8, 0x020E05D0, 0x020E05D4)


def drives(m):
    """The drive strength of each audio pad that only receives: 0 is no output driver."""
    return [m.qmp.word(at) >> 3 & 7 for at in SOUND_INPUTS]


SSI_SCR = (0x02028010, 0x0202C010)      # each SSI's control register: bit 0 the SSI, bit 1 its transmitter


@case("sound.panic-silent")
def sound_panic_silent(ctx):
    """A panic stops the sound: with a stream playing on each link, both SSIs' transmitters, on
    until then, are off once the panic is said, 10 s before the restart. Left on they repeat the
    buffer until then."""
    m = ctx.m
    seen = len(m.console())
    resets = m.resets()
    detached(ctx, "for s in D0p D1p; do xzt pcm /dev/snd/pcmC0$s p 4410000 & done; sleep 2; "
                  "echo streams are open > /dev/kmsg; sleep 1; touch /tmp/panic")
    opened = m.until(lambda: "streams are open" in m.console()[seen:], RESET_S)
    playing = [m.qmp.word(at) & 3 for at in SSI_SCR]
    said = m.until(lambda: "Kernel panic" in m.console()[seen:], RESET_S)
    m.passes(0.5)
    after = [m.qmp.word(at) & 2 for at in SSI_SCR]
    before_reset = m.resets() == resets
    at = m.wait_reset(resets)
    up = back(ctx)
    ok = opened and playing == [3, 3] and said and after == [0, 0] and before_reset and at is not None and up
    return ok, (f"both SSIs and transmitters on while playing {playing}; the panic said {bool(said)}; transmitters 0.5 s after it {after}, "
                f"read before the restart {before_reset}; started again {up}")


@case("sound.pads-off-at-shutdown")
def sound_pads_off_at_shutdown(ctx):
    """The audio links' pads are on the links while the system runs, and are inputs once the kernel
    has shut its devices down, as it does before a restart, and still after the reset, until the
    next kernel gives them back. The SoC keeps the pads' functions through a warm reset (read on
    the unit) and not the audio mux's routes, whose defaults drive deck 1's data and the clocks the
    DSP gives the converters. A panic runs no shutdown and leaves the pads on the links: the six
    that only receive have no output driver then, nor at any other time. That the SoC keeps the
    drive with the function is the emulator's assumption. Read with the machine held between the
    reset and the next kernel's first instruction; the reset is the monitor's, in place of the
    halted kernel's and of the panicked one's, which has said that it will restart. The emulator
    routes nothing by the pads: what the lines carry is not seen here."""
    m = ctx.m

    def pads():
        return [m.qmp.word(at) & 7 for at in SOUND_PADS], drives(m)

    def reset():
        """The pads as a reset leaves them, no kernel having run since; the start; the pads then."""
        resets = m.resets()
        m.qmp.cmd("stop")
        m.qmp.cmd("system_reset")
        for _ in range(1000):       # asked again and again: the machine's clock stands, so no limit by it
            if m.resets() != resets:
                break
            time.sleep(0.01)
        came, left = m.resets() == resets + 1, pads()
        m.qmp.cmd("cont")
        return left, came and back(ctx), pads()

    links, rest = [4] * 4 + [2] * 4, [5] * 8
    running = pads()
    seen = len(m.console())
    detached(ctx, "halt -f")
    halted = m.until(lambda: "System halted" in m.console()[seen:], RESET_S)
    after = pads()
    left, up, again = reset()
    seen = len(m.console())
    m.out("touch /tmp/panic")
    died = m.until(lambda: "Rebooting in " in m.console()[seen:], RESET_S)      # all that a panic runs has run
    panicked, up2, last = reset()
    every = (running, after, left, again, panicked, last)
    ok = halted and up and died and up2 and [f for f, _ in every] == [links, rest, rest, links, links, links] \
        and not any(any(d) for _, d in every)
    return ok, (f"the pads' functions running {running[0]}, after the halt {after[0]}, after the reset {left[0]}, started again {again[0]}; "
                f"after a panic and a reset {panicked[0]}, started again {last[0]}; the drive of those that only receive, at each of the "
                f"six: {[d for _, d in every]}; halted {bool(halted)}, the panic about to restart {bool(died)}; each reset seen and started again {up}, {up2}")


@link_case("power.off-switch-on")
def power_off_switch_on(ctx):
    """A power-off with the switch on is a power-off all the same, and the mute closes first: the
    last frame goes to the power controller, which closes the mute and later removes the supply
    whatever its switch says; then the mixer is asked to stand by on the frame a program last
    wrote it, accepts it and answers prepared by itself, and both jogs are asked the same way and
    stand by (the display dark, the lights, the backlight and the ring off). No restart, no
    panic. The order is the driver's lines on the console, and the far ends', read together until
    the supply goes: never the mixer prepared, which puts the DSP in reset, or a jog standing by
    with the mute open."""
    m = ctx.m
    f = facts(ctx)
    m.send("erp", power_reply(ctx, on=True))
    opened = mute_open(ctx)
    ctx.m.passes(0.2)
    m.drain()
    frames = last_frames(m)
    seen = len(m.console())
    for label in ("mixer",) + JOGS:
        m.out(f"xzt link write {label} {good(ctx, label, 0x40).hex()}")
    m.passes(0.2)
    request = stamp(b"\x80" + good(ctx, "mixer", 0x40)[1:])
    was = m.far("mixer", "prepared", "accepted")
    detached(ctx, "poweroff -f")
    # with its switch on the model takes the supply away and leaves the machine to the test
    early, sent, status, supply, jogs = watch_power_off(m, frames, 30)
    w = f["mixer"]["write"]
    _, heard = m.find_transfer("mixer", w, lambda t: content("mixer", t) == content("mixer", request) and stamp(t) == t, timeout=1)
    asked = heard is not None
    now = m.far("mixer", "prepared", "accepted", "state")
    text = m.console()[seen:]
    in_order = said_in_order(text)
    m.send("erp", power_reply(ctx, on=True))
    up = m.reboot()
    if up:
        at_rest(ctx)
    ok = opened and asked and not was["prepared"] and now["prepared"] and now["accepted"] > was["accepted"] and in_order and early == 0 and sent > 0 \
        and jogs[0] and (status == "shutdown" or supply is False) and "restarting" not in text and "Kernel panic" not in text and up
    return ok, (f"the mixer's far end heard the standby request on the frame last written: {asked}, accepted {now['accepted'] - was['accepted']} "
                f"frames and went from prepared {was['prepared']} to {now['prepared']} (its state: {now['state']}); the jogs standing by {jogs[0]} {jogs[1]}; "
                f"the mute open before {opened}; said in order, the last frame, the mute closed, the mixer and both jogs prepared: {in_order}; "
                f"the mixer prepared or a jog standing by with the mute open, in the readings: {early}; the last frame "
                f"sent {sent} times; the machine {status}, the controller's supply on: {supply}; "
                f"a restart or a panic: {'restarting' in text or 'Kernel panic' in text}; started again: {up}")


@case("nand.fault-busy")
def nand_fault_busy(ctx):
    """A chip that stays busy is a timed-out read; after a reset it answers. (A stuck chip is
    not released under a running kernel: xz-emu's spec, NAND faults.)"""
    m = ctx.m
    number, offset, row = scratch(ctx, 50)
    fired = m.qmp.get("/machine/gpmi", "fault-fired-stuck")
    seen = len(m.console())
    m.qmp.set("/machine/gpmi", "fault", f"stuck read {row}")
    t0 = m.mark()
    rc, out = m.sh(f"timeout 30 nanddump -n -s {offset} -l {image.PAGE} -f /tmp/stuck /dev/mtd{number} 2>&1; echo exit $?", timeout=60)
    took = m.mark() - t0
    now = m.qmp.get("/machine/gpmi", "fault-fired-stuck")
    m.qmp.set("/machine/gpmi", "fault", "clear")
    ctx.m.passes(0.5)
    timed_out = "gpmi-nand 112000.nand-controller: DMA timeout" in m.console()[seen:]
    resets = m.resets()
    up = m.reboot()
    if up:
        ctx.booted()
    again = m.sh(f"nanddump -n -s {offset} -l {image.PAGE} -f /tmp/page /dev/mtd{mtds(ctx)['kernel_b'][0]} 2>&1; echo exit $?")[1] if up else ""
    ok = now == fired + 1 and timed_out and up and m.resets() > resets and "exit 0" in again
    return ok, (f"the fault fired {now - fired}; the driver's 'DMA timeout': {timed_out}, the read returned after {took:.1f} s of the machine's clock; "
                f"after a reset the same page reads: {' '.join(again.split())[-40:]}")


@link_case("power.off")
def power_off(ctx):
    """A power-off with the switch off and no program having written the mixer or a jog, as in
    recovery before its self test: the last frame goes, the driver then says the mute closed (power.off-switch-on reads
    it), those links are asked nothing (a frame made up for them would be one they accept, with
    every setting zero), and the machine shuts down (and is started again from cold for what follows)."""
    m = ctx.m
    if not m.reboot():      # a case before this one may have written them
        return False, f"no start to power off: {m.silence}"
    at_rest(ctx)
    opened = mute_open(ctx)
    m.send("erp", power_reply(ctx, on=False))
    m.passes(0.3)
    frames = last_frames(m)
    seen = len(m.console())
    was = {label: m.far(label, "accepted")["accepted"] for label in ("mixer",) + JOGS}
    detached(ctx, "poweroff -f")
    _, sent, status, _, _ = watch_power_off(m, frames, 20)
    text = m.console()[seen:]
    lines = [text.find(x) for x in LAST_FRAME_LINES]
    closed = -1 < lines[0] < lines[1]
    unasked = {label: m.far(label, "accepted")["accepted"] for label in was} == was and not m.far("mixer", "prepared")["prepared"] \
        and "prepared for standby" not in text and "did not answer" not in text
    stayed = "the supply is still on" in text
    m.send("erp", power_reply(ctx, on=True))
    up = m.reboot()
    if up:
        at_rest(ctx)
    ok = opened and status == "shutdown" and sent > 0 and closed and not stayed and unasked and up
    return ok, (f"the machine {status}; last frames sent {sent}; the mute open before {opened}, said closed after the last frame {closed}; the mixer and the jogs sent no frame they accept: "
                f"{unasked}; 'still on' said: {stayed}; "
                f"switched on and started again: {up}")


@case("ramoops.console", boot="recovery")
def ramoops_console(ctx):
    """The recovery kernel keeps the console of the boot before in the tree's ramoops region
    (the utility kernel's own: panic.restart)."""
    m = ctx.m
    marker = f"xzemu-ramoops-{secrets.token_hex(4)}"
    found = m.out("dmesg | grep -c 'ramoops: using'")
    m.out(f"echo {marker} > /dev/kmsg")
    resets = m.resets()
    detached(ctx, "reboot -f")
    took = m.wait_reset(resets)
    up = back(ctx)
    kept = m.out("cat /sys/fs/pstore/console-ramoops-0 2>/dev/null | grep -c " + marker) if up else ""
    ok = found.strip() not in ("", "0") and took is not None and up and kept.strip() not in ("", "0")
    return ok, f"ramoops found in the tree: {found.strip()} lines; restarted: {took is not None}; the marker in console-ramoops-0 after: {kept.strip() or 'no file'}"
