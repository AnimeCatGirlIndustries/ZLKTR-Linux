# SPDX-License-Identifier: GPL-2.0-only
"""One emulated machine, as the cases see it: started by xz-emu's own command (`xz-emu direct`,
which takes the emulator lease and becomes QEMU with the same process id), and reached through
what xz-emu's interface document names: the run directory's sockets (the five microcontrollers,
the sound path's far end), its monitor (QMP) and the guest's port 22, forwarded, where the test
root's command agent listens (guest/xzt.zig).

The five microcontrollers are models of their firmware: each answers by itself, with its own
reply and its own check. A socket carries to the test what the SoC sent (a polled one's frame
when it differs from the one before, a gated one's every transfer) and takes from the test a
whole reply, which stands as that microcontroller's inputs (the power controller's 36 bytes,
the mixer's 96, a jog's 148; the panel has none). What a model made of the SoC's frames is read
over the monitor: `far`."""
import contextlib
import json
import re
import secrets
import selectors
import socket
import subprocess
import threading
import time
from pathlib import Path

# The microcontrollers by xz-emu's names: their sockets in the run directory and their models on
# the monitor (/machine/mcu-<name>). The cases speak of each by that name.
MCUS = ("power", "panel", "mixer", "jog-l", "jog-r")
# Each one's node label in the tree: /dev/mcu-<label> and its debugfs files. The panel
# microcontroller's port on the SoC's bus is its update port (xz/docs/mculink/spec/panel.md).
NODE = {"power": "power", "panel": "panel-update", "mixer": "mixer", "jog-l": "jog-l", "jog-r": "jog-r"}
# Polled every 2 ms: the power controller. Written, a transfer for each frame written and none
# otherwise: the panel's update port. Gated by a ready line: the rest.
POLLED = ("power",)
WRITTEN = ("panel",)
# The sockets that speak only when something changes: the polled and written microcontrollers',
# which hand on a sent frame that differs from the one before, and the sound path's. The mixer's
# and the jogs' hand on every transfer, and their ready lines are low but while a frame is
# processed, so the driver clocks them without pause: those sockets are never quiet.
SPARSE = POLLED + WRITTEN + ("sound",)
# No wait on a started machine is without a bound: a monitor or a socket that does not answer in
# this long (the host's) is a failed case with a message, never a run that hangs. The wait for a
# start is the launcher's own, `--wait`.
QMP_S = 30
SOCKET_S = 10
# What is kept of a socket's bytes: one that is never quiet is cut at its old end past this.
KEPT = 16 << 20
TRAILER = re.compile(rb"\x00XZT:(\d+)\n$")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Qmp:
    """QEMU's monitor: commands, and the events it sends, kept in order."""

    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(QMP_S)
        self.s.connect(str(path))
        self.f = self.s.makefile("rwb", buffering=0)
        self.events = []
        self.lock = threading.Lock()
        self._recv()
        self.cmd("qmp_capabilities")

    def _recv(self):
        while True:
            line = self.f.readline()
            if not line:
                raise EOFError("the monitor closed")
            msg = json.loads(line)
            if "event" in msg:
                self.events.append(msg)
                continue
            return msg

    def cmd(self, name, **args):
        with self.lock:
            self.f.write((json.dumps({"execute": name, "arguments": args}) + "\n").encode())
            r = self._recv()
        if "error" in r:
            raise RuntimeError(f"{name}: {r['error'].get('desc', r['error'])}")
        return r.get("return")

    def get(self, path, prop):
        return self.cmd("qom-get", path=path, property=prop)

    def set(self, path, prop, value):
        return self.cmd("qom-set", path=path, property=prop, value=value)

    def word(self, address):
        """A 32-bit word of the guest's physical memory or a device's register."""
        out = self.cmd("human-monitor-command", **{"command-line": f"xp /1wx {address:#x}"})
        return int(re.search(r":\s+0x([0-9a-fA-F]+)", out)[1], 16)

    def close(self):
        with contextlib.suppress(OSError):
            self.s.close()


BOOT_S = 60    # the machine's seconds a start may take until the guest's agent answers: some 3 of its uptime as read then
RESET_S = 60   # and those to a reset that is on its way: the longest awaited is a panic's, 10 s after it
HUNG_S = 300   # the host's seconds after which a machine that did not do what was awaited is taken for hung
TRY_S = 1      # the machine's seconds a try at a guest that may be starting has for its answer,
TRY_HOST_S = 5   # and the host's it has at the least


