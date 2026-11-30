# SPDX-License-Identifier: GPL-3.0-only
"""Identity: the supervisor reads the machine's Ethernet address and serial number from the
U-Boot environment in the NAND chip's `env` partition, through the kernel's own drivers,
gives the address to the network interface and publishes both in /run/deck.identity. What
it does when there is none is asserted after the power cut of
the `nand_faults` case, which takes the environment away first.
docs/components/supervisor/spec/README.md#identity."""
from images.nand import nandimg


def run(m):
    want = nandimg.IDENTITY
    _, record = m.ssh("cat /run/deck.identity")
    m.check(f"identity: the record holds the address and the serial number the image's environment has ({record.splitlines()})",
            record.splitlines() == [f"mac {want['ethaddr']}", f"serial {want['serial_num']}"])
    _, address = m.ssh("cat /sys/class/net/eth0/address")
    m.check(f"identity: the network interface has that address ({address})", address == want["ethaddr"])
    _, env = m.ssh("grep -c '\"env\"' /proc/mtd; cat /sys/class/mtd/mtd2/name")
    m.check(f"identity: it was read from the env partition ({env.split()})", env.split() == ["1", "env"])
    m.check("identity: the address was set before the interface came up",
            "identity: eth0 has the unit's address" in m.console())
