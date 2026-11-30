# SPDX-License-Identifier: GPL-3.0-only
"""Ableton Link in the program, on one machine (docs/components/deck/spec/timing.md, Link):
the SDK's two threads are made by the timing thread's setup, so they are on its core in the
scheduler's default class while the timing thread itself is raised to its own; with Link off
(the image's configuration) no socket of the SDK's is open; with the system's configuration
turning it on, the program says so, the SDK listens on its discovery port, the session has
no peers, and the SDK's clock has not moved against the host's.

One machine has no peer to find: a session between two machines, and with a peer that is
not ours, are the `deck.timing-link` task's."""
import re, time
from cases.midi_clock import wait

CONF = "/etc/deck.conf"
SETTING = "timing.link = on"
TIMING_CORE = "2"
# the SDK's discovery: one IPv4 multicast group, on this UDP port (third_party/link,
# include/ableton/discovery/IpInterface.hpp)
DISCOVERY_PORT = 20808


def threads(m):
    """Each of the program's threads by name: its allowed cores, real-time priority and
    class. The fields of /proc/<pid>/stat are counted after the name's closing bracket,
    since a name may hold a space ("Link Main"): priority and class are the 38th and 39th
    after it (the 40th and 41st of the line)."""
    _, out = m.ssh('for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && '
                   'for t in $p/task/*; do echo "$(cat $t/comm)|$(awk \'/^Cpus_allowed_list/ {print $2}\' $t/status) $(sed "s/.*) //" $t/stat | cut -d" " -f38,39)"; done; done')
    found = {}
    for line in out.splitlines():
        name, _, rest = line.partition("|")
        found[name] = rest.split()
    return found


def listening(m):
    """Whether a UDP socket is bound to the SDK's discovery port (/proc/net/udp, the port in
    hexadecimal after the local address)."""
    _, out = m.ssh("cat /proc/net/udp")
    return any(line.split()[1].endswith(f":{DISCOVERY_PORT:04X}") for line in out.splitlines()[1:] if len(line.split()) > 1)


def run(m):
    made = re.findall(r"timing: the Link SDK's instance made in (\d+) us", m.console().rpartition("Booting Linux")[2])
    # the thread's start limit is 5 s; the instance is a small part of it
    m.check(f"abl_link: the SDK's instance is made in the timing thread's setup, in a small part of its start limit ({made[-1] if made else 'no line'} us)",
            bool(made) and int(made[-1]) < 500_000)
    found = threads(m)
    sdk = {name: found.get(name) for name in ("Link Main", "Link Dispatcher")}
    # priority 0 and class 0: the scheduler's default
    m.check(f"abl_link: the SDK's two threads are on the timing thread's core in the default class, the timing thread raised to its own ({sdk}, deck-timing {found.get('deck-timing')})",
            all(v == [TIMING_CORE, "0", "0"] for v in sdk.values()) and found.get("deck-timing") == [TIMING_CORE, "70", "1"])
    b = m.stats()
    m.check(f"abl_link: with Link off no socket of the SDK's is open (on {b.get('timing.link_on')}, listening {listening(m)})",
            b.get("timing.link_on") == "0" and not listening(m))

    _, before = m.ssh(f"cat {CONF}")
    before = before.rstrip("\n") + "\n"
    try:
        with open(m.path("deck.conf.system"), "w") as f:
            f.write(before + SETTING + "\n")
        with open(m.path("deck.conf.system"), "rb") as f:
            m.ssh(f"cat > {CONF}", stdin=f)
        since = len(m.console())
        started = m._restart_program([])
        m.check(f"abl_link: the program starts again on a system configuration with `{SETTING}`, and says it set one setting",
                started and wait(m, since, "config: the system's configuration: 1 settings set"))
        deadline = time.time() + 10
        b = m.stats()
        while (b.get("timing.link_on") != "1" or not listening(m)) and time.time() < deadline:
            time.sleep(1)
            b = m.stats()
        m.check(f"abl_link: Link is on and the SDK listens on its discovery port {DISCOVERY_PORT} (on {b.get('timing.link_on')}, listening {listening(m)})",
                b.get("timing.link_on") == "1" and listening(m))
        time.sleep(2)
        b = m.stats()
        m.check(f"abl_link: alone, the session has no peers and the SDK's clock has not moved against the host's "
                f"({b.get('timing.link_peers')} peers, {b.get('timing.link_clock_slip_us')} us)",
                b.get("timing.link_peers") == "0" and b.get("timing.link_clock_slip_us") == "0")
    finally:
        with open(m.path("deck.conf.system"), "w") as f:
            f.write(before)
        with open(m.path("deck.conf.system"), "rb") as f:
            m.ssh(f"cat > {CONF}", stdin=f)
        m.check("abl_link: the program is back on the image's own system configuration", m._restart_program([]))
