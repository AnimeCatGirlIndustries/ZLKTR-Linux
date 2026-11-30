# SPDX-License-Identifier: GPL-3.0-only
"""NAND DMA engine: the kernel's mxs-dma driver is bound to the machine's APBH model
(emulator/machine/apbh.c) and the model refused nothing the driver did. The chains that run
on it are the `nand` case's."""

COUNTERS = ("no-register", "read-only", "no-device", "sense", "chain-too-long", "bus-error", "terminated")


def run(m):
    _, driver = m.ssh("basename $(readlink /sys/bus/platform/devices/110000.dma-controller/driver)")
    m.check(f"dma: the DMA engine's node is bound to its driver ({driver})", driver == "mxs-dma")
    counts = {n: m.qmp.cmd("qom-get", path="/machine/apbh", property="count-" + n) for n in COUNTERS}
    refused = {n: v for n, v in counts.items() if v}
    m.check(f"dma: the model refused nothing the driver did{'' if not refused else ' ' + str(refused)}", not refused)
