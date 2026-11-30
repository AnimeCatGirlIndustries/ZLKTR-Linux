# SPDX-License-Identifier: GPL-3.0-only
"""The network probe (docs/components/deck/spec/timing.md, The network probe): on the
utility image `net-probe --recv` on a core at a real-time class, joined to an IPv4
multicast group on the board's interface, takes every datagram a `--send` on the same
machine sends the group, each with the kernel's stamp, from one sender; and bad arguments
are a usage error.

The group is how one machine sends to itself by its own Ethernet interface: what is sent
leaves by the board's interface and comes back by it, which the loopback interface would
not show. A datagram from another machine is the two-machine wire's and the unit's.

What it measures, the time from the kernel's stack to the waiting thread, is printed and
not judged here: the emulator's timings say nothing. The unit's are the timing spec's."""
import re

PORT = 50123
COUNT = 200
INTERVAL_MS = 10
SECONDS = 5
# an administratively scoped group nothing else uses, for the multicast run
GROUP = "239.255.76.67"
CORE, PRIORITY = 1, 30

LINE = re.compile(r"recv, port (\d+) cpu (\d+) fifo (\d+) pinned (\d) class (\d): (\d+) datagrams from (\d+) senders in (\d+) ms; "
                  r"stack to thread: median (\d+) us, p99 (\d+) us, worst (\d+) us; .*; no stamp (\d+)")


def exchange(m, recv, to):
    """A receiver started, then a sender; the receiver's line and the sender's."""
    _, out = m.ssh(f"net-probe {recv} --cpu={CORE} --fifo={PRIORITY} > /tmp/net-recv.txt & sleep 1; "
                   f"net-probe --send={to}:{PORT},{COUNT},{INTERVAL_MS}; wait; cat /tmp/net-recv.txt; rm -f /tmp/net-recv.txt")
    got = LINE.search(out)
    sent = re.search(r"send, .*: (\d+) sent, (\d+) refused", out)
    return (tuple(int(x) for x in got.groups()) if got else None), (tuple(int(x) for x in sent.groups()) if sent else None), out.strip()


def run(m):
    line, sent, out = exchange(m, f"--recv={PORT},{SECONDS},{GROUP}", GROUP)
    ok = line is not None and sent == (COUNT, 0)
    if ok:
        port, cpu, fifo, pinned, classed, datagrams, senders, _, median, p99, worst, unstamped = line
        ok = (port, cpu, fifo, pinned, classed) == (PORT, CORE, PRIORITY, 1, 1) and datagrams == COUNT and senders == 1 and unstamped == 0
    m.check(f"net-probe: on core {CORE} at FIFO {PRIORITY}, joined to the group {GROUP} on the board's interface, it takes every one of {COUNT} "
            f"datagrams sent the group, each with the kernel's stamp, from one sender ({' | '.join(out.splitlines()[-2:]) if out else 'no line'})", ok)

    status, _ = m.ssh("net-probe --recv=0,5")
    m.check(f"net-probe: a port of 0 is a usage error (exit status {status})", status == 2)
