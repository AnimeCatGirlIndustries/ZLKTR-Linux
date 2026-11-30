# SPDX-License-Identifier: GPL-3.0-only
"""The power switch, from the power controller's reply to the supply going. The driver reads
it and shows it as a level; switched off, it is one press of the power key on the driver's
input device, and while nothing acts on it the machine keeps its supply. The supervisor, when
it reads the level off, tells the program to stop, waits for its exit, syncs, unmounts and
asks the kernel to power off; the driver then sends the last frame and the power controller
removes the supply. Switched on again, the machine starts from cold."""
import time
from tests.e2e.emulator.lib import power_frame, power_reply

SWITCH = "/sys/class/misc/mcu-power/switch"
# a key event on this kernel: 8 bytes of time, then type, code (16 bits each) and value (32)
EVENT = 16
EV_KEY, KEY_POWER = 1, 116
OFF_TIMEOUT_S = 25
BOOT_TIMEOUT_S = 240
TOLD = "the power switch is off: the program is told to stop"
ASKED = "stopped: the kernel is asked to power off"


def last_frames(m):
    return m.qmp.cmd("qom-get", path="/machine/mcu-power", property="last-frames")


def run(m):
    _, level = m.ssh(f"cat {SWITCH}")
    m.check(f"power switch: on at rest ({level})", level == "on")
    _, node = m.ssh("for d in /sys/class/input/event*; do grep -q 'xdj-xz power switch' $d/device/name && echo /dev/input/${d##*/}; done")
    m.check(f"power switch: the driver has an input device for it ({node})", node.startswith("/dev/input/event"))
    # the driver alone first: the supervisor is shown a level that stays on
    m.ssh(f"echo on > /tmp/switch-on; mount -o bind /tmp/switch-on {SWITCH}")
    m.ssh(f"dd if={node} of=/tmp/power-key bs={EVENT} count=4 2>/dev/null < /dev/null &")
    time.sleep(0.3)
    sent = last_frames(m)
    seen = m.console().count("the power switch is off\n")
    m.send("power", power_reply(switch_on=False))    # the reply at rest with the switch off
    time.sleep(1.0)
    _, key = m.ssh("od -An -v -tu1 /tmp/power-key")
    b = [int(x) for x in key.split()]
    events = [(b[i + 8] | b[i + 9] << 8, b[i + 10] | b[i + 11] << 8, b[i + 12]) for i in range(0, len(b) - EVENT + 1, EVENT)]
    m.check(f"power switch: switched off, the driver says so once and the power key is pressed and released once ({events})",
            m.console().count("the power switch is off\n") == seen + 1
            and [e for e in events if e[0] == EV_KEY] == [(EV_KEY, KEY_POWER, 1), (EV_KEY, KEY_POWER, 0)])
    time.sleep(2.0)
    rc, _ = m.ssh("true")
    m.check("power switch: while nothing acts on it the machine keeps its supply, and no last frame has gone",
            rc == 0 and last_frames(m) == sent and TOLD not in m.console())
    # the supervisor reads the level: the stop order, the last frame, and the supply goes
    boots = m.boots()
    before = len(m.console())
    m.drain()
    m.ssh(f"umount {SWITCH}")
    deadline = time.time() + OFF_TIMEOUT_S
    status = ""
    while time.time() < deadline and status != "shutdown":
        time.sleep(0.5)
        status = m.qmp.cmd("query-status").get("status", "")
    text = m.console()[before:]
    order = [text.find(x) for x in (TOLD, ASKED)]
    m.check(f"power switch: the supervisor tells the program to stop, then asks for the power-off (in the console at {order})",
            -1 not in order and order == sorted(order))
    m.check("power switch: the program exited by itself, inside its time, and nothing was started again",
            "did not exit in time" not in text and "restart in" not in text and "deck: ready" not in text)
    # the driver's own line about the last frame may not reach the console before the supply goes:
    # the power controller's count of last frames is the evidence
    m.check(f"power switch: the driver sent the last frame and the power controller removed the supply "
            f"(machine {status}, {last_frames(m) - sent} last frames)",
            status == "shutdown" and last_frames(m) > sent and "the supply is still on" not in text)
    # the outputs went down once the decks had ended, the program's last call on the power
    # controller (cases/outputs.py); the driver's last frame follows at the power-off
    sent_frames = m.take("power", 1)
    down = power_frame("wound_down")
    m.check("power switch: the program took the outputs down before the supply went",
            sent_frames[:len(down)] == down)
    # switched on again: a cold start
    m.rest()
    m.qmp.cmd("system_reset")
    m.qmp.cmd("cont")
    up = m.wait_boot(boots, time.time() + BOOT_TIMEOUT_S)
    if up:
        m.install_tools()
    _, level = m.ssh(f"cat {SWITCH}") if up else (1, "")
    m.check(f"power switch: switched on again the machine starts from cold and reads the switch on ({level})", up and level == "on")
