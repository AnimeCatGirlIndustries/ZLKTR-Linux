# SPDX-License-Identifier: GPL-2.0-only
"""The board's other devices as the kernel's own drivers take them on the machine: the display
path, the touch controller, the panel's LEDs, the sound card, the USB-A hub and what is plugged
behind it, the Ethernet controller."""
import contextlib
import hashlib
import itertools
import re
import secrets
import socket
import struct
import threading

from .. import stick, tree
from . import case
from .links import Asking, Background
from .soc import cpu_list, irqs_sent_to

EV_KEY, EV_REL, EV_ABS = 1, 2, 3
BTN_TOUCH, ABS_X, ABS_Y, ABS_PRESSURE = 330, 0, 1, 24
KEY_A, KEY_B, BTN_LEFT, REL_X, REL_Y, REL_WHEEL, REL_WHEEL_HI_RES = 30, 48, 272, 0, 1, 8, 11


def bound(ctx, compatible):
    """Each enabled node of this compatible: (its device, the driver bound to it or None)."""
    out = ctx.m.out("for d in /sys/bus/platform/devices/* /sys/bus/i2c/devices/*; do [ -e $d/of_node/compatible ] || continue; "
                    f"grep -qx '{compatible}' $d/of_node/compatible 2>/dev/null || tr '\\0' '\\n' < $d/of_node/compatible | grep -qx '{compatible}' || continue; "
                    "echo ${d##*/} $(basename $(readlink $d/driver) 2>/dev/null); done")
    return [tuple(line.split()) + ((None,) if len(line.split()) == 1 else ()) for line in out.splitlines() if line.split()]


@case("display.bound")
def display_bound(ctx):
    """The IPU, the LDB and the panel's backlight bind, and the display card is there."""
    seen = {c: bound(ctx, c) for c in ("fsl,imx6q-ipu", "fsl,imx6q-ldb", "pwm-backlight")}
    card = ctx.m.out("ls /dev/dri/ 2>/dev/null; cat /sys/class/drm/card*/device/uevent 2>/dev/null | grep -c imx-drm").split()
    ok = all(v and all(d[1] for d in v) for v in seen.values()) and "card0" in " ".join(card)
    return ok, "; ".join(f"{c}: " + ", ".join(f"{d[0]} by {d[1]}" for d in v) for c, v in seen.items()) + f"; /dev/dri: {' '.join(card[:-1])}"


def touch_props(ctx):
    for _, props in ctx.tree(ctx.boot):
        if "ti,tsc2007" in tree.strings(props, "compatible"):
            return tree.cells(props, "ti,max-rt")[0]
    return None


def touch_node(ctx):
    return ctx.m.out("for d in /sys/class/input/event*; do grep -q TSC2007 $d/device/name && echo /dev/input/${d##*/}; done")


def events(out):
    return [tuple(map(int, line.split())) for line in out.splitlines() if re.fullmatch(r"\d+ \d+ -?\d+", line)]


def touch(ctx, *steps):
    """Set the model's touch to each value in turn, each when the reader asks for it: one reader
    of the driver's input device, open from before the first to after the last (the driver
    starts reading at an open and reports the touch standing then), which asks for the next
    once a key has come and a second was quiet."""
    node = touch_node(ctx)
    bg = Asking(ctx, f"xzt input {node} asked {len(steps)} 1000", timeout=200)
    for value in steps:
        bg.asked()
        ctx.m.qmp.set("/machine/tsc2007", "touch", value)
        bg.done()
    _, out = bg.join()
    return node, events(out)


@case("touch.reports")
def touch_reports(ctx):
    """A touch set on the model reports X, Y and pressure as set: the raw X and Y, and the
    tree's largest resistance less the touch's."""
    max_rt = touch_props(ctx)
    x, y, ohms = 1234, 2345, 600
    node, ev = touch(ctx, f"{x} {y} {ohms}", "up")
    pressed = ev[:next((i for i, e in enumerate(ev) if e == (EV_KEY, BTN_TOUCH, 0)), len(ev))]
    got = {}
    for t, code, v in pressed:  # the first report of each: the press as set
        if t == EV_ABS:
            got.setdefault(code, v)
    key = [v for t, code, v in pressed if t == EV_KEY and code == BTN_TOUCH]
    pressure = got.get(ABS_PRESSURE)
    ok = key == [1] and got.get(ABS_X) == x and got.get(ABS_Y) == y and pressure is not None and abs(pressure - (max_rt - ohms)) <= 3
    return ok, f"{node}: BTN_TOUCH {key}, X {got.get(ABS_X)}, Y {got.get(ABS_Y)}, pressure {pressure} (set {x} {y}, {ohms} ohms; the tree's max-rt {max_rt})"


@case("touch.release")
def touch_release(ctx):
    """A release reports BTN_TOUCH 0 with pressure 0, after at most one report from the
    driver's reading the release fell inside (its four conversions straddle it, so that one
    report's pressure is anything up to the full; xz-emu's touch model changes at once)."""
    max_rt = touch_props(ctx)
    node, ev = touch(ctx, "1000 1000 600", "up")
    keys = [v for t, code, v in ev if t == EV_KEY and code == BTN_TOUCH]
    pressures = [v for t, code, v in ev if t == EV_ABS and code == ABS_PRESSURE]
    held = max_rt - 600
    after = pressures[len(pressures) - pressures[::-1].index(held):] if held in pressures else pressures
    ok = keys == [1, 0] and held in pressures and after[-1:] == [0] and len(after) <= 2 and all(0 <= p <= max_rt for p in after)
    return ok, f"{node}: BTN_TOUCH {keys}; pressures {pressures} (held at {held}; after it, before the key's release, at most one up to {max_rt}, then 0)"


@case("leds.recovery", boot="recovery")
def leds_recovery(ctx):
    """The same in recovery, for the maintenance program's self test."""
    return leds_panel(ctx)


@case("leds.panel")
def leds_panel(ctx):
    """Every LED the tree names exists, starts off, and drives its line high when lit."""
    found = ctx.tree(ctx.boot)
    parents = [path for path, props in found if "gpio-leds" in tree.strings(props, "compatible") and tree.enabled(props)]
    labels = [tree.text(props, "label") for path, props in found if "label" in props and any(path.startswith(p + "/") for p in parents)]
    out = ctx.m.out("for l in /sys/class/leds/*; do echo ${l##*/} $(cat $l/brightness); done")
    have = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
    names = " ".join(labels)
    lit = ctx.m.out(f"for l in {names}; do echo 1 > /sys/class/leds/$l/brightness; done; cat /sys/kernel/debug/gpio; "
                    f"for l in {names}; do echo 0 > /sys/class/leds/$l/brightness; done")
    high = [x for x in labels if re.search(rf"\|{re.escape(x)}\s*\)\s+out\s+hi", lit)]
    ok = labels and all(have.get(x) == "0" for x in labels) and len(high) == len(labels)
    return ok, f"{len(labels)} LEDs in the tree, {sum(1 for x in labels if x in have)} exist, {sum(1 for x in labels if have.get(x) == '0')} off at the start, {len(high)} drive their line high lit"


