# SPDX-License-Identifier: GPL-3.0-only
"""What every case of the emulator check works through: one running machine.

A case is a function of a `Machine`. It asserts with `m.check(what, condition)` and leaves
the machine as it found it: devices bound to mculink, the program running, every link answering, the
bus sockets drained. The runner (check.py) drains the sockets before each case as well.

The bus sockets are read all the time, by one thread, into a buffer a link: the
microcontroller model queues what the SoC clocks out for a peer that is not reading and drops
it past its queue's size (its `dropped` property), so a link left unread would lose what a
case reads from it later.
"""
import contextlib, json, os, re, selectors, shlex, socket, subprocess, threading, time
from tests.e2e.emulator import sound

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))

# The microcontrollers: label, the kernel's SPI device, the length of its reply (what a frame
# record carries), the GPIO chip and line of its ready or request line (the device tree's),
# and that line's level at idle (ready lines idle high, request lines idle low).
MCUS = [("power", "spi3.0", 36, 0, 16, 0), ("panel", "spi3.1", 20, 4, 16, 0), ("mixer", "spi4.0", 56, 0, 12, 1),
        ("jog-l", "spi2.0", 24, 3, 24, 1), ("jog-r", "spi1.0", 24, 2, 24, 1)]
LABELS = [m[0] for m in MCUS]
# The rest of the driver's table of kinds (xz-linux's xz docs, mculink/spec/README.md): the length
# of a frame the program writes, how many bytes of a reply its check covers, and which
# microcontrollers the driver polls (the emulator's model answers those with a reply the test
# sets; the others are pipes that assert a ready line).
READ_LEN = {m[0]: m[2] for m in MCUS}
WRITE_LEN = {"power": 116, "panel": 20, "mixer": 96, "jog-l": 148, "jog-r": 148}
CHECK_LEN = {"power": 32, "panel": 16, "mixer": 52, "jog-l": 20, "jog-r": 20}
# A gated microcontroller's frame on the wire is the longer of the two lengths: its reply, then
# zeros. It sends the whole of it however few bytes a transfer clocks; what a transfer leaves
# comes out at the start of the next, as on the unit.
WIRE_LEN = {l: max(READ_LEN[l], WRITE_LEN[l]) for l in READ_LEN}
POLLED = ("power", "panel")
# The sound model's socket in the run directory (sound.py)
SOUND = "sound"
# The power controller's reply: where the power switch is (1 on, 0 off).
POWER_SWITCH_AT = 27


# A touch's resistance, in ohms, when a case does not say: a placeholder, since what a finger
# gives on the unit's panel is not measured. Well under the driver's limit, so it is read.
TOUCH_OHMS = 600


def touch_line():
    """The board's touch line (deck/board.zig, `touch`): pixel = at_zero + per_raw * raw, on
    each axis."""
    text = open(os.path.join(ROOT, "deck", "board.zig")).read()
    def value(name):
        return float(re.search(rf"\.{name} = (-?[0-9.]+)", text).group(1))
    return {n: value(n) for n in ("x_at_zero", "x_per_raw", "y_at_zero", "y_per_raw")}


def touch_raw(x, y):
    """The controller's raw X and Y for the scene's pixel (x, y), held to 12 bits."""
    line = touch_line()
    rx = round((x - line["x_at_zero"]) / line["x_per_raw"])
    ry = round((y - line["y_at_zero"]) / line["y_per_raw"])
    return min(max(rx, 0), 4095), min(max(ry, 0), 4095)


def crc16_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def reply(label, covered=b"", **at):
    """A microcontroller's reply of its read length: `covered` at the start of the bytes its
    check covers, single bytes placed by offset (reply("power", b27=1)), the check stamped."""
    n, c = READ_LEN[label], CHECK_LEN[label]
    f = bytearray(n)
    covered = covered[:c]
    f[:len(covered)] = covered
    for k, v in at.items():
        f[int(k[1:])] = v
    f[c:c + 2] = crc16_x25(bytes(f[:c])).to_bytes(2, "big")
    assert len(f) == n
    return bytes(f)


