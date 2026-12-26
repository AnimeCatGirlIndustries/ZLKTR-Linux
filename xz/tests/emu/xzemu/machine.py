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
# No wait here is without a bound: a monitor or a socket that does not answer in this long is a
# failed case with a message, never a run that hangs.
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


HUNG_S = 300   # the host's seconds after which a machine that did not do what was awaited is taken for hung


class Machine:
    """A started machine. `start` returns once QEMU runs (the lease taken) and its monitor and
    sockets are connected; `wait_agent` once the guest's agent answers."""

    def __init__(self, run_dir, emu, kernel, dtb, initrd, nand, counted=False):
        self.run = Path(run_dir)
        self.counted = counted
        self.emu, self.kernel, self.dtb, self.initrd, self.nand = emu, kernel, dtb, initrd, nand
        self.port = free_port()
        self.proc = None
        self.qmp = None
        self.socks = {}
        self.heard = {}
        # how many bytes of each socket's stream have been dropped from the front of what is
        # kept: a socket is a stream of whole transfers with no marks between them, so a transfer's
        # start is known only by its place in the stream, never by where a forgetting landed
        self.dropped = {}
        self.hearing = threading.Condition()

    # ---- life ----
    def argv(self, wait):
        """The emulator's command for this machine."""
        argv = [str(self.emu), "direct", "--run", str(self.run), "--kernel", str(self.kernel), "--dtb", str(self.dtb),
                "--initrd", str(self.initrd), "--nand", str(self.nand), "--ssh-port", str(self.port),
                # counted: the guest's clock from its own instructions, on one host thread, so a
                # second machine or a build beside it moves nothing a case reads on that clock.
                # Otherwise both of the emulator's places: the cases measure rates and times (the
                # links, sound, page flips, wakes), which a second machine on the host's processors slows
                "--counted" if self.counted else "--sole"]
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
    def limit(self, seconds, poll=False):
        """A limit of `seconds` on something the guest does, as a question to ask while waiting:
        is it over? The seconds are the machine's while its clock moves (what the guest does takes
        the machine's time, and a counted machine under a loaded host runs at a fraction of the
        host's), never fewer than the host's; and the host's alone for a poll (a try that is made
        again), for a machine that is stopped or has no monitor, and HUNG_S of them for one whose
        clock stands. The machine's seconds are from a reading of its clock, which may be behind:
        the limit is the seconds less that reading's lag, so a limit is not a measure."""
        began = time.time()

        def clock():
            try:
                if self.qmp is not None and self.status() == "running":
                    return self.clock()
            except (OSError, RuntimeError, EOFError, ValueError):
                pass  # the monitor gone or closing: no clock to go by
            return None
        first = None if poll else clock()
        last = [first, began]

        def over():
            now = time.time()
            if now - began < seconds:
                return False
            at = None if first is None else clock()
            if at is None:
                return True
            if at > last[0]:
                last[:] = at, now
            return at - first >= seconds or now - last[1] > HUNG_S
        return over

    def sh(self, cmd, timeout=60, poll=False):
        """Run `cmd` under the guest's /bin/sh: (exit status, what it wrote). Status 255 and
        what came when the agent could not be reached or did not finish in `timeout` (`limit`:
        the machine's seconds while its clock moves; the host's for a `poll`, a try made again
        by a loop that has its own end)."""
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.settimeout(0.5)
                s.sendall(cmd.encode() + b"\n")
                data = b""
                over = self.limit(timeout, poll)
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

    def wait_agent(self, deadline):
        while time.time() < deadline:
            if not self.alive():
                return False
            if self.sh("true", timeout=5, poll=True)[0] == 0:
                return True
            time.sleep(1)
        return False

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

    def wait_reset(self, before, zero=0.0, seconds=HUNG_S):
        """Wait until the machine has been reset more than `before` times: the guest's uptime
        at which it was reset, by the machine's clock (`zero` from uptime_at_zero, taken before;
        without it the answer only says that a reset came); or None if no reset came. `seconds` is the host's and only ends a wait on a machine that
        is hung: no case reads it as a time."""
        t0 = time.time()
        while time.time() - t0 < seconds:
            if self.resets() > before:
                return self.qmp.get("/machine", "reset-ns") / 1e9 - zero
            time.sleep(0.1)
        return None

    def reboot(self, seconds=240):
        """Reset and start the machine (from a shutdown too) and wait for its agent."""
        self.qmp.cmd("system_reset")
        if self.status() != "running":
            self.qmp.cmd("cont")
        return self.wait_agent(time.time() + seconds)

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
        answers with them in its own reply from then on. Never part of one."""
        self.socks[label].sendall(data)

    def far(self, label, *props):
        """A microcontroller's model as the monitor shows it, by the named properties:
        `periods` the transfers it saw, `accepted` and `refused` the frames whose check passed
        and failed there, and its states."""
        return {p: self.qmp.get(f"/machine/mcu-{label}", p) for p in props}

    def far_reaches(self, label, prop, value, timeout=5):
        """Wait, at most `timeout` seconds, for a model's count to reach `value`: the count."""
        end = time.time() + timeout
        while True:
            got = self.far(label, prop)[prop]
            if got >= value or time.time() >= end:
                return got
            time.sleep(0.02)

    def find(self, label, pattern, timeout=3):
        """Wait for `pattern` among what a socket heard: what was heard before it (both are
        then forgotten), or None if it did not come within `timeout` seconds."""
        end = time.time() + timeout
        with self.hearing:
            buf = self.heard[label]
            while True:
                at = buf.find(pattern)
                if at >= 0:
                    before = bytes(buf[:at])
                    self._drop(label, at + len(pattern))
                    return before
                left = end - time.time()
                if left <= 0:
                    return None
                self.hearing.wait(left)

    def find_transfer(self, label, size, match, timeout=3):
        """Wait for a transfer of `size` bytes that `match` accepts, among the whole transfers a
        socket heard since it was last forgotten: (what was heard before it, the transfer), both
        then forgotten; or (None, None) if none came within `timeout` seconds. For a written
        frame, whose counter and check the driver stamps, compared by its content."""
        end = time.time() + timeout
        with self.hearing:
            buf = self.heard[label]
            # by the stream's place, not the buffer's: a forgetting that landed inside a transfer
            # leaves its tail, which is no transfer and may still be on its way
            first = at = self._edge(label, size)
            while True:
                first, at = max(first, self._edge(label, size)), max(at, self._edge(label, size))
                while at + size <= self.dropped[label] + len(buf):
                    k = at - self.dropped[label]
                    t = bytes(buf[k:k + size])
                    if match(t):
                        before = bytes(buf[first - self.dropped[label]:k])
                        self._drop(label, k + size)
                        return before, t
                    at += size
                left = end - time.time()
                if left <= 0:
                    return None, None
                self.hearing.wait(left)

    def _edge(self, label, size):
        """The stream's place of the first whole transfer of `size` bytes among what is kept."""
        return self.dropped[label] + -self.dropped[label] % size

    def recv_transfers(self, label, size, count, timeout=3):
        """Up to `count` whole transfers of `size` bytes a socket heard, from the first whole
        one kept, within `timeout` seconds; they and what was before them are then forgotten."""
        deadline = time.time() + timeout
        with self.hearing:
            buf = self.heard[label]
            while True:
                k = self._edge(label, size) - self.dropped[label]
                have = max(0, len(buf) - k) // size
                left = deadline - time.time()
                if have >= count or left <= 0:
                    break
                self.hearing.wait(left)
            n = min(have, count)
            data = bytes(buf[k:k + n * size])
            self._drop(label, k + n * size if n else 0)
        return data

    def forget(self, label):
        """Forget what one socket has heard so far."""
        with self.hearing:
            self._drop(label)

    def recv(self, label, n, timeout=3):
        """Up to n bytes the SoC clocked out to a microcontroller, within `timeout` seconds."""
        deadline = time.time() + timeout
        with self.hearing:
            buf = self.heard[label]
            while len(buf) < n and self.hearing.wait(max(0.0, deadline - time.time())):
                pass
            data = bytes(buf[:n])
            self._drop(label, n)
        return data

    def take(self, label, timeout):
        """Everything heard on a socket so far, waiting up to `timeout` for the first of it."""
        with self.hearing:
            buf = self.heard[label]
            if not buf:
                self.hearing.wait_for(lambda: buf, timeout)
            data = bytes(buf)
            self._drop(label)
        return data

    def drain(self, quiet=0.1, limit=1.0):
        """Forget what the sockets have heard, once those that speak only on a change have been
        quiet for `quiet` seconds, or after `limit` seconds whatever they do."""
        end = time.time() + limit
        with self.hearing:
            while time.time() < end:
                sizes = [len(self.heard[k]) for k in SPARSE]
                self.hearing.wait_for(lambda s=sizes: s != [len(self.heard[k]) for k in SPARSE], quiet)
                if sizes == [len(self.heard[k]) for k in SPARSE]:
                    break
            for label in self.heard:
                self._drop(label)