@case("sound.card")
def sound_card(ctx):
    """The deck's card binds with its two links, a playback stream each and the record input."""
    name = next(tree.text(p, "simple-audio-card,name") for _, p in ctx.tree(ctx.boot) if "simple-audio-card,name" in p)
    out = ctx.m.out("cat /proc/asound/cards; ls /dev/snd/")
    nodes = re.findall(r"pcmC0D\d+[pc]", out)
    ok = name.replace(",", "") in out.replace(",", "") and len([n for n in nodes if n.endswith("p")]) == 2 and any(n.endswith("c") for n in nodes)
    return ok, f"the tree's card {name!r} in /proc/asound/cards: {name.replace(',', '') in out.replace(',', '')}; nodes {' '.join(sorted(nodes))}"


def usb_devices(ctx):
    out = ctx.m.out("for d in /sys/bus/usb/devices/*; do [ -e $d/idVendor ] && echo ${d##*/} $(cat $d/idVendor $d/idProduct $d/speed); done")
    return {w[0]: w[1:] for w in (line.split() for line in out.splitlines()) if len(w) == 4}


@case("usb.hub")
def usb_hub(ctx):
    """The hub driver releases the hub; 0451:8027 at high speed behind the host port."""
    released = ctx.m.qmp.get("/machine/tusb4020", "released")
    devs = usb_devices(ctx)
    ok = released and devs.get("1-1", [])[:3] == ["0451", "8027", "480"]
    return ok, f"released: {released}; 1-1 is {' '.join(devs.get('1-1', ['nothing']))}"


def plug(ctx, image):
    """The stick in the hub's port 1: a port not named is the one freed longest ago, so another each time."""
    m = ctx.m
    m.qmp.cmd("blockdev-add", driver="raw", **{"node-name": "xzstick"}, file={"driver": "file", "filename": str(image)})
    try:
        m.qmp.cmd("device_add", driver="usb-storage", drive="xzstick", id="xzstick", bus="usb-bus.1", port="1.1", removable=True)
    except RuntimeError:        # refused, the port taken: its image is not left to refuse the next one
        m.qmp.cmd("blockdev-del", **{"node-name": "xzstick"})
        raise


def pull(ctx):
    m = ctx.m
    m.qmp.cmd("device_del", id="xzstick")

    def freed():
        try:
            m.qmp.cmd("blockdev-del", **{"node-name": "xzstick"})
            return True
        except RuntimeError:
            return False
    m.until(freed, 10, 0.2)


def wait_disk(ctx, present, seconds=20):
    return ctx.m.until(lambda: (ctx.m.sh("test -b /dev/sda")[0] == 0) == present, seconds, 0.5)


