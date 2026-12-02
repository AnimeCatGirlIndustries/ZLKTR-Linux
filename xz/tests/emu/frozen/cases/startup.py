# SPDX-License-Identifier: GPL-3.0-only
"""Start-up: the tree is the XZ's, the PMIC driver binds, nothing attaches the NAND's settings
partition, the supervisor loads our modules, the program is ready on a KMS display, the
watchdog stays kicked."""
import re
import time


def run(m):
    text = m.console()
    m.check("machine model is the XZ's tree", "Machine model: Pioneer DJ XDJ-XZ" in text)
    m.check("pfuze100 driver finds the PF0100", "pfuze100 found" in text)
    # The utility kernel can take a core offline (kexec's dependency brings CPU hotplug); a run with
    # one offline is not a check of the deck.
    _, online = m.ssh("cat /sys/devices/system/cpu/online")
    m.check(f"all four cores are online ({online.strip()})", online.strip() == "0-3")
    # GPIO7_PSR, bit 13: the PMIC's active-low interrupt must be deasserted.
    # The stock driver enables a level IRQ here; a floating low causes a storm.
    pin = m.qmp.cmd("human-monitor-command", **{"command-line": "xp /1wx 0x020b4008"})
    value = re.search(r":\s+0x([0-9a-fA-F]+)", pin)
    m.check("PMIC INT_B idles high on GPIO7_IO13", value is not None and bool(int(value[1], 16) & (1 << 13)))
    _, disk = m.ssh("test -e /dev/vda && echo disk || echo no-disk")
    m.check("nothing was partitioned or formatted, and the machine has no disk",
            "supervisor: partitioned" not in text and "supervisor: formatted" not in text and disk.strip() == "no-disk")
    # changed in the copy for the kernel of 2026-11-30: a tree whose line names ubi.mtd= attaches
    # that partition at boot (the utility image does since 5a9f3a9d), one that does not, none
    _, line = m.ssh("cat /proc/cmdline")
    want = "1" if "ubi.mtd=" in line else "0"
    _, ubi = m.ssh("ls -d /sys/class/ubi/ubi[0-9]* 2>/dev/null | grep -c ubi")
    m.check(f"UBI devices attached as the command line names them ({ubi.strip()} attached, {want} named)", ubi.strip() == want)
    m.check("program ready with a KMS display", "deck: ready" in text and "kms display" in text)
    _, bound = m.ssh("ls /sys/bus/spi/drivers/mculink | grep -c '^spi'")
    m.check(f"the link driver, built into the kernel, is bound to the five microcontrollers ({bound.strip()})", bound.strip() == "5")
    m.check("the heartbeat keeps the watchdog kicked", "heartbeat stalled" not in m.console())
    # a shell on the serial console (the dev plan's), for a machine off the network
    _, on_console = m.ssh('for p in /proc/[0-9]*; do [ "$(readlink $p/fd/0 2>/dev/null)" = /dev/ttymxc0 ] && cat $p/comm; done')
    m.check(f"a shell waits on the serial console ({' '.join(on_console.split()) or 'nothing'})", "sh" in on_console.split())
    # the network: the DHCP address and, beside it, a link-local one (zcip takes a few seconds
    # to probe for a conflict), and the route Link's multicast needs
    deadline, addrs = time.time() + 20, ""
    while time.time() < deadline:
        _, addrs = m.ssh("ip -4 -o addr show dev eth0")
        if re.search(r"inet 169\.254\.\d+\.\d+/16 .*scope link", addrs):
            break
        time.sleep(1)
    _, routes = m.ssh("ip -4 route show dev eth0")
    m.check(f"eth0 has its DHCP address and a link-local one beside it ({' '.join(re.findall(r'inet (\S+)', addrs))})",
            re.search(r"inet 169\.254\.\d+\.\d+/16 .*scope link", addrs) is not None and re.search(r"inet \S+ .*scope global", addrs) is not None)
    # the loopback interface is up, and a datagram to 127.0.0.1 arrives
    _, lo = m.ssh("ip -o link show dev lo")
    _, echoed = m.ssh("(nc -u -l -p 5005 > /tmp/lo.out &) ; sleep 0.3; echo lo-ok | nc -u -w1 127.0.0.1 5005; sleep 0.3; cat /tmp/lo.out; pkill -f 'nc -u -l -p 5005'")
    m.check(f"lo is up and a datagram to 127.0.0.1 arrives ({'UP' if ',UP' in lo else 'down'}, {echoed.strip() or 'nothing'})",
            ",UP" in lo and echoed.strip() == "lo-ok")
    m.check(f"eth0 carries a route for IPv4 multicast ({'yes' if '224.0.0.0/4' in routes else 'no'})", "224.0.0.0/4" in routes)
    # the audio interrupt: on the audio core with its thread at FIFO 85, or, on a machine
    # without it, the supervisor's one line saying so
    _, line = m.ssh("grep ' 20ec000.dma-controller$' /proc/interrupts")
    number = line.split(":")[0].strip()
    if number.isdigit():
        _, placed = m.ssh(f"cat /proc/irq/{number}/smp_affinity_list; for t in /proc/[0-9]*; do read c < $t/comm 2>/dev/null; "
                          f"[ \"$c\" = irq/{number}-20ec000.dma-controller ] && cut -d' ' -f40,41 $t/stat; done")
        m.check(f"the audio interrupt {number} is on the audio core, its thread at FIFO 85 (affinity, then priority and class: {placed.split()})",
                placed.split() == ["3", "85", "1"])
    else:
        m.check("the machine has no audio interrupt and the supervisor says so, moving nothing",
                "the audio interrupt 20ec000.dma-controller is not in /proc/interrupts" in m.console())
    # the audio core (3, isolated on the command line) runs the deck threads and nothing else
    # of the program: every other thread of it is allowed only cores without it
    _, tasks = m.ssh('for p in /proc/[0-9]*; do read c < $p/comm 2>/dev/null; [ "$c" = deck ] && '
                     'for t in $p/task/*; do echo "$(cat $t/comm) $(awk \'/^Cpus_allowed_list/ {print $2}\' $t/status)"; done; done')
    cores = dict(line.split(maxsplit=1) for line in tasks.splitlines() if " " in line)
    decks = {n: c for n, c in cores.items() if n.startswith("deck-") and n[5:].isdigit()}
    others = {n: c for n, c in cores.items() if n not in decks}
    m.check(f"the deck threads alone are on the audio core ({' '.join(f'{n}:{c}' for n, c in sorted(cores.items()))})",
            len(decks) == 2 and all(c == "3" for c in decks.values()) and others and all("3" not in c for c in others.values()))
    # PID 1 sleeps between its turns: over 5 s it uses a few ticks of CPU, not a core
    _, ticks = m.ssh("a=$(cut -d' ' -f14,15 /proc/1/stat); sleep 5; b=$(cut -d' ' -f14,15 /proc/1/stat); "
                     "echo $a $b | awk '{print ($3 + $4) - ($1 + $2)}'")
    used = int(ticks) if ticks.strip().isdigit() else -1
    m.check(f"the supervisor sleeps between turns ({used} ticks of CPU in 5 s, at 100 a second)", 0 <= used <= 25)
    m.check("the supervisor's loop waits on its descriptors: child exits and the power switch's key in its ring",
            "supervisor: the loop wakes on child exits and the power switch's key" in m.console())