# The frames the program writes (deck/input/outframe.zig), in the driver's byte order. The
# panel's and the mixer's are the frames stock settles on in its traced starts (the bench
# reference's stock-start-links.json); the jog links' are one frame each from the middle of a
# stock session (panel-tx-fixtures.json).
START_LINKS = os.path.join(ROOT, "docs", "components", "bench", "reference", "stock-start-links.json")
TX_FIXTURES = os.path.join(ROOT, "docs", "components", "bench", "reference", "panel-tx-fixtures.json")
POWER_PRESS = os.path.join(ROOT, "docs", "components", "bench", "reference", "power-press-2026-11-17.json")
COUNTER_AT = {"mixer": 8, "jog-l": 78, "jog-r": 78}
# The links written an idle frame at each open: stock's content and, where it has one, the
# program's counter. The power controller is written no frame by the program: it asks the
# link driver for the analogue outputs up or down, and the driver sends the frame
# (power_frame).
WRITTEN = ("panel", "mixer", "jog-l", "jog-r")


def power_frame(which):
    """A frame the link driver sends the power controller when the program asks for the
    analogue outputs, from the records: "running", the one stock settles on, for the outputs
    up; "wound_down", stock's first when the power switch goes off, for the outputs down."""
    import json
    if which == "running":
        with open(START_LINKS) as f:
            trace = next(iter(json.load(f)["links"]["power"]["traces"].values()))
        frame = bytearray(bytes.fromhex(trace["last_phase_hex"]))
        frame[112:114] = crc16_x25(bytes(frame[:112])).to_bytes(2, "big")
        return bytes(frame)
    with open(POWER_PRESS) as f:
        sent = [e for e in json.load(f)["press"]["events"] if e["direction"] == "to the power controller"]
    stock = bytes.fromhex(sent[0]["frame_hex"])
    return b"".join(stock[i:i + 4][::-1] for i in range(0, len(stock), 4))


def idle_frame(label, counter=0):
    """The program's idle frame for a link, counter set, check stamped."""
    import json
    if label in ("panel", "mixer"):
        with open(START_LINKS) as f:
            trace = next(iter(json.load(f)["links"][label]["traces"].values()))
        frame = bytearray(bytes.fromhex(trace["last_phase_hex"]))
    else:
        with open(TX_FIXTURES) as f:
            links = {l["link"]: l for l in json.load(f)["links"]}
        stock = bytes.fromhex(links[label]["frames"][0]["payload_hex"])
        frame = bytearray(b"".join(stock[i:i + 4][::-1] for i in range(0, len(stock), 4)))
    if label in COUNTER_AT:
        frame[COUNTER_AT[label]:COUNTER_AT[label] + 2] = counter.to_bytes(2, "big")
    n = len(frame)
    frame[n - 4:n - 2] = crc16_x25(bytes(frame[:n - 4])).to_bytes(2, "big")
    return bytes(frame)


def on_wire(label, data):
    """What a gated microcontroller sends for one reply: the reply, then zeros to its wire length."""
    return data + bytes(WIRE_LEN[label] - len(data))


# What the polled microcontrollers answer while no case says otherwise: the power controller
# with its switch on, the panel controller with nothing held.
# The power controller's reply carries the two TEMPO sliders, 14-bit, big endian at these
# offsets (docs/boards/xdj-xz/panel-protocol.md); at rest each sits at its own centre, as the
# unit's do (deck/board.zig, tempo), so a deck plays at its file's own speed.
TEMPO_AT = (2, 14)
TEMPO_CENTRES = (8130, 7678)


def power_reply(switch_on=True, tempo=TEMPO_CENTRES):
    """The power controller's reply: the power switch on or off, the sliders where given."""
    at = {f"b{POWER_SWITCH_AT}": int(switch_on)}
    for offset, value in zip(TEMPO_AT, tempo):
        at[f"b{offset}"], at[f"b{offset + 1}"] = value >> 8, value & 0xff
    return reply("power", **at)


REST = {"power": power_reply(), "panel": reply("panel")}
# The C helpers in this directory, built for the deck and copied into the guest's /tmp.
TOOLS = ("spit", "mcuio", "ubi")

# Where the supervisor's development image reads the program's arguments from at each start,
# one per line (docs/components/supervisor/spec/README.md#test-arguments-for-the-program).
PROGRAM_ARGS = "/run/deck.args"
# While this exists the supervisor's development image does not start the program.
PROGRAM_HOLD = "/run/deck.hold"