@case("usb.stick")
def usb_stick(ctx):
    """A stick behind the hub is a disk at high speed; pulled, it goes, and plugged again it
    comes back."""
    image = ctx.m.run / "stick.img"
    with open(image, "wb") as f:
        f.truncate(16 << 20)
    plug(ctx, image)
    first = wait_disk(ctx, True)
    devs = usb_devices(ctx)
    port = next((k for k in devs if k.startswith("1-1.")), None)
    size = ctx.m.out("cat /sys/block/sda/size 2>/dev/null")
    pull(ctx)
    gone = wait_disk(ctx, False)
    plug(ctx, image)
    again = wait_disk(ctx, True)
    pull(ctx)
    wait_disk(ctx, False)
    image.unlink(missing_ok=True)
    ok = first and port is not None and devs[port][2] == "480" and size == str((16 << 20) // 512) and gone and again
    return ok, (f"a disk: {first}, at {port} {' '.join(devs.get(port, []))}, {size} sectors; pulled, gone: {gone}; "
                f"plugged again, back: {again}")


RELEASE = "release.tar"


@contextlib.contextmanager
def stick_with_a_release(ctx, gpt=False, **more):
    """A stick's image in the machine's run directory with a file of a release package's size
    on it, beside `more`'s: the image's path and the file's hash. Out of the socket and deleted at
    the end, however the case ends."""
    content = secrets.token_bytes((11 << 20) + 123)
    image = ctx.m.run / "stick.img"
    image.write_bytes(stick.image({RELEASE: content, **more}, gpt=gpt))
    try:
        yield image, hashlib.sha256(content).hexdigest()
    finally:
        ctx.m.sh("umount /mnt 2>/dev/null", 10)
        with contextlib.suppress(RuntimeError):     # already out
            pull(ctx)
        image.unlink(missing_ok=True)


def stick_reads(ctx, digest):
    """What the guest has of the stick in the hub's port 1: whether it is a disk by the socket's
    path, as zlktr-xz's src/board/usb.zig names it, whether the release on it reads back whole
    from a read-only mount, and the path from the bus on (the controller's number before it is
    another where the USB-B port is off)."""
    m = ctx.m
    path = m.until(lambda: m.out("readlink -f /sys/class/block/sda1 | grep '/1-1/1-1.1/'"), 30, 0.5) or ""
    read = m.out(f"mount -t exfat -o ro /dev/sda1 /mnt && sha256sum /mnt/{RELEASE}; umount /mnt", 120).split()
    return bool(path), bool(read) and read[0] == digest, path.partition("/ci_hdrc.")[2].partition("/")[2]


@case("usb.stick-recovery", boot="recovery")
def usb_stick_recovery(ctx):
    """Recovery reads a release from a stick and writes a backup to it: in the hub's port 1, by the
    deck's path for it; an exFAT partition mounted, 11 MB read with their hash; 24 MB written, and
    there after the stick was let go and mounted again. Pulled during a write, the write ends with an
    error, the mount is let go, the kernel says no WARNING, BUG or Oops, and the stick is found again."""
    m = ctx.m
    seen = len(m.console())

    def taken():
        """The sectors the stick has taken since it was plugged in; None with no stick."""
        said = m.out("awk '{print $7}' /sys/class/block/sda/stat 2>/dev/null")
        return int(said) if said.isdecimal() else None

    with stick_with_a_release(ctx) as (image, digest):
        plug(ctx, image)
        there, whole, path = stick_reads(ctx, digest)
        wrote = m.out("mount -t exfat /dev/sda1 /mnt && head -c 25165824 /dev/urandom > /tmp/backup && cp /tmp/backup /mnt/backup && "
                      "sync && umount /mnt && mount -t exfat -o ro /dev/sda1 /mnt && cmp /tmp/backup /mnt/backup && echo same; "
                      "umount /mnt; rm -f /tmp/backup", 300) if whole else ""
        before = taken()
        if wrote != "same" or before is None or m.sh("mount -t exfat /dev/sda1 /mnt")[0] != 0:
            return False, (f"the partition at {path or 'no path of port 1'}; the release read whole: {whole}; "
                           f"24 MB written and read back: {wrote or 'no'}; no stick to write to")
        # (`xzt ask` needs /dev/mem, which recovery has not: the stick is pulled once it has taken a MB, the writer still at it)
        bg = Background(ctx, "while dd if=/dev/zero of=/mnt/cut bs=1M count=8 conv=fsync 2>&1; do :; done; echo ended", timeout=120)
        writing = m.until(lambda: (taken() or 0) > before + 2048, 60) and bg.t.is_alive()
        pull(ctx)
        _, cut = bg.join()
        let_go = m.out("umount /mnt && echo yes")
        gone = wait_disk(ctx, False)
        plug(ctx, image)
        again = wait_disk(ctx, True)
        pull(ctx)
        gone = wait_disk(ctx, False) and gone
    said = [x for x in m.console()[seen:].splitlines() if any(w in x for w in ("WARNING", "BUG", "Oops"))]
    ok = there and writing and cut.endswith("ended") and let_go == "yes" and gone and not said and again
    return ok, (f"the partition at {path or 'no path of port 1'}; the release read whole and 24 MB written and read back; "
                f"pulled during a write ({'under way' if writing else 'none under way'}): {' '.join(cut.split()[-12:])}; let go: {let_go or 'no'}; "
                f"gone each time: {gone}; plugged again, back: {again}; warnings {said}")


@case("touch.recovery", boot="recovery")
def touch_recovery(ctx):
    """Recovery has what the maintenance program is used by: a touch reports its place, and the
    mixer's node delivers its replies (the encoder, its push, MENU and BACK are in them). The
    audio links' pads, which no driver has there, are inputs, and as the tree puts them: a reset
    leaves them inputs too, but with the drive that the tree takes off the six that only receive."""
    from .links import read
    from .resets import SOUND_PADS, drives
    m = ctx.m
    node = touch_node(ctx)
    x, y = 1234, 2345
    m.qmp.set("/machine/tsc2007", "touch", f"{x} {y} 600")      # the driver reports the touch standing at an open
    try:
        got = events(m.out(f"xzt input {node} 5000 1")) if node else []
    finally:
        m.qmp.set("/machine/tsc2007", "touch", "up")
    place = {code: v for t, code, v in reversed(got) if t == EV_ABS}
    frames = [r for r in read(ctx, "mixer", 1, 3000, frames=True) if r[0] == "frame"]
    pads, driven = [m.qmp.word(at) & 7 for at in SOUND_PADS], drives(m)
    ok = ((EV_KEY, BTN_TOUCH, 1) in got and place.get(ABS_X) == x and place.get(ABS_Y) == y and len(frames) == 1
          and pads == [5] * 8 and not any(driven))
    return ok, (f"the touch at {node or 'no node'}: X {place.get(ABS_X)}, Y {place.get(ABS_Y)} (set {x} {y}); the mixer's replies read {len(frames)}, "
                f"{frames[0][2] if frames else 0} bytes; the audio pads' functions {pads}, the drive of those that only receive {driven}")


@case("usb.midi-host")
def usb_midi_host(ctx):
    """A MIDI device behind the hub is a raw MIDI node, bytes both ways (kernel.usb-midi)."""
    m = ctx.m
    path = m.run / "midi"
    m.qmp.cmd("chardev-add", id="xzmidi", backend={"type": "socket", "data": {
        "addr": {"type": "unix", "data": {"path": str(path)}}, "server": True, "wait": False}})
    m.qmp.cmd("device_add", driver="xdj-xz-usb-midi", bus="usb-bus.1", chardev="xzmidi", id="xzmidi")
    peer = socket.socket(socket.AF_UNIX)
    peer.connect(str(path))
    peer.settimeout(0.5)
    node = m.until(lambda: m.out("ls /dev/snd/ | grep -m1 '^midiC'"), 20, 0.5)
    out_bytes = bytes([0x90, 0x3C, 0x40])
    m.out(f"printf '\\220\\074\\100' > /dev/snd/{node}") if node else None
    heard = b""

    def three():
        nonlocal heard
        with contextlib.suppress(OSError):
            heard += peer.recv(16)
        return len(heard) >= 3
    m.until(three, 5)
    got = ""
    try:
        if node:
            bg = Asking(ctx, f"xzt midi /dev/snd/{node} 3")
            bg.asked()
            threading.Thread(target=lambda: peer.sendall(bytes([0x80, 0x3C, 0x00])), daemon=True).start()
            bg.done()
            _, got = bg.join()
    except RuntimeError as e:
        got = str(e)
    finally:  # the hub's port is the next case's
        peer.close()
        m.qmp.cmd("device_del", id="xzmidi")
        ctx.m.passes(1)
        with contextlib.suppress(RuntimeError):
            m.qmp.cmd("chardev-remove", id="xzmidi")
    ok = bool(node) and heard[:3] == out_bytes and got.strip() == "803c00"
    return ok, f"node {node or 'none'}; written on the guest, at the device: {heard.hex() or 'nothing'}; sent by the device, read on the guest: {got.strip() or 'nothing'}"


def bits(words):
    """A sysfs capability line (hex words, the highest first, a long each) as one number."""
    n = 0
    for w in words.split():
        n = (n << 32) | int(w, 16)
    return n


def input_nodes(ctx):
    """Each input event node by what it can report: name -> (its key bits, its relative bits,
    the USB device it is of, or ""). None if the guest did not answer."""
    status, out = ctx.m.sh("for d in /sys/class/input/event*; do echo \"${d##*/}|$(cat $d/device/capabilities/key)|$(cat $d/device/capabilities/rel)|"
                           "$(readlink -f $d/device/device 2>/dev/null | grep -o '1-1\\.[0-9]*' | head -1)\"; done")
    if status != 0:
        return None
    nodes = {}
    for line in out.splitlines():
        f = line.split("|")
        if len(f) == 4 and f[0].startswith("event"):
            nodes[f[0]] = (bits(f[1]), bits(f[2]), f[3])
    return nodes


def is_keyboard(caps):
    return bool(caps[0] >> KEY_A & 1)


def is_pointer(caps):
    return bool(caps[1] >> REL_X & 1 and caps[1] >> REL_Y & 1)


def wait_node(ctx, what, present=True, seconds=20):
    """The event node that `what` says yes to (a node found by what it can do, as a program
    with no udev finds it), once there; with `present` false, None once the guest says there is
    none, and "?" if it never said."""
    found = "?"

    def settled():
        nonlocal found
        nodes = input_nodes(ctx)
        found = "?" if nodes is None else next((n for n, caps in nodes.items() if what(caps)), None)
        return nodes is not None and (found is not None) == present
    ctx.m.until(settled, seconds, 0.5)
    return found


def port_of(ctx, node):
    return ((input_nodes(ctx) or {}).get(node) or (0, 0, ""))[2]


def send(ctx, *sent):
    ctx.m.qmp.cmd("input-send-event", events=list(sent))


def key(code, down):
    return {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": code}}}


def button(name, down):
    return {"type": "btn", "data": {"down": down, "button": name}}


def rel(axis, value):
    return {"type": "rel", "data": {"axis": axis, "value": value}}


class Reader:
    """`xzt input` on a node, beside the case, until `count` keys and relative moves have come
    (`xzt` says what counts) and a second more was quiet; `ms` ends one whose events never
    come. What the case does next is ordered by `has`: what the reader has written so far."""

    made = itertools.count()

    def __init__(self, ctx, node, count, ms=30000):
        self.ctx, self.said = ctx, f"/tmp/input-{next(self.made)}"
        self.bg = Background(ctx, f"xzt input /dev/input/{node} {ms} {count} > {self.said}; s=$?; cat {self.said}; rm {self.said}; exit $s")

    def has(self, line, seconds=20):
        """Whether the reader has written this line; no once it has ended without it."""
        for _ in range(int(seconds / 0.2)):
            if self.ctx.m.sh(f"grep -qx '{line}' {self.said}")[0] == 0:
                return True
            if not self.bg.t.is_alive():
                return line in self.bg.result[1].splitlines()
            self.ctx.m.passes(0.2)
        return False

    def open(self):
        return self.has("listening")

    def why(self):
        """What a reader that did not open its node said."""
        if self.bg.t.is_alive():
            return "still running, nothing written"
        return f"ended {self.bg.result[0]}: {self.bg.result[1].strip() or 'nothing'}"

    def read(self):
        """(whether the reader ended well, its events)."""
        status, out = self.bg.join()
        return status == 0, events(out)


def presses(read):
    """Key events without the kernel's repeats (value 2), which come for as long as a key is
    held."""
    return [e for e in read if e[0] == EV_KEY and e[2] != 2]


def heard(read):
    """Key and relative events, the kernel's key repeats aside."""
    return [e for e in read if e[0] == EV_REL or (e[0] == EV_KEY and e[2] != 2)]


def unplug(ctx, *ids):
    """Pull each device that is in; one that is not is passed over."""
    for i in ids:
        try:
            ctx.m.qmp.cmd("device_del", id=i)
        except (RuntimeError, OSError, EOFError):
            pass


@case("usb.keyboard")
def usb_keyboard(ctx):
    """A keyboard plugged behind the hub is an event node with letter keys; a key pressed and
    released on it is read there, the kernel's repeats aside; pulled with a key held, the key
    is released to the reader and the node goes."""
    m = ctx.m
    before = wait_node(ctx, is_keyboard, seconds=0)
    node, at, typed, held, open1, open2, gone = None, "", [], [], False, False, None
    try:
        m.qmp.cmd("device_add", driver="usb-kbd", bus="usb-bus.1", id="xzkbd")
        node = wait_node(ctx, is_keyboard)
        if node and node != "?":
            at = port_of(ctx, node)
            r = Reader(ctx, node, 2)
            if not r.open():
                return False, f"the reader never had the keyboard's node {node} open ({r.why()})"
            send(ctx, key("a", True))
            # longer than the reader's quiet second: the release is waited for, not timed
            ctx.m.passes(1.5)
            send(ctx, key("a", False))
            open1, read = r.read()
            typed = presses(read)
            r = Reader(ctx, node, 2)
            if not r.open():
                return False, f"the second reader never had the keyboard's node {node} open ({r.why()})"
            send(ctx, key("b", True))
            r.has(f"{EV_KEY} {KEY_B} 1")
            m.qmp.cmd("device_del", id="xzkbd")
            open2, read = r.read()
            held = presses(read)
            gone = wait_node(ctx, is_keyboard, present=False) is None
    finally:
        unplug(ctx, "xzkbd")
        wait_node(ctx, is_keyboard, present=False)
    ok = (before is None and bool(node) and at.startswith("1-1.") and open1 and open2
          and typed == [(EV_KEY, KEY_A, 1), (EV_KEY, KEY_A, 0)] and held == [(EV_KEY, KEY_B, 1), (EV_KEY, KEY_B, 0)] and gone is True)
    return ok, (f"a keyboard's node before the plug: {before or 'none'}; after: {node or 'none'} at {at or 'no USB port'}; A pressed and released, "
                f"read: {typed if open1 else 'the reader failed'}; B held at the pull, read: "
                f"{held if open2 else 'the reader failed'}; the node gone after: {gone}")


@case("usb.pointer")
def usb_pointer(ctx):
    """A relative pointer plugged behind the hub beside a keyboard is an event node of its own
    with X and Y; motion, a button and a wheel step (with the kernel's own 120 of the finer
    wheel count) are read on it and a key on the keyboard's,
    neither on the other's; pulled, its node goes and the keyboard's stays."""
    m = ctx.m
    before = wait_node(ctx, is_pointer, seconds=0)
    node = keys = None
    at = at_keys = ""
    read, other, opened, gone, stays = [], [], False, None, None
    try:
        m.qmp.cmd("device_add", driver="usb-kbd", bus="usb-bus.1", id="xzkbd")
        m.qmp.cmd("device_add", driver="usb-mouse", bus="usb-bus.1", id="xzptr")
        node = wait_node(ctx, is_pointer)
        keys = wait_node(ctx, is_keyboard)
        if node and keys and "?" not in (node, keys):
            at, at_keys = port_of(ctx, node), port_of(ctx, keys)
            # each device's last event is sent after all but the last of the other's, so each
            # reader is open for what is the other's. Six on the pointer: X, Y, the button
            # twice, the wheel's step and its finer count
            rp, rk = Reader(ctx, node, 6), Reader(ctx, keys, 2)
            for r, what in ((rp, f"pointer's node {node}"), (rk, f"keyboard's node {keys}")):
                if not r.open():
                    return False, f"the reader never had the {what} open ({r.why()})"
            send(ctx, rel("x", 7), rel("y", -3))
            ctx.m.passes(0.3)
            send(ctx, button("left", True))
            ctx.m.passes(0.3)
            send(ctx, button("left", False))
            ctx.m.passes(0.3)
            send(ctx, key("a", True))
            ctx.m.passes(0.3)
            send(ctx, button("wheel-up", True))
            send(ctx, button("wheel-up", False))
            ctx.m.passes(0.3)
            send(ctx, key("a", False))
            open_p, got_p = rp.read()
            open_k, got_k = rk.read()
            opened = open_p and open_k
            read, other = heard(got_p), heard(got_k)
            m.qmp.cmd("device_del", id="xzptr")
            gone = wait_node(ctx, is_pointer, present=False) is None
            stays = wait_node(ctx, is_keyboard, seconds=0) == keys
    finally:
        unplug(ctx, "xzptr", "xzkbd")
        wait_node(ctx, is_pointer, present=False)
        wait_node(ctx, is_keyboard, present=False)
    want = [(EV_REL, REL_X, 7), (EV_REL, REL_Y, -3), (EV_KEY, BTN_LEFT, 1), (EV_KEY, BTN_LEFT, 0), (EV_REL, REL_WHEEL, 1),
            (EV_REL, REL_WHEEL_HI_RES, 120)]
    two = at.startswith("1-1.") and at_keys.startswith("1-1.") and at != at_keys
    ok = (before is None and two and opened and read == want and other == [(EV_KEY, KEY_A, 1), (EV_KEY, KEY_A, 0)]
          and gone is True and stays is True)
    return ok, (f"a pointer's node before the plug: {before or 'none'}; after: {node or 'none'} at {at or 'no USB port'}, the keyboard's "
                f"{keys or 'none'} at {at_keys or 'no USB port'}; both readers ended well: {opened}; motion 7 and -3, the left button, "
                f"A pressed, one wheel step up, A released: read on the pointer: {read}; on the keyboard: {other}; the pointer pulled, its node gone: {gone}, "
                f"the keyboard's still there: {stays}")


@case("net.fec")
def net_fec(ctx):
    """The FEC comes up on its fixed link and passes packets: up at 100 Mb/s full duplex, and a
    connection from the guest reaches the host."""
    m = ctx.m
    info = m.out("cd /sys/class/net/eth0 && echo $(basename $(readlink device/driver)) $(cat carrier speed duplex operstate)").split()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(0.5)
    port = srv.getsockname()[1]
    bg = Background(ctx, f"echo xzemu-net | nc -w 3 10.0.2.2 {port}")
    conn, heard = None, b""

    def carried():
        nonlocal conn, heard
        with contextlib.suppress(OSError):
            if conn is None:
                conn, _ = srv.accept()
                conn.settimeout(0.5)
            heard = conn.recv(64)
        return heard
    m.until(carried, 10)
    if conn:
        conn.close()
    srv.close()
    bg.join()
    ok = info == ["fec", "1", "100", "full", "up"] and heard.strip() == b"xzemu-net"
    return ok, f"eth0: driver, carrier, speed, duplex, state {' '.join(info)}; a connection to the host carried {heard.strip().decode(errors='replace') or 'nothing'}"


def drm_card(ctx):
    return ctx.m.out("for c in /sys/class/drm/card[0-9]; do [ \"$(basename $(readlink $c/device/driver))\" = imx-drm ] && echo /dev/dri/${c##*/}; done")


def read_ppm(path):
    data = path.read_bytes()
    fields, pos = [], 0
    while len(fields) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[pos:end])
        pos = end
    w, h = int(fields[1]), int(fields[2])
    return w, h, data[pos + 1:pos + 1 + w * h * 3]


@case("display.scanout")
def display_scanout(ctx):
    """A mode set and a frame reach the IPU's scan-out: the picture the IPU scans out is the
    frame's, pixel for pixel where looked at. From a display that is off."""
    m = ctx.m
    card = drm_card(ctx)
    m.out(f"xzt drm {card} off")
    bg = Asking(ctx, f"xzt drm {card} asked 0")
    bg.asked()
    m.until(lambda: m.qmp.get("/machine/ipu1", "scanning"), 10, 0.2)
    scanning = m.qmp.get("/machine/ipu1", "scanning")
    dump = m.run / "scanout.ppm"
    m.qmp.cmd("screendump", filename=str(dump), device="ipu1")
    bg.done()
    _, out = bg.join()
    w, h, img = read_ppm(dump)
    points = [(0, 0), (17, 3), (200, 100), (w - 1, h - 1), (w // 2, h // 3)]
    wrong = []
    for x, y in points:
        i = (y * w + x) * 3
        got = (img[i], img[i + 1], img[i + 2])
        if got != (x & 255, y & 255, 0x40):
            wrong.append(f"({x},{y}) {got}")
    dump.unlink(missing_ok=True)
    ok = out.startswith("mode ") and scanning and not wrong
    return ok, f"{card}: {out.splitlines()[0] if out else 'nothing'}; scanning {scanning}; the scan-out {w}x{h}, " + \
        (f"the frame's pixels at {len(points)} points" if not wrong else "differing at " + ", ".join(wrong))


def backlight(m):
    """The backlight at the machine: its PWM and its enable line (GPIO5_IO19)."""
    return tuple(m.qmp.get("/machine/pwm1", p) for p in ("enabled", "sample", "period")) + (m.qmp.word(0x020AC000) >> 19 & 1,)


@case("display.kept")
def display_kept(ctx):
    """What a program showed stays when the program ends, by a kill and by its own exit, until
    the next one's first frame: the display controller is not switched off, reset or given a mode
    again, its frames go on, the picture is the one left, and the backlight's PWM and enable line
    do not move, nor while the next program starts and takes the display with the same mode (read
    ten times or more, or the case has not looked). Three programs,
    each on the screen the one before left; the memory of a picture that left the screen is free
    again."""
    m = ctx.m
    card = drm_card(ctx)
    bl = "/sys/class/backlight/backlight/brightness"
    default = int(m.out(f"cat {bl}"))
    level = default // 2        # not the default, which a light switched on again would have
    ipu = ("scanning", "conf", "cha-en", "count-resets", "count-mem-resets")
    dump = m.run / "kept.ppm"

    def seen():
        return tuple(m.qmp.get("/machine/ipu1", p) for p in ipu) + backlight(m)

    def shown():
        m.qmp.cmd("screendump", filename=str(dump), device="ipu1")
        w, h, img = read_ppm(dump)
        dump.unlink(missing_ok=True)
        return [tuple(img[(y * w + x) * 3:(y * w + x) * 3 + 3]) for x, y in ((0, 0), (200, 100), (w - 1, h - 1))]

    def free():
        return int(m.out("sed -n 's/^CmaFree: *\\([0-9]*\\) kB/\\1/p' /proc/meminfo"))

    def start():
        """The next program, until it has the display; the display and the light read all the way."""
        before = m.qmp.get("/machine", "asked")
        program, reads = Asking(ctx, f"xzt drm {card} asked 0"), 0
        while program.t.is_alive() and m.qmp.get("/machine", "asked") == before:
            if gone is not None and (now := seen()) != stood:
                gone.append(("as the next program took the display", now))
                break
            reads += 1
        program.asked()
        return program, reads

    gone, stood, held, left, taken = None, None, [], [], []
    bg, _ = start()
    m.out(f"echo {level} > {bl}")
    m.passes(0.2)
    stood, picture, gone = seen(), shown(), []
    try:
        for how in ("killed", "ended by itself", "killed"):
            if how == "killed":
                m.out("pkill -9 -f '^xzt drm'")
            else:
                bg.done()
            bg.join()
            frames, over = m.qmp.get("/machine/ipu1", "count-frames"), m.limit(1)
            while not over():           # what a switched-off display or light would show at any time
                if (now := seen()) != stood:
                    gone.append((how, now))
                    break
            held.append(m.qmp.get("/machine/ipu1", "count-frames") - frames)
            left.append(shown() == picture)
            bg, reads = start()
            taken.append(reads)
            if (now := seen()) != stood:
                gone.append((f"the next program after one {how}", now))
            held.append(free())
    finally:
        m.out(f"echo {default} > {bl}; pkill -9 -f '^xzt drm'; true")
        bg.join()
    frames, memory = held[::2], held[1::2]
    ok = stood[0] and stood[5] and not gone and all(left) and min(frames) > 30 and min(taken) >= 10 and len(set(memory)) == 1
    return ok, (f"the display and the backlight before, {', '.join(ipu)}, PWM on, sample, period, enable: {stood}; "
                + (f"CHANGED: {gone}; " if gone else "the same after each end and each next program; ")
                + f"read {taken} times while the next started and took it (ten wanted); the picture left the same {left}; frames in the second after each end {frames}; display memory free with each next program {memory} kB")


@case("display.vblank")
def display_vblank(ctx):
    """A client that flips at every event is shown a frame a refresh: 60 flips, each waited
    for, the event's sequence rising by one a flip, the events a frame apart and as far
    apart in time as their sequence says: the panel's rate, not half of it. A flip the
    client itself asked for more than half a frame after the event before it is not held
    against the kernel (a loaded host keeps the guest from running); more than six of those
    and the run says nothing."""
    m = ctx.m
    out = m.out(f"xzt drm {drm_card(ctx)} 200 60", timeout=60)
    flips = [tuple(map(int, line.split()[1:])) for line in out.splitlines() if line.startswith("flip ")]
    frame_ns = m.qmp.get("/machine/ipu1", "frame-ns")
    steps = [(b[0] - a[0], b[3]) for a, b in zip(flips, flips[1:], strict=False)]
    late = [step for step, asked in steps if asked * 1000 > frame_ns // 2]
    missed = [step for step, asked in steps if step != 1 and asked * 1000 <= frame_ns // 2]
    times = [s * 1_000_000 + us for _, s, us, _ in flips]
    gaps = sorted(b - a for a, b in zip(times, times[1:], strict=False))
    median = gaps[len(gaps) // 2] if gaps else 0
    whole = times[-1] - times[0] if times else 0
    frames = flips[-1][0] - flips[0][0] if flips else 0
    rate = (len(times) - 1) * 1_000_000 / whole if whole else 0
    ok = (len(flips) == 60 and not missed and len(late) <= 6 and abs(median * 1000 - frame_ns) <= frame_ns * 0.05
          and abs(whole * 1000 - frames * frame_ns) <= frames * frame_ns * 0.05)
    return ok, (f"{len(flips)} flip events; {len(missed)} asked in time and not shown at the next refresh"
                + (f" (steps {sorted(set(missed))})" if missed else "")
                + f", {len(late)} asked late by the client; median time between events {median} us against the machine's "
                f"frame {frame_ns / 1000:.0f} us; {frames} refreshes in {whole} us; {rate:.1f} frames a second against the panel's {1e9 / frame_ns:.1f}")


# the i.MX6Q's IPU: its control registers' offset in the unit, and the channel of a display's
# full plane (the driver's cm_ofs and IPUV3_CHANNEL_MEM_BG_SYNC)
IPU_CM = 0x200000
IPU_FULL_PLANE = 23
FLIP_ROUNDS = 20


def flips(ctx, rounds, held, more, idle_ms=0):
    """`xzt flips`: `rounds` flips at rest, each after `idle_ms` of nothing, and after each of
    the first `held` a flip asked just after a frame's end while the display's interrupt thread
    has been kept from running since before the frame's end `more` frames earlier. (passed,
    what was read)."""
    m = ctx.m
    ipu = next((tree.cells(p, "reg")[0] for _, p in ctx.tree(ctx.boot)
                if "fsl,imx6q-ipu" in tree.strings(p, "compatible") and tree.enabled(p)), None)
    # an interrupt thread takes its interrupt's processors when it first runs: a few flips first
    m.out(f"xzt drm {drm_card(ctx)} 100 4", timeout=30)
    allowed = m.out("for p in /proc/[0-9]*; do read c < $p/comm || continue; case $c in irq/*-imx_drm) "
                    "sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' $p/status;; esac; done 2>/dev/null").split()
    theirs = set().union(*map(cpu_list, allowed)) if allowed else set()
    if ipu is None or not theirs:
        return False, f"the tree's IPU at {ipu and hex(ipu)}; the display's interrupt threads: {len(allowed)}, on processors {sorted(theirs)}"
    # the case's own thread: on a processor the kernel's interrupts are not sent to, if there is one
    online = cpu_list(m.out("cat /sys/devices/system/cpu/online"))
    own = max(online - irqs_sent_to(m) or online)
    frame_ns = m.qmp.get("/machine/ipu1", "frame-ns")
    before = m.qmp.get("/machine/ipu1", "count-flips")
    out = m.out(f"xzt flips {drm_card(ctx)} {ipu + IPU_CM:#x} {IPU_FULL_PLANE} {','.join(map(str, sorted(theirs)))} {own} "
                f"{frame_ns} {rounds} {held} {more} {idle_ms}", timeout=120)
    taken = m.qmp.get("/machine/ipu1", "count-flips") - before
    rest = [tuple(map(int, line.split()[1:])) for line in out.splitlines() if line.startswith("rest ")]
    hold = [tuple(map(int, line.split()[1:])) for line in out.splitlines() if line.startswith("held ")]
    total = re.search(r"^flips (\d+) early (\d+) early-at-rest (\d+) void (\d+) placed (\d+)$", out, re.M)
    if not total:
        return False, f"no result: {out.strip().splitlines()[-1] if out.strip() else 'nothing'}"
    done, early, at_rest, void, placed = map(int, total.groups())

    def span(values):
        return f"{min(values)} to {max(values)} us" if values and min(values) >= 0 else "never, for some" if values else "-"

    # a held flip asked too late made no race (xzt calls it void): most must have made one. The
    # buffers taken are the flips and the program's first picture, for which the display, left on
    # by the program before, needs no mode set
    ok = (done == rounds + held and early == 0 and at_rest == 0 and placed == 1 and taken == done + 1
          and 2 * void <= held)
    made = [h for h in hold if h[0] * 1000 <= frame_ns * 3 // 10]
    return ok, (f"{len(rest)} flips at rest and {len(hold)} held ({void} of them asked too late to make the race), the display's "
                f"{len(allowed)} interrupt threads' processors {sorted(theirs)} kept busy {'as asked' if placed else 'NOT as asked'}, "
                f"the case on processor {own}; a ready bit seen set more than a quarter of a frame after the event: "
                f"{early} of the held flips that made the race, {at_rest} of those at rest; "
                f"a ready bit last seen {span([r[4] for r in rest if r[4] >= 0])} after the event at rest, "
                f"{span([h[6] for h in made if h[6] >= 0])} held; "
                f"a held flip done {span([h[1] for h in made])} after it was asked, a frame {frame_ns // 1000} us; "
                f"the machine took {taken} buffers for the first picture and {done} flips")


@case("display.flip-taken")
def display_flip_taken(ctx):
    """A flip's event does not come before the IPU takes the flip's buffer: the channel's
    buffer-ready bits, read from the IPU's registers after the event, are never seen set
    more than a quarter of a frame after it (the unit's IPU takes a buffer 0.48 ms after
    the frame's end; a frame is 16.24 ms). 20 flips at rest, and 20 asked just
    after a frame's end whose interrupt thread has not run yet, every processor it may run on
    kept busy above it until after the flip (each flip a commit made in the case's own
    thread, above those): that event belongs to a later frame's end, not to the one the
    thread is late for."""
    return flips(ctx, FLIP_ROUNDS, FLIP_ROUNDS, 0)


@case("display.flip-starved")
def display_flip_starved(ctx):
    """The same with the interrupt thread kept from running for more than a frame: two
    frames end unhandled, the flip is asked after the second, and then the thread runs. Its
    event still waits for the frame's end after the flip: every frame's end is counted
    where its interrupt arrives, whether or not the thread has run. 10 such flips."""
    return flips(ctx, FLIP_ROUNDS // 2, FLIP_ROUNDS // 2, 1)


@case("display.flip-idle")
def display_flip_idle(ctx):
    """The first flip after the display's interrupt has been off: 10 flips, each after
    400 ms of nothing with DRM's vblank-off delay set to 50 ms for the case, so the kernel
    has switched the end-of-frame interrupt off before each. A frame's end latched while it
    was off must not be taken for one that followed the flip: the event still waits for the
    IPU to take the buffer."""
    m = ctx.m
    knob = "/sys/module/drm/parameters/vblankoffdelay"
    was = m.out(f"cat {knob}").strip()
    m.out(f"echo 50 > {knob}")
    try:
        ok, said = flips(ctx, FLIP_ROUNDS // 2, 0, 0, 400)
    finally:
        m.out(f"echo {was} > {knob}")
    return ok, f"the vblank-off delay {was} ms, 50 for the case; {said}"


PWM_NS = 50000  # the period chosen, a level for each count of it
PWM_MHZ = 66  # the backlight's PWM counts on this clock (notes/board-values.md, pwm1.*); PWMPR holds two less than the period
# a level's share of the top one: stock's luminance setting 3 (a duty of 64 %), the default, and
# setting 0 (96 %), its dimmest. The fractions are levels of the tree's first table, which had 248
STOCK_DEFAULT, STOCK_DIMMEST = 89 / 248, 10 / 248


@case("backlight.levels")
def backlight_levels(ctx):
    """The backlight's levels rise with the light, which is its PWM's duty falling (the LED
    driver trims its current down by the duty): with the display on, the default level is
    stock's setting 3, a duty of 64 %; the top level is a duty of nothing; stock's dimmest one
    of 96 %; and level 0 is the PWM off and the enable line low. The period is the tree's, and
    each sample what the driver makes of the level. Turned on from off, the panel is lit after
    its backlight-after-frames whole frames, the trim first and the enable straight after (the
    driver chip's order)."""
    m = ctx.m
    bl = "/sys/class/backlight/backlight"
    default, top = (int(x) for x in m.out(f"cat {bl}/brightness {bl}/max_brightness").split())
    dimmest = round(top * STOCK_DIMMEST)
    ns = tree.cells(dict(ctx.tree(ctx.boot))["/backlight"], "pwms")[2]
    m.out(f"xzt drm {drm_card(ctx)} off")
    bg = Asking(ctx, f"xzt drm {drm_card(ctx)} asked 0")
    over = m.limit(10)
    # polled with no pause: the gap to the enable line is measured on the machine's clock, from the
    # reading taken before the last poll that found the PWM off (it came on no earlier). None if
    # the first poll found it on: then nothing says when it came on
    pwm_on, read = None, m.clock()
    while not m.qmp.get("/machine/pwm1", "enabled") and not over():
        pwm_on, read = read, m.clock()

    def enable():
        line = re.findall(r"\|enable\s*\)\s+out\s+(hi|lo)", m.out("cat /sys/kernel/debug/gpio"))
        return line[0] if len(line) == 1 else f"{len(line)} lines"
    # the panel lit after its whole frames (backlight-after-frames, the LVDS driver), then the
    # trim and the enable together, no time between them
    frames = tree.cells(dict(ctx.tree(ctx.boot))["/panel"], "backlight-after-frames")[0]
    # read the line at the machine (GPIO5_IO19, bit 19 of GPIO5's data register, over the monitor):
    # fast enough for the 50 ms low, which the guest's debugfs read over SSH can miss
    def at_machine():
        return "hi" if m.qmp.word(0x020AC000) >> 19 & 1 else "lo"
    first = at_machine()
    m.until(lambda: at_machine() == "hi", 3, 0)
    # to a mark taken after the poll that found the line high (it was high no later)
    gap = m.mark() - pwm_on if pwm_on is not None else None

    def now(level):
        if level is not None:
            m.out(f"echo {level} > {bl}/brightness")
        line = re.findall(r"\|enable\s*\)\s+out\s+(hi|lo)", m.out("cat /sys/kernel/debug/gpio"))
        return (m.qmp.get("/machine/pwm1", "enabled"), m.qmp.get("/machine/pwm1", "sample"),
                m.qmp.get("/machine/pwm1", "period"), line[0] if len(line) == 1 else f"{len(line)} lines")

    bg.asked()  # the display is on, and stays on until the levels are read
    seen = {"default": now(None), top: now(top), dimmest: now(dimmest), 0: now(0), default: now(default)}
    bg.done()
    bg.join()

    def lit(level, got):
        # as the kernel rounds: a duty in whole nanoseconds (pwm_bl), then whole counts (pwm-imx27)
        return got == (True, (top - level) * ns // top * PWM_MHZ // 1000, ns * PWM_MHZ // 1000 - 2, "hi")
    # turned on from off by the kernel (nothing hands the light over on the machine): the enable
    # no later than 50 ms after the trim (the gap is from before the PWM came on to after the line
    # was found high: the polling can only make it seem longer). Not shown by polling: that the
    # trim came first, unless the line was still low when the PWM was found on; and nothing of
    # the gap when the PWM was on before the first poll. Both need the machine's own stamps of
    # the two events (the notes: uncovered)
    delayed = frames >= 1 and (gap is None or gap <= 0.05)
    ok = (ns == PWM_NS and top == ns * PWM_MHZ // 1000 and default == round(top * STOCK_DEFAULT)
          and all(lit(default if k == "default" else k, v) for k, v in seen.items() if k != 0)
          and seen[0][0] is False and seen[0][3] == "lo" and delayed)
    said = "; ".join(f"level {default if k == 'default' else k}{' (as found)' if k == 'default' else ''}: "
                     + (f"sample {v[1]} of {v[2] + 2}" if v[0] else "the PWM off") + f", enable {v[3]}" for k, v in seen.items())
    measured = ("the gap not measured: the PWM was on before the first poll" if gap is None else
                f"the enable line high no later than {gap * 1000:.0f} ms after the PWM came on; "
                + ("the trim first" if first == "lo" else "the order not shown: the line was high when the PWM was found on"))
    return ok, f"default {default} of {top}; {measured} (the panel after {frames} whole frame(s)); {said}"


SOUND_RECORD = struct.Struct("<QBBHII")
SENT = 1


def sound_capture(ctx, cmd, timeout=60):
    """What the far end of the DSP's two links saw while `cmd` ran on the guest: (records, output)."""
    m = ctx.m
    with m.hearing:
        m._drop("sound")
    m.qmp.set("/machine/sound", "capture", True)
    try:
        status, out = m.sh(cmd, timeout)
    finally:
        m.qmp.set("/machine/sound", "capture", False)
    ctx.m.passes(0.5)
    data = m.take("sound")
    whole = len(data) // SOUND_RECORD.size * SOUND_RECORD.size
    return list(SOUND_RECORD.iter_unpack(data[:whole])), out


@case("sound.playback")
def sound_playback(ctx):
    """A stream played reaches the link's far end: on each of the two links, the frames
    written, every one, in order, as written."""
    seen, ok = [], True
    for link in (0, 1):
        frames = 22050
        recs, out = sound_capture(ctx, f"xzt pcm /dev/snd/pcmC0D{link}p p {frames}")
        lefts = [(r[4], r[5], r[3]) for r in recs if r[1] == SENT and r[2] == link]
        start = next((i for i, x in enumerate(lefts) if x[0] == 0x100000), None)
        run = 0
        if start is not None:
            for k, (left, right, flags) in enumerate(lefts[start:]):
                if left != 0x100000 + k or right != 0x200000 + k or flags:
                    break
                run += 1
        # what stays in the buffer when the stream is closed is not played: up to its four periods
        good = "wrote" in out and run >= frames - 4096
        ok &= good
        seen.append(f"link {link}: {' '.join(out.split()[-2:])}, {len(lefts)} frames at the far end, {run} of them the written ones in order from the first")
    return ok, "; ".join(seen)


@case("sound.ends-in-silence")
def sound_ends_in_silence(ctx):
    """A program that stops writing while it plays ends in a ramp and not in a step: with the
    deck's two periods of 128 frames, silence asked for over the whole buffer and a stop one
    period past it, a steady level held on each link, up on the left and down on the right, the
    program killed or only stopped. At the far end every frame is the level until the last one
    written, then each is a little nearer to zero than the one before, the two alike, to zero itself
    with the 112th, and only zeros after."""
    level, seen, ok = 0x400000, [], True
    for link, how in ((0, "KILL"), (1, "KILL"), (0, "STOP")):
        recs, out = sound_capture(ctx, f"xzt level /dev/snd/pcmC0D{link}p {level} > /tmp/hold & p=$!; "
                                       f"for i in $(seq 100); do grep -q holding /tmp/hold && break; sleep 0.05; done; "
                                       f"cat /tmp/hold; kill -{how} $p; sleep 0.3; kill -9 $p; wait $p")
        heard = [(r[4], -r[5] & 0xFFFFFF) for r in recs if r[1] == SENT and r[2] == link]  # both as heights
        last = max((i for i, x in enumerate(heard) if x == (level, level)), default=None)
        tail = heard[last:] if last is not None else []
        steps = [a[c] - b[c] for a, b in zip(tail, tail[1:], strict=False) for c in (0, 1)]
        ramp = sum(1 for x in tail[1:] if x != (0, 0))
        good = "holding" in out and ramp == 111 and all(a == b for a, b in tail) and max(steps) <= level // 100 and min(steps) >= 0 and tail[-1] == (0, 0)
        ok &= good
        seen.append(f"link {link}, {how}: {len(heard)} frames heard, {ramp} between the level and zero, the largest step "
                    f"{max(steps) if steps else 'none seen'} of {level}, the last frame {tail[-1] if tail else None}")
    return ok, "; ".join(seen)


@case("sound.capture")
def sound_capture_case(ctx):
    """The record input is captured from the far end: with the far end sending its count, the
    frames read are that count, two a frame, the right word one past the left."""
    m = ctx.m
    m.qmp.set("/machine/sound", "record-ramp", True)
    try:
        out = m.out("xzt pcm /dev/snd/pcmC0D1c c 8192", timeout=60)
    finally:
        m.qmp.set("/machine/sound", "record-ramp", False)
    frames = [tuple(map(int, line.split()[1:])) for line in out.splitlines() if line.startswith("frame ")]
    steps = {(b[0] - a[0]) & 0xFFFFFF for a, b in zip(frames, frames[1:], strict=False)}
    ok = "read 8192" in out and len(frames) == 8 and steps == {2} and all((r - left) & 0xFFFFFF == 1 for left, r in frames)
    return ok, f"{' '.join(out.split()[:6])}; read {frames[:3]}...; steps between frames {sorted(steps)}"


@case("sound.clock-stopped")
def sound_clock_stopped(ctx):
    """A link whose clock stops suspends its stream: the writer is told ESTRPIPE and the
    driver says once that the link's clock has stopped."""
    m = ctx.m
    seen = len(m.console())
    bg = Background(ctx, "xzt pcm /dev/snd/pcmC0D0p p 441000", timeout=90)
    ctx.m.passes(2.0)
    m.qmp.set("/machine/sound", "clock-1", False)
    try:
        _, out = bg.join()
    finally:
        m.qmp.set("/machine/sound", "clock-1", True)
    ctx.m.passes(0.5)
    said = [line for line in m.console()[seen:].splitlines() if "the link's clock has stopped" in line]
    ok = "ESTRPIPE after" in out and len(said) == 1
    return ok, f"the writer: {' '.join(out.split()[-3:])}; the driver said: {said[0].split('] ', 1)[-1] if said else 'nothing'} ({len(said)} lines)"
