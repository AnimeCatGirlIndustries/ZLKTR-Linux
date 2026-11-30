# SPDX-License-Identifier: GPL-3.0-only
"""The program on the driver: a jog frame put on the bus is read by the program through its
node, its check verified and its counter decoded; a frame with a wrong check is counted by
the driver and not delivered. The mixer's link, which the timing thread reads: a frame is
read there and handed to deck-io, its reply states are written beside the counters, and
with the links bound afresh the node is lent again and read again."""
import time
from tests.e2e.emulator.lib import on_wire, reply


def run(m):
    before = m.stats()
    jog = bytearray(reply("jog-l", bytes(10) + (321).to_bytes(2, "big")))  # the jog counter, the check stamped
    driver = m.link_counters("jog-l")
    m.send("jog-l", on_wire("jog-l", bytes(jog))); time.sleep(0.7)
    after = m.stats()
    def went_up(name, by=1):
        return name in before and name in after and int(after[name]) - int(before[name]) == by
    m.check("program: a jog frame through the driver is read and its check passes",
            went_up("mcu.jog-l.frames") and went_up("jog.ok") and went_up("jog.bad_crc", 0))
    m.check("program: it decodes the jog counter", after.get("jog.period.0") == "321")
    bad = bytearray(jog); bad[21] ^= 0xFF
    m.send("jog-l", on_wire("jog-l", bytes(bad))); time.sleep(0.7)
    last = m.stats()
    counted = m.link_counters("jog-l")["bad-check"] - driver["bad-check"]
    m.check(f"program: a frame with a wrong check is counted by the driver and never reaches the program ({counted} counted)",
            counted == 1 and last.get("jog.ok") == after.get("jog.ok") and last.get("mcu.jog-l.frames") == after.get("mcu.jog-l.frames"))
    # the mixer's link: read by the timing thread, handed to deck-io. Byte 40 is no control's
    before = m.stats()
    m.send("mixer", on_wire("mixer", reply("mixer", bytes(40) + b"\x5a"))); time.sleep(0.7)
    after = m.stats()
    m.check(f"program: a mixer frame through the driver is read by the timing thread and handed to deck-io "
            f"(frames {before.get('mcu.mixer.frames')} to {after.get('mcu.mixer.frames')}, passed {before.get('mcu.mixer.passed')} to {after.get('mcu.mixer.passed')})",
            went_up("mcu.mixer.frames") and went_up("mcu.mixer.passed") and went_up("mcu.mixer.dropped", 0) and after.get("mcu.mixer.open") == "1")
    _, replies = m.ssh("cat /run/deck.replies")
    m.check("program: the mixer's reply states are written beside the counters, that frame among them",
            any(l.startswith("reply mixer ") and "5a" in l.split()[3] for l in replies.splitlines())
            and "replies mixer before " in replies)
    m.check("program: with the links bound afresh the mixer's node is lent again", m.rebind_links())
    before = m.stats()
    m.send("mixer", on_wire("mixer", reply("mixer", bytes(40) + b"\xa5"))); time.sleep(0.7)
    after = m.stats()
    m.check(f"program: and a mixer frame is read and handed on again "
            f"(frames {before.get('mcu.mixer.frames')} to {after.get('mcu.mixer.frames')})",
            went_up("mcu.mixer.frames") and went_up("mcu.mixer.passed") and went_up("mcu.mixer.dropped", 0))