class Qmp:
    """QEMU's monitor protocol, for screen dumps."""
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(path)
        self.f = self.s.makefile("rwb", buffering=0)
        self._recv()  # greeting
        self.cmd("qmp_capabilities")
    def _recv(self):
        while True:
            line = self.f.readline()
            if not line:
                raise EOFError("qmp closed")
            msg = json.loads(line)
            if "event" not in msg:
                return msg
    def cmd(self, name, **args):
        self.f.write((json.dumps({"execute": name, "arguments": args}) + "\n").encode())
        r = self._recv()
        if "error" in r:
            raise RuntimeError(r["error"])
        return r.get("return")



class Machine:
    """The booted machine: its run directory, SSH, the monitor, the bus sockets."""

    def __init__(self, work, port):
        self.work = work
        self.port = port
        self.ok = True
        self.case = ""
        self.qmp = None
        # the first lease QEMU's network gives, which the SSH forward starts pointed at
        self.guest_address = "10.0.2.15"
        self.socks = {}

    # ---- verdicts ----
    def check(self, what, cond):
        self.ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + what, flush=True)

    # ---- the guest ----
    def ssh(self, cmd, stdin=None):
        try:
            r = subprocess.run(["ssh", "-S", "none", "-p", str(self.port), "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                                "-o", "LogLevel=ERROR", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "root@127.0.0.1", cmd],
                               capture_output=True, stdin=stdin, timeout=40)
        except subprocess.TimeoutExpired:
            # the guest went away under the command (a case that cuts the power)
            return 255, ""
        return r.returncode, r.stdout.decode(errors="replace").strip()

    def console(self):
        """Everything the guest has written to its console."""
        try:
            with open(os.path.join(self.work, "console.log"), errors="replace") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def path(self, name):
        return os.path.join(self.work, name)

    def boots(self):
        """How many times the machine has started its kernel. The program's ready lines are
        not the count: the supervisor starts the program again on its own after a failure."""
        return self.console().count("Booting Linux")

    def wait_boot(self, boots, deadline):
        """Wait until the machine has started more than `boots` times, SSH answers and the
        program has said it is ready since the latest start. A machine that came up with another Ethernet address gets another lease from QEMU's
        network, so the forward to its SSH port is pointed at the address it now has."""
        while time.time() < deadline and self.boots() <= boots:
            time.sleep(1)
        leases = re.findall(r"udhcpc: lease of ([0-9.]+) obtained", self.console())
        while time.time() < deadline and len(leases) <= boots:
            time.sleep(1)
            leases = re.findall(r"udhcpc: lease of ([0-9.]+) obtained", self.console())
        if self.qmp and leases and leases[-1] != self.guest_address:
            self.qmp.cmd("human-monitor-command", **{"command-line": f"hostfwd_remove n0 tcp:127.0.0.1:{self.port}"})
            self.qmp.cmd("human-monitor-command", **{"command-line": f"hostfwd_add n0 tcp:127.0.0.1:{self.port}-{leases[-1]}:22"})
            self.guest_address = leases[-1]
        while time.time() < deadline and self.ssh("true")[0] != 0:
            time.sleep(2)
        while time.time() < deadline and "deck: ready" not in self.console().rpartition("Booting Linux")[2]:
            time.sleep(1)
        return time.time() < deadline

    def install_tools(self):
        """Copy the helpers into the guest's /tmp, which is memory: again after every boot."""
        for tool in TOOLS:
            with open(self.path(tool), "rb") as f:
                self.ssh(f"cat > /tmp/{tool} && chmod +x /tmp/{tool}", stdin=f)

    # ---- the monitor and the bus sockets ----
    def connect(self):
        self.qmp = Qmp(self.path("qmp"))
        for l in LABELS:
            c = socket.socket(socket.AF_UNIX)
            c.connect(self.path(l))
            self.socks[l] = c
        self.heard = {l: bytearray() for l in LABELS}
        self.hearing = threading.Condition()
        # the sound path's far end: one connection for the machine's life, made before any
        # capture is asked for, so the state a capture opens with always has a listener
        self.socks[SOUND] = socket.socket(socket.AF_UNIX)
        self.socks[SOUND].connect(self.path(SOUND))
        self.sound_heard, self.sound_at = None, 0.0
        threading.Thread(target=self._listen, daemon=True).start()
        self.rest()
        # The unit's gated microcontrollers keep their ready line up, so the frame the program
        # writes at its start goes out at once; the model's line rises only for queued bytes.
        # One whole reply from each lets that frame out, as on the unit, and the link answers.
        for l in LABELS:
            if l not in POLLED:
                self.socks[l].sendall(on_wire(l, reply(l)))

    def _listen(self):
        """Read every bus socket as soon as it has bytes, into that link's buffer; ends when
        the machine's side closes them all."""
        sel = selectors.DefaultSelector()
        for l, c in self.socks.items():
            sel.register(c, selectors.EVENT_READ, l)
        while sel.get_map():
            for key, _ in sel.select():
                try:
                    data = key.fileobj.recv(65536, socket.MSG_DONTWAIT)
                except BlockingIOError:
                    continue
                except OSError:
                    data = b""
                if not data:
                    sel.unregister(key.fileobj)
                    continue
                with self.hearing:
                    if key.data == SOUND:
                        self.sound_at = time.time()
                        if self.sound_heard is not None:
                            self.sound_heard.feed(data)
                    else:
                        self.heard[key.data] += data
                    self.hearing.notify_all()

    # ---- the sound path's far end ----
    def sound_frames(self):
        """The far end's clock: frames since the machine started."""
        return self.qmp.cmd("qom-get", path="/machine/sound", property="frames")

    @contextlib.contextmanager
    def sound_capture(self):
        """What the far end of the mixer DSP's links sees for the length of the block, as a
        `sound.Capture`: read it after the block. The state comes first (a stream that already
        runs says since which frame), then every frame of both links by the one clock."""
        capture = sound.Capture()
        with self.hearing:
            self.sound_heard = capture
        self.qmp.cmd("qom-set", path="/machine/sound", property="capture", value=True)
        try:
            yield capture
        finally:
            self.qmp.cmd("qom-set", path="/machine/sound", property="capture", value=False)
            # what was queued before the capture ended is still on its way: wait until the
            # socket has been quiet for a moment
            with self.hearing:
                self.sound_at = time.time()
                while time.time() - self.sound_at < 0.3:
                    self.hearing.wait(0.1)
                self.sound_heard = None

    def sound_take(self, frames, timeout=60):
        """A capture of the next `frames` frames of the far end's clock."""
        with self.sound_capture() as capture:
            end = self.sound_frames() + frames
            deadline = time.time() + timeout
            while self.sound_frames() < end and time.time() < deadline:
                time.sleep(0.05)
        return capture

    def rest(self):
        """The polled microcontrollers answer as at rest."""
        for l in POLLED:
            self.socks[l].sendall(REST[l])

    def send(self, label, data):
        """Bytes from a microcontroller. A gated one: they wait on its MISO and assert its
        line; a whole frame is `on_wire`. A polled one: a whole reply (its read length), which it answers with from the
        next transfer on."""
        self.socks[label].sendall(data)

    def offer(self, label, data):
        """As much of `data` as the model takes now, without waiting; how many bytes it took."""
        try:
            return self.socks[label].send(data, socket.MSG_DONTWAIT)
        except BlockingIOError:
            return 0

    def recv(self, label, n, timeout=2):
        """Up to n bytes the SoC clocked out to a microcontroller, within `timeout` seconds."""
        deadline = time.time() + timeout
        with self.hearing:
            buf = self.heard[label]
            while len(buf) < n and self.hearing.wait(max(0.0, deadline - time.time())):
                pass
            data = bytes(buf[:n])
            del buf[:n]
        return data

    def take(self, label, timeout):
        """Everything the SoC has clocked out to a microcontroller, waiting up to `timeout`
        seconds for the first of it."""
        with self.hearing:
            buf = self.heard[label]
            if not buf:
                self.hearing.wait_for(lambda: buf, timeout)
            data = bytes(buf)
            buf.clear()
        return data

    def drain(self):
        """Forget what the links have heard, once they have been quiet for 50 ms."""
        with self.hearing:
            while True:
                sizes = [len(b) for b in self.heard.values()]
                self.hearing.wait(0.05)
                if sizes == [len(b) for b in self.heard.values()]:
                    break
            for b in self.heard.values():
                b.clear()

    # ---- the deck program ----
    _signal = "for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ \"$c\" = deck ] && kill -%s ${p#/proc/}; done"

    def signal_program(self, name, then=""):
        return self.ssh(self._signal % name + (("; " + then) if then else ""))

    def stats(self):
        """The program's counters (/run/deck.stats, written on SIGUSR1), with the guest's
        clock read in the command that asks, so two samples give a rate."""
        _, up = self.signal_program("USR1", "cat /proc/uptime")
        time.sleep(0.5)
        _, t = self.ssh("cat /run/deck.stats")
        d = dict(l.split() for l in t.splitlines() if len(l.split()) == 2)
        d["uptime"] = up.split()[0] if up.split() else "0"
        return d

    @contextlib.contextmanager
    def program_stopped(self):
        """With the program stopped, frames on the links come to the case, not to it. A node
        has one reader, so the links are bound afresh while the program is stopped: its files
        belong to the binding that went, and the case may open each node. On leaving, the
        program goes on, reopens its nodes from the device events, and is waited for."""
        devs = " ".join(m[1] for m in MCUS)
        self.signal_program("STOP")
        self.ssh(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind; done; "
                 f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/bind; done")
        try:
            yield
        finally:
            self.ssh("for l in %s; do /tmp/mcuio dump $l 70 200 > /dev/null; done" % " ".join(LABELS))
            self.signal_program("CONT")
            self.check("the program has its links open again after the case", self.wait_program_links())

    def _restart_program(self, args, before="", links=True):
        """Leave `args` for the program (none: its own again) and have the supervisor start it
        anew; True once it has stopped cleanly (a stop asked for, which the supervisor does not
        count toward giving it up), is ready again and, with `links`, has its five links open.
        `before` is shell run in the same command just ahead of the signal."""
        if args:
            # written beside and moved, so a start never reads half of it
            words = " ".join(shlex.quote(a) for a in args)
            self.ssh(f"printf '%s\\n' {words} > {PROGRAM_ARGS}.new && mv {PROGRAM_ARGS}.new {PROGRAM_ARGS}")
        else:
            self.ssh(f"rm -f {PROGRAM_ARGS}")
        ready = self.console().count("deck: ready")
        clean = self.console().count("deck exited cleanly")
        self.ssh(before + self._signal % "TERM")
        deadline = time.time() + 40
        while time.time() < deadline and self.console().count("deck: ready") == ready:
            time.sleep(0.5)
        if self.console().count("deck: ready") == ready or self.console().count("deck exited cleanly") == clean:
            return False
        return self.wait_program_links(20) if links else True

    @contextlib.contextmanager
    def program_held(self, who):
        """The program held off its core and its devices for the length of the block
        (`/run/deck.hold`, the supervisor's spec): a program that is not running has not hung,
        so nothing is counted and the watchdog is kicked. It is how a probe has the deck
        threads' core and the sound devices, each of which has one playback stream. `who` is
        the case, for its two checks."""
        before = len(self.console())
        self.ssh("touch " + PROGRAM_HOLD + "; " + self._signal % "TERM")
        held = "deck: held while " + PROGRAM_HOLD + " exists"
        deadline = time.time() + 15
        while time.time() < deadline and held not in self.console()[before:]:
            time.sleep(0.5)
        self.check(f"{who}: the program is held off the deck threads' core and its devices", held in self.console()[before:])
        try:
            yield
        finally:
            ready = self.console().count("deck: ready")
            self.ssh("rm -f " + PROGRAM_HOLD)
            deadline = time.time() + 20
            while time.time() < deadline and self.console().count("deck: ready") == ready:
                time.sleep(0.5)
            self.check(f"{who}: with the hold gone the program starts again and has its links open",
                       self.console().count("deck: ready") > ready and self.wait_program_links(20))

    @contextlib.contextmanager
    def program_with(self, args):
        """With the program started on these arguments in place of the plan's (the
        supervisor's development image reads them from PROGRAM_ARGS at each start); on leaving,
        the program is back on its own."""
        self.check(f"the program is started with {' '.join(args)}", self._restart_program(args))
        try:
            yield
        finally:
            self.check("the program is back on its own arguments", self._restart_program([]))

    # ---- a USB stick ----
    # The deck's host port is the SoC's second USB controller.
    STICK_BUS = "usb-bus.1"

    def stick_attach(self, image):
        """Plug a stick (an image file, see stick.py) into the USB host port. Reads go through
        a throttle that starts unlimited (stick_limit). Returns whether the kernel saw its
        first partition within 20 s."""
        self.qmp.cmd("object-add", **{"qom-type": "throttle-group", "id": "stick-throttle"})
        self.qmp.cmd("blockdev-add", driver="throttle", **{"node-name": "stick0", "throttle-group": "stick-throttle"},
                     file={"driver": "raw", "file": {"driver": "file", "filename": image}})
        self.qmp.cmd("device_add", driver="usb-storage", drive="stick0", id="stick", bus=self.STICK_BUS, removable=True)
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.ssh("test -b /dev/sda1")[0] == 0:
                return True
            time.sleep(0.5)
        return False

    # ---- the touch controller: emu's TSC2007 model, set over the monitor in the controller's
    # raw 12-bit X and Y and the touch's resistance (lower is harder; the driver reports a
    # pressure of its limit less the resistance, and drops a touch above the limit) ----

    def touch(self, x, y, ohms=None):
        """Press, or move a press, at the scene's pixel (x, y): the raw values from the board's
        touch line (deck/board.zig), inverted. Returns once the program has read a report of
        it, or after 10 s; the guest's pace is not the case's."""
        rx, ry = touch_raw(x, y)
        before = self._touch_reports()
        self.qmp.cmd("qom-set", path="/machine/tsc2007", property="touch",
                     value=f"{rx} {ry} {TOUCH_OHMS if ohms is None else ohms}")
        return self._touch_reports_after(before)

    def release(self):
        """Lift the touch; returns once the program has read the lift, or after 10 s."""
        before = self._touch_reports()
        self.qmp.cmd("qom-set", path="/machine/tsc2007", property="touch", value="up")
        return self._touch_reports_after(before)

    def press(self, x, y, ohms=None):
        """A tap at (x, y): a press and its release."""
        self.touch(x, y, ohms)
        self.release()

    def _touch_reports(self):
        return int(self.stats().get("touch.reports", -1))

    def _touch_reports_after(self, before, wait=10):
        deadline = time.time() + wait
        while time.time() < deadline:
            now = self._touch_reports()
            if now > before:
                return now
            time.sleep(0.2)
        return before

    def stick_limit(self, read_bytes_per_second):
        """Slow the stick's reads to this rate; 0 removes the limit."""
        limits = {k: 0 for k in ("bps-total", "bps-read", "bps-write", "iops-total", "iops-read", "iops-write")}
        limits["bps-read"] = read_bytes_per_second
        self.qmp.cmd("qom-set", path="/objects/stick-throttle", property="limits", value=limits)

    def stick_pull(self):
        """Pull the stick out, whatever the guest is doing with it. The image file is then
        the stick as it left the port: what the guest had not written is not in it."""
        self.qmp.cmd("device_del", id="stick")
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                self.qmp.cmd("blockdev-del", **{"node-name": "stick0"})
                break
            except RuntimeError:
                time.sleep(0.2)     # the device is still letting go of it
        self.qmp.cmd("object-del", id="stick-throttle")

    # ---- the links ----
    def rebind_links(self):
        """Unbind and bind the five microcontrollers, so sequence numbers and counters start
        from zero, and wait for the program to have its nodes open again."""
        devs = " ".join(m[1] for m in MCUS)
        self.ssh(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind; done; "
                 f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/bind; done")
        return self.wait_program_links()

    def wait_program_links(self, seconds=6):
        deadline = time.time() + seconds
        while time.time() < deadline:
            s = self.stats()
            if all(s.get(f"mcu.{l}.open") == "1" for l in LABELS):
                return True
        return False

    def link_counters(self, label):
        _, t = self.ssh(f"cat /sys/kernel/debug/mculink/{label}")
        w = t.split()
        return dict(zip(w[0::2], map(int, w[1::2])))
