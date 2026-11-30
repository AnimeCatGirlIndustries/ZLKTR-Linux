# SPDX-License-Identifier: GPL-3.0-only
"""MIDI clock out to a device on a USB-A port (docs/components/deck/spec/timing.md, MIDI
ports; MIDI clock): with the system's configuration saying the first USB-A port follows
the global clock, a class-compliant MIDI device plugged into the port is opened by
`deck-io` and lent to the timing thread, which writes it the global clock's ticks, 24 a
beat; what arrives at the device is those ticks and nothing else, as many as the thread
counts; pulled, the port is given up and nothing is written.

The device is the emulator project's (`xdj-xz-usb-midi`): what the deck writes it comes
out of a socket in the run directory. How many ticks arrive is held to the thread's own
count and to the global clock's tempo by the guest's clock; when each arrives is not: the
emulator's timings say nothing."""
import socket, time

CONF = "/etc/deck.conf"
SETTING = "timing.midi_out.usb_a_0 = global"
CLOCK = 0xF8
TICKS_A_BEAT = 24
SECONDS = 4


def wait(m, since, text, seconds=20):
    deadline = time.time() + seconds
    while time.time() < deadline and text not in m.console()[since:]:
        time.sleep(0.25)
    return text in m.console()[since:]


def run(m):
    # the system's configuration names the port's clock; the program reads it at its start
    _, before = m.ssh(f"cat {CONF}")
    before = before.rstrip("\n") + "\n"
    with open(m.path("deck.conf.system"), "w") as f:
        f.write(before + SETTING + "\n")
    with open(m.path("deck.conf.system"), "rb") as f:
        m.ssh(f"cat > {CONF}", stdin=f)
    since = len(m.console())
    started = m._restart_program([])
    m.check(f"midi_clock: the program starts again on a system configuration with `{SETTING}`, and says it set one setting",
            started and "config: the system's configuration: 1 settings set" in m.console()[since:])
    path = m.path("midi.sock")
    try:
        since = len(m.console())
        m.qmp.cmd("chardev-add", id="midi-wire", backend={"type": "socket", "data": {"addr": {"type": "unix", "data": {"path": path}}, "server": True, "wait": False}})
        m.qmp.cmd("device_add", driver="xdj-xz-usb-midi", bus="usb-bus.1", chardev="midi-wire", id="midi-device")
        m.check("midi_clock: a MIDI device plugged into the USB-A port is opened as a MIDI port", wait(m, since, "a MIDI port"))
        wire = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        wire.connect(path)
        wire.settimeout(0.2)
        time.sleep(1)

        def read_for(seconds):
            """What comes out of the wire in this long, by this host's clock: the read ends
            by the clock, since a MIDI clock is never quiet."""
            got, end = b"", time.time() + seconds
            while time.time() < end:
                try:
                    part = wire.recv(4096)
                except socket.timeout:
                    continue
                if not part:
                    break
                got += part
            return got

        read_for(1)
        # what the deck writes while its counters are being read waits in the wire and is
        # read with the rest, so the wire's time starts here, before that reading
        began = time.time()
        a = m.stats()
        got = read_for(SECONDS)
        heard = time.time() - began
        b = m.stats()
        ticks = int(b.get("timing.midi_out_ticks", 0)) - int(a.get("timing.midi_out_ticks", 0))
        seconds = float(b["uptime"]) - float(a["uptime"])
        tempo = int(b.get("timing.tempo_ubpm", 0)) / 1e6
        want = tempo / 60 * TICKS_A_BEAT
        m.check(f"midi_clock: the port is lent to the timing thread ({b.get('timing.midi_ports')} port held)", b.get("timing.midi_ports") == "1")
        # a loaded host stretches the thread's waits: ticks it comes to late are passed over,
        # never made up, so fewer than the tempo's is the emulator's and more is a defect
        pace = ticks / seconds if seconds > 0 else 0
        m.check(f"midi_clock: the thread writes the global clock's ticks, {TICKS_A_BEAT} a beat: {ticks} in {seconds:.1f} s of the guest's time, {pace:.1f} a second at {tempo:.0f} beats a minute "
                f"({want:.0f} a second wanted; {b.get('timing.midi_out_skipped')} passed over, the worst written {b.get('timing.midi_out_late_us_max')} us late)",
                0.5 * want <= pace <= 1.05 * want)
        clocks = got.count(bytes([CLOCK]))
        arriving = clocks / heard if heard > 0 else 0
        m.check(f"midi_clock: what arrives at the device is clock ticks and nothing else ({len(got)} bytes in {heard:.1f} s, {clocks} of them ticks), at the pace the thread writes them "
                f"({arriving:.1f} a second against {pace:.1f})", len(got) > 0 and clocks == len(got) and 0.6 * pace <= arriving <= 1.4 * pace)

        since = len(m.console())
        wire.close()
        m.qmp.cmd("device_del", id="midi-device")
        gone = wait(m, since, "has gone")
        time.sleep(1)
        after = m.stats()
        m.check(f"midi_clock: pulled, the device is told gone and the port given up ({after.get('timing.midi_ports')} ports held)",
                gone and after.get("timing.midi_ports") == "0")
    finally:
        # whatever of the device and its wire is still there goes: a case leaves the port free
        for command, name in (("device_del", "midi-device"), ("chardev-remove", "midi-wire")):
            try:
                m.qmp.cmd(command, id=name)
                time.sleep(0.5)
            except RuntimeError:
                pass
        with open(m.path("deck.conf.system"), "w") as f:
            f.write(before)
        with open(m.path("deck.conf.system"), "rb") as f:
            m.ssh(f"cat > {CONF}", stdin=f)
        m.check("midi_clock: the program is back on the image's own system configuration", m._restart_program([]))
