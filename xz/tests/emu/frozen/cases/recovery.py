# SPDX-License-Identifier: GPL-3.0-only
"""The recovery kernel and root, booted on their own machine after the deck's cases (check.py):
the machine starts on the recovery tree's own command line with no word from anywhere else;
the supervisor runs the recovery plan, SSH and DHCP and no deck program; the power controller's
node is there and the panel's are not; the supervisor holds the watchdog open; the kernel keeps
the console in the tree's ramoops region; a panic resets in 10 s."""


def run(m):
    _, line = m.ssh("cat /proc/cmdline")
    m.check(f"recovery: the command line is the tree's own ({line})",
            line == "console=ttymxc0,115200 earlycon loglevel=7 recovery emu rdinit=/init")
    _, procs = m.ssh("for p in /proc/[0-9]*; do cat $p/comm 2>/dev/null; done")
    names = procs.split()
    m.check(f"recovery: the supervisor runs SSH and DHCP and no deck program ({sorted(set(names) & {'dropbear', 'udhcpc', 'deck', 'supervisor', 'init'})})",
            "dropbear" in names and "udhcpc" in names and "deck" not in names)
    _, nodes = m.ssh("ls /dev/mcu-* 2>/dev/null")
    m.check(f"recovery: the power controller's node is there and no other link's ({nodes.split()})", nodes.split() == ["/dev/mcu-power"])
    _, held = m.ssh("ls -l /proc/1/fd 2>/dev/null | grep -c /dev/watchdog")
    m.check(f"recovery: the supervisor holds /dev/watchdog open ({held})", held.strip() == "1")
    # the recovery kernel has io_uring like every kernel of ours: the supervisor's loop waits
    # in its ring, and no start ends at the diagnostic for want of it
    text = m.console()
    m.check("recovery: the supervisor's loop waits in its ring on child exits and the power switch's key",
            "supervisor: the loop wakes on child exits and the power switch's key" in text and "this kernel is not one of ours" not in text)
    # and a shell waits on its serial console, for a machine that is off the network
    _, on_console = m.ssh('for p in /proc/[0-9]*; do [ "$(readlink $p/fd/0 2>/dev/null)" = /dev/ttymxc0 ] && cat $p/comm; done')
    m.check(f"recovery: a shell waits on the serial console ({' '.join(on_console.split()) or 'nothing'})", "sh" in on_console.split())
    _, pstore = m.ssh("dmesg | grep -c 'ramoops: using' ; ls -d /sys/fs/pstore 2>/dev/null")
    m.check(f"recovery: the kernel keeps its console in the tree's ramoops region ({pstore.split()})",
            pstore.split()[:1] != ["0"] and "/sys/fs/pstore" in pstore)
    _, panic = m.ssh("cat /proc/sys/kernel/panic /proc/sys/kernel/panic_on_oops")
    m.check(f"recovery: a panic or an oops resets in 10 s ({panic.split()})", panic.split() == ["10", "1"])
