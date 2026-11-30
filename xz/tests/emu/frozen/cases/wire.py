# SPDX-License-Identifier: GPL-3.0-only
"""Wire: with the microcontrollers handed to spidev, bytes cross both ways between the guest and
each bus's socket; a ready-gated one's line idles and asserts at the right level; a polled one
answers every transfer with its reply from the first byte and never moves its line; and the
two devices sharing ECSPI4 are kept apart by their chip selects. On the way: an unbound microcontroller's node
goes, its going and coming back are device events from the kernel, and the program reopens
its nodes when the devices come back."""
import time
from tests.e2e.emulator.lib import MCUS, LABELS, POLLED, REST, reply


def run(m):
    devs = " ".join(x[1] for x in MCUS)
    _, events = m.ssh("/tmp/mcuio uevents 1500 > /tmp/uevents 2>&1 & sleep 0.4; "
                      "echo spi1.0 > /sys/bus/spi/drivers/mculink/unbind; wait; cat /tmp/uevents")
    m.check(f"driver: unbinding a microcontroller is one device event, the node's removal ({events.split()})",
            events.splitlines() == ["listening", "remove misc mcu-jog-r"])
    _, out = m.ssh("ls /dev/mcu-*")
    m.check("an unbound microcontroller's node goes and the others stay",
            "/dev/mcu-jog-r" not in out and "/dev/mcu-jog-l" in out)
    # the microcontrollers belong to mculink; take them away and give them to spidev
    m.ssh(f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/mculink/unbind 2>/dev/null; "
          "echo spidev > /sys/bus/spi/devices/$d/driver_override; echo $d > /sys/bus/spi/drivers/spidev/bind; done")
    m.drain()
    mosi = bytes(range(1, 9))
    for i, (l, spi, _, chip, line, idle) in enumerate(MCUS):
        cmd = f"/tmp/spit /dev/spidev{spi[3:]} /dev/gpiochip{chip} {line} 8"
        _, out = m.ssh(cmd)
        if l in POLLED:
            rest = "rx: " + " ".join(f"{x:02x}" for x in REST[l][:8])
            m.check(f"wire: {l}: line idle at {idle}, its reply at rest on MISO", f"ready before: {idle}" in out and rest in out)
            m.check(f"wire: {l}: MOSI reaches its socket", m.recv(l, 8) == mosi)
            frame = reply(l, bytes(0x10 * (i + 1) + k for k in range(8)))
            m.send(l, frame); time.sleep(0.3)
            _, out = m.ssh(cmd); _, again = m.ssh(cmd)
            want = "rx: " + " ".join(f"{x:02x}" for x in frame[:8])
            m.check(f"wire: {l}: a new reply comes back on MISO from its first byte on every transfer, and the line does not move",
                    want in out and want in again and f"ready before: {idle}" in out and f"ready after: {idle}" in again)
            m.check(f"wire: {l}: the same bytes sent again are not handed on a second time", m.recv(l, 1) == b"")
            continue
        m.check(f"wire: {l}: line idle at {idle}, MISO zeros", f"ready before: {idle}" in out and "rx: 00 00 00 00 00 00 00 00" in out)
        m.check(f"wire: {l}: MOSI reaches its socket", m.recv(l, 8) == mosi)
        frame = bytes(0x10 * (i + 1) + k for k in range(8))
        m.send(l, frame); time.sleep(0.3)
        _, out = m.ssh(cmd)
        want = "rx: " + " ".join(f"{x:02x}" for x in frame)
        m.check(f"wire: {l}: queued bytes assert the line, come back on MISO, line idles after",
                f"ready before: {1 - idle}" in out and want in out and f"ready after: {idle}" in out)
        m.recv(l, 8)
    # the shared bus: each of the two answers only under its own chip select
    m.rest(); time.sleep(0.3)
    m.send("panel", reply("panel", b"\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8")); time.sleep(0.3)
    m.drain()
    _, out = m.ssh("/tmp/spit /dev/spidev3.0 /dev/gpiochip0 16 6")
    m.check("wire: a transfer to power is answered by power, not by panel", "rx: " + " ".join(f"{x:02x}" for x in REST["power"][:6]) in out)
    m.check("wire: a transfer to power does not reach panel's socket", m.recv("panel", 1) == b"" and m.recv("power", 6) == mosi[:6])
    _, out = m.ssh("/tmp/spit /dev/spidev3.1 /dev/gpiochip4 16 8")
    m.check("wire: panel answers under its own select", "rx: b1 b2 b3 b4 b5 b6 b7 b8" in out)
    m.rest()
    # give them back
    m.drain()
    _, events = m.ssh(f"/tmp/mcuio uevents 2500 > /tmp/uevents 2>&1 & sleep 0.4; "
                      f"for d in {devs}; do echo $d > /sys/bus/spi/drivers/spidev/unbind; "
                      "echo > /sys/bus/spi/devices/$d/driver_override; echo $d > /sys/bus/spi/drivers/mculink/bind; done; "
                      "wait; cat /tmp/uevents")
    m.check(f"driver: binding them again is one event each, the node's arrival ({' '.join(events.split()[1:])})",
            sorted(events.splitlines()[1:]) == sorted(f"add misc mcu-{l}" for l in LABELS))
    _, out = m.ssh("ls /dev/mcu-*")
    m.check("driver: rebinding brings the five nodes back", all(f"/dev/mcu-{l}" in out for l in LABELS))
    m.check("the program has reopened its five nodes", m.wait_program_links())