class Machine:
    """A started machine. `start` returns once QEMU runs (the lease taken) and its monitor and
    sockets are connected; `wait_agent` once the guest's agent answers."""

    def __init__(self, run_dir, emu, kernel, dtb, initrd, nand):
        self.run = Path(run_dir)
        self.emu, self.kernel, self.dtb, self.initrd, self.nand = emu, kernel, dtb, initrd, nand
        self.port = free_port()
        self.proc = None
        self.qmp = None
        self.socks = {}
        self.asker = None  # the last program that asks a case to act (cases.links.Asking)
        self.sent = {}  # label: the replies sent to its model since the machine's start
        self.heard = {}
        # how many bytes of each socket's stream have been dropped from the front of what is
        # kept: a socket is a stream of whole transfers with no marks between them, so a transfer's
        # start is known only by its place in the stream, never by where a forgetting landed
        self.dropped = {}
        self.hearing = threading.Condition()
        self.silence = ""  # why the last wait for a start ended without one

    # ---- life ----
    def argv(self, wait):
        """The emulator's command for this machine."""
        argv = [str(self.emu), "direct", "--run", str(self.run), "--kernel", str(self.kernel), "--dtb", str(self.dtb),
                "--initrd", str(self.initrd), "--nand", str(self.nand), "--ssh-port", str(self.port),
                # the guest's clock from its own instructions, on one host thread, so a second
                # machine or a build beside it moves nothing a case reads on that clock
                "--counted"]
        if wait:
            argv += ["--wait", str(wait)]
        return argv

    def start(self, wait):
        argv = self.argv(wait)
        self.stderr = open(self.run / "zlktr-emu.stderr", "wb")
        self.proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=self.stderr, stdin=subprocess.DEVNULL)
        while not (self.run / "qmp").exists():
            if self.proc.poll() is not None:
                raise RuntimeError(f"the machine did not start: {self.stderr_text() or 'exit ' + str(self.proc.returncode)}")
            time.sleep(0.2)
        deadline = time.time() + 30
        while True:
            try:
                self.qmp = Qmp(self.run / "qmp")
                break
            except OSError:
                if time.time() > deadline or self.proc.poll() is not None:
                    raise
                time.sleep(0.2)
        for label in MCUS + ("sound",):
            c = socket.socket(socket.AF_UNIX)
            c.connect(str(self.run / label))
            c.settimeout(SOCKET_S)
            self.socks[label] = c
            self.heard[label] = bytearray()
            self.dropped[label] = 0
        threading.Thread(target=self._listen, daemon=True).start()

    def stderr_text(self):
        try:
            return (self.run / "zlktr-emu.stderr").read_text(errors="replace").strip()
        except OSError:
            return ""

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.qmp:
            self.qmp.close()
        for c in self.socks.values():
            with contextlib.suppress(OSError):
                c.close()
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    # ---- the guest ----
    def limit(self, seconds, host=None):
        """A limit of `seconds` on something the guest does, as a question to ask while waiting:
        is it over? The seconds are the machine's (what the guest does takes the machine's time,
        and a counted machine under a loaded host runs at a fraction of the host's), and never
        fewer than `host` of the host's, `seconds` unless given. A machine that has no clock to
        read, stopped or without a monitor, has `host` of the host's from when that was seen; one
        whose clock stands has HUNG_S of them. The machine's seconds are from a reading of its
        clock, which may be behind: the limit is the seconds less that reading's lag, so a limit
        is not a measure."""
        host = seconds if host is None else host
        began = time.time()

        def clock():
            try:
                if self.qmp is not None and self.status() == "running":
                    return self.clock()
            except (OSError, RuntimeError, EOFError, ValueError):
                pass  # the monitor gone or closing: no clock to go by
            return None
        first = clock()
        last, gone = [first, began], began if first is None else None

        def over():
            nonlocal first, gone
            now = time.time()
            if first is not None and now - began < host:
                return False
            at = clock()
            if at is None:
                gone = now if gone is None else gone
                return now - gone >= host
            gone = None
            if first is None:  # stopped when the wait began: the machine's seconds count once it runs
                first = at
                last[:] = at, now
            if at > last[0]:
                last[:] = at, now
            return at - first >= seconds or now - last[1] > HUNG_S
        return over

    def until(self, test, seconds, pause=0.05):
        """Ask `test` until it answers with something true, at most `seconds` (a `limit`): its last
        answer. It is asked once more after the limit is over. `pause` is the host's, between two
        askings, so the machine may be stopped; it is no delay a case may count on."""
        over = self.limit(seconds)
        while True:
            late = over()
            got = test()
            if got or late:
                return got
            time.sleep(pause)

    def sh(self, cmd, timeout=60, host=None):
        """Run `cmd` under the guest's /bin/sh: (exit status, what it wrote). Status 255 and
        what came when the agent could not be reached or did not finish in `timeout` (a `limit`,
        with its `host`)."""
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.settimeout(0.5)
                s.sendall(cmd.encode() + b"\n")
                data = b""
                over = self.limit(timeout, host)
                while not over():
                    try:
                        chunk = s.recv(65536)
                    except TimeoutError:
                        continue
                    if not chunk:
                        break
                    data += chunk
                    if TRAILER.search(data[-16:]):
                        break
        except OSError:
            return 255, ""
        found = TRAILER.search(data)
        if not found:
            return 255, data.decode(errors="replace")
        return int(found[1]), data[:found.start()].decode(errors="replace").rstrip("\n")

    def out(self, cmd, timeout=60):
        return self.sh(cmd, timeout)[1]

    def wait_agent(self, seconds=BOOT_S, cmd="true", says=""):
        """Wait, at most `seconds` (a `limit`), for a start: until the guest's agent answers `cmd`
        with `says`. Whether it did. No longer once the machine's process has ended or its kernel
        has panicked: `silence` says which. Each try has TRY_S, for its connection may have been
        cut by a reset or made before anything listened: a longer one would tell of the start
        late, a shorter one of the host's alone be no time at all to a slow machine. A clock that
        stands is told after twice HUNG_S: a try's, and the last asking's."""
        panics = self.panics()
        self.silence = f"the agent did not answer within {seconds} s of the machine's clock, or that clock stood"

        def ended():
            if not self.alive():
                self.silence = f"the machine's process ended: {self.stderr_text() or 'it said nothing'}"
            elif self.sh(cmd, TRY_S, TRY_HOST_S) == (0, says):
                self.silence = ""
            elif self.panics() > panics:
                self.silence = "the kernel panicked"
            else:
                return False
            return True
        return self.until(ended, seconds, 0.5) and not self.silence

    def panics(self):
        return self.console().count("Kernel panic")

    def console(self):
        try:
            return (self.run / "console.log").read_text(errors="replace")
        except OSError:
            return ""

    def boots(self):
        return self.console().count("Booting Linux")

    def resets(self):
        return self.qmp.get("/machine", "resets")

    def status(self):
        return self.qmp.cmd("query-status").get("status", "")

    def clock(self):
        """The machine's time on its own clock (QEMU's virtual clock) as the monitor reads it, in
        seconds: never ahead, and on a counted machine behind by what the guest has run or idled
        since the clock was last brought up to date. A time no earlier than which the read
        happened; for one no later, a mark."""
        return self.qmp.get("/machine", "clock-ns") / 1e9

    def mark(self):
        """A time of the machine's clock known on both sides, in seconds: no earlier than the
        machine's time when this was called and no later than its time when it returned. What a
        case saw between two marks happened between their times. One asker at a time, and only
        of a running machine: a stopped one's clock stands and no mark comes."""
        mine = secrets.randbelow(2**32 - 1) + 1
        self.qmp.set("/machine", "clock-mark", mine)
        hung = time.time() + HUNG_S
        while self.qmp.get("/machine", "clock-mark") != mine:
            if time.time() > hung:
                raise RuntimeError("the machine's clock did not move past a mark: stopped or hung")
            time.sleep(0.001)
        return self.qmp.get("/machine", "clock-mark-ns") / 1e9

    def passes(self, seconds):
        """Let `seconds` of the machine's clock pass: a case's delay is the machine's time, which
        the guest's waits are in, not the host's, which a counted machine does not keep. At least
        that much has passed on return (from a mark; the clock's reading is never ahead). One asker
        at a time, as a mark is: the case's own thread, not a command run beside it. Of a
        running machine: one already stopped is given the host's seconds, and one whose reading
        stands for HUNG_S of the host's is hung."""
        if self.status() != "running":
            time.sleep(seconds)  # a stopped machine's clock stands: nothing of its own to wait for
            return
        start = self.mark()
        last, hung = start, time.time() + HUNG_S
        while True:
            at = self.clock()
            if at - start >= seconds:
                return
            if at > last:
                last, hung = at, time.time() + HUNG_S
            if time.time() > hung:
                raise RuntimeError(f"the machine's clock stood at {last:.3f} s through a delay of {seconds} s: stopped or hung")
            time.sleep(0.002)

    def wait_uptime(self, seconds):
        """Wait until the guest's uptime is `seconds`, and return the whole seconds it then read.
        The wait is the guest's, on its clock, however long the host takes over it: the machine is
        taken for hung only when its uptime has not moved, or it has not answered, for HUNG_S of
        the host's."""
        last, hung = None, time.time() + HUNG_S
        while True:
            rc, said = self.sh("cut -d. -f1 /proc/uptime")
            if rc == 0 and said.isdigit():
                if int(said) >= seconds:
                    return int(said)
                if int(said) != last:
                    last, hung = int(said), time.time() + HUNG_S
            if time.time() > hung:
                stood = "the guest did not answer" if last is None else f"the guest's uptime stood at {last} s"
                raise RuntimeError(f"{stood}, awaited {seconds} s: stopped or hung")
            time.sleep(1)

    def uptime_at_zero(self):
        """The machine's time at which this start's guest uptime was 0: the kernel's clock begins
        only once it has unpacked itself, seconds after the reset. The guest's uptime (which
        /proc/uptime cuts to 10 ms) is read between two marks of the machine's clock, and the
        closest of three pairs is taken: the answer, and how far off it may be either way (half
        that pair's width and half the 10 ms)."""
        best = None
        for _ in range(3):
            before = self.mark()
            said = self.out("cut -d' ' -f1 /proc/uptime", timeout=HUNG_S)
            after = self.mark()
            try:
                uptime = float(said)
            except ValueError:
                raise RuntimeError(f"the guest's uptime did not read: it said {said!r}") from None
            if best is None or after - before < (best[1] - 0.005) * 2:
                best = ((before + after) / 2 - uptime - 0.005, (after - before) / 2 + 0.005)
        return best

    def wait_reset(self, before, zero=0.0, seconds=RESET_S):
        """Wait, at most `seconds` (a `limit`), until the machine has been reset more than `before`
        times: the guest's uptime at which it was reset, by the machine's clock (`zero` from
        uptime_at_zero, taken before; without it the answer only says that a reset came); or
        None if no reset came."""
        if self.until(lambda: self.resets() > before, seconds, 0.1):
            return self.qmp.get("/machine", "reset-ns") / 1e9 - zero
        return None

    def reboot(self, seconds=BOOT_S):
        """Reset and start the machine (from a shutdown too) and wait for its agent."""
        self.qmp.cmd("system_reset")
        if self.status() != "running":
            self.qmp.cmd("cont")
        return self.wait_agent(seconds)

    # ---- the microcontrollers' and the sound path's sockets ----
    def _listen(self):
        sel = selectors.DefaultSelector()
        for label, c in self.socks.items():
            sel.register(c, selectors.EVENT_READ, label)
        while sel.get_map():
            for key, _ in sel.select():
                try:
                    data = key.fileobj.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    sel.unregister(key.fileobj)
                    continue
                with self.hearing:
                    buf = self.heard[key.data]
                    buf += data
                    if len(buf) > KEPT:
                        self._drop(key.data, len(buf) - KEPT // 2)
                    self.hearing.notify_all()

    def _drop(self, label, n=None):
        """Forget the first n bytes a socket heard (all of them if not said), keeping the count
        of the stream's place. Under `hearing`."""
        buf = self.heard[label]
        n = len(buf) if n is None else min(n, len(buf))
        del buf[:n]
        self.dropped[label] += n

    def send(self, label, data):
        """A whole reply for a microcontroller's model, which stands as its inputs: the model
        answers with them in its own reply from then on. Never part of one, nor two."""
        self.socks[label].sendall(data)
        self.sent[label] = self.sent.get(label, 0) + 1

    def far(self, label, *props):
        """A microcontroller's model as the monitor shows it, by the named properties:
        `periods` the transfers it saw, `accepted` and `refused` the frames whose check passed
        and failed there, and its states."""
        return {p: self.qmp.get(f"/machine/mcu-{label}", p) for p in props}

    def far_reaches(self, label, prop, value, timeout=5):
        """Wait, at most `timeout` seconds (a `limit`), for a model's count to reach `value`: the count."""
        self.until(lambda: self.far(label, prop)[prop] >= value, timeout, 0.02)
        return self.far(label, prop)[prop]

    def _hears(self, timeout, look):
        """Ask `look(late)` under `hearing`, again as more is heard, until it answers other than
        None or `timeout` seconds (a `limit`) are over: its answer. It is asked a last time then,
        `late` true. The limit asks the monitor, so it is never asked under `hearing`, which the
        thread that reads the sockets needs: what they say is not held up by the monitor."""
        over = self.limit(timeout)
        while True:
            late = over()
            with self.hearing:
                got = look(late)
                if got is not None or late:
                    return got
                self.hearing.wait(0.2)

    def find_transfer(self, label, size, match, timeout=3):
        """Wait for a transfer of `size` bytes that `match` accepts, among the whole transfers a
        socket heard since it was last forgotten: (what was heard before it, the transfer), both
        then forgotten; or (None, None) if none came within `timeout` seconds. For a written
        frame, whose counter and check the driver stamps, compared by its content."""
        # by the stream's place, not the buffer's: a forgetting that landed inside a transfer
        # leaves its tail, which is no transfer and may still be on its way
        with self.hearing:
            first = at = self._edge(label, size)

        def look(late):
            nonlocal first, at
            buf = self.heard[label]
            first, at = max(first, self._edge(label, size)), max(at, self._edge(label, size))
            while at + size <= self.dropped[label] + len(buf):
                k = at - self.dropped[label]
                t = bytes(buf[k:k + size])
                if match(t):
                    before = bytes(buf[first - self.dropped[label]:k])
                    self._drop(label, k + size)
                    return before, t
                at += size
            return None
        return self._hears(timeout, look) or (None, None)

    def _edge(self, label, size):
        """The stream's place of the first whole transfer of `size` bytes among what is kept."""
        return self.dropped[label] + -self.dropped[label] % size

    def recv_transfers(self, label, size, count, timeout=3):
        """Up to `count` whole transfers of `size` bytes a socket heard, from the first whole
        one kept, within `timeout` seconds; they and what was before them are then forgotten."""
        def look(late):
            buf = self.heard[label]
            k = self._edge(label, size) - self.dropped[label]
            n = min(max(0, len(buf) - k) // size, count)
            if n < count and not late:
                return None
            data = bytes(buf[k:k + n * size])
            self._drop(label, k + n * size if n else 0)
            return data
        return self._hears(timeout, look)

    def forget(self, label):
        """Forget what one socket has heard so far."""
        with self.hearing:
            self._drop(label)

    def recv(self, label, n, timeout=3):
        """Up to n bytes the SoC clocked out to a microcontroller, within `timeout` seconds."""
        def look(late):
            data = bytes(self.heard[label][:n])
            if len(data) < n and not late:
                return None
            self._drop(label, n)
            return data
        return self._hears(timeout, look)

    def take(self, label):
        """Everything heard on a socket so far."""
        with self.hearing:
            data = bytes(self.heard[label])
            self._drop(label)
        return data

    def drain(self, quiet=0.1, limit=1.0):
        """Forget what the sockets have heard, once those that speak only on a change have been
        quiet for `quiet` seconds of the machine's, or after `limit` seconds whatever they do."""
        over = self.limit(limit)
        said = None
        while True:
            late = over()
            with self.hearing:
                before, said = said, [self.dropped[k] + len(self.heard[k]) for k in SPARSE]
                if said == before or late:
                    for label in self.heard:
                        self._drop(label)
                    return
            self.passes(quiet)
