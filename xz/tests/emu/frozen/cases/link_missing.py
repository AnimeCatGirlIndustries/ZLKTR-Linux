# SPDX-License-Identifier: GPL-3.0-only
"""A microcontroller node that is not there when the program starts: the program starts and is
ready without it, says so, and opens the node when the kernel adds it, by the call that opens
it at start (docs/components/deck/spec/input.md, the one way to open a node)."""
import time
from tests.e2e.emulator.lib import MCUS

LABEL = "jog-r"
SPI = next(m[1] for m in MCUS if m[0] == LABEL)
NODE = f"/dev/mcu-{LABEL}"


def run(m):
    console = m.console()
    ready = console.count("deck: ready")
    seen = len(console)
    # the node goes just before the program is stopped, so the start the supervisor makes next
    # finds it missing; the restart returns once the program is ready, not waiting for a link
    # that is meant to be missing
    m._restart_program([], before=f"echo {SPI} > /sys/bus/spi/drivers/mculink/unbind; ", links=False)
    started = m.console()[seen:]
    m.check(f"link_missing: with {NODE} not there the program starts and is ready", started.count("deck: ready") >= 1)
    m.check(f"link_missing: it says the node does not open and is opened when it is added",
            f"mcu: {NODE} does not open: NoMcu" in started)
    s = m.stats()
    m.check(f"link_missing: it runs without that link and with the others ({LABEL} open {s.get(f'mcu.{LABEL}.open')})",
            s.get(f"mcu.{LABEL}.open") == "0" and all(s.get(f"mcu.{x[0]}.open") == "1" for x in MCUS if x[0] != LABEL))
    seen = len(m.console())
    m.ssh(f"echo {SPI} > /sys/bus/spi/drivers/mculink/bind")
    deadline = time.time() + 10
    while time.time() < deadline and f"mcu: {NODE} is back" not in m.console()[seen:]:
        time.sleep(0.3)
    m.check(f"link_missing: when the node is added the program opens it ({NODE} is back)", f"mcu: {NODE} is back" in m.console()[seen:])
    m.check("link_missing: the program then has all five links open", m.wait_program_links(20))
    m.check("link_missing: the program was not restarted for it", m.console().count("deck: ready") == ready + 1)
