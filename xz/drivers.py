#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Does every device a tree enables have a driver in a kernel image?

    python3 xz/drivers.py <tree.dtb> <Image> [<modules dir>]           a line per finding
    python3 xz/drivers.py --check <tree.dtb> <Image> [<modules dir>]   the same, failing on any
    python3 xz/drivers.py --json <tree.dtb> <Image> [<modules dir>]    drivers.json, as xz/build.sh writes it

A node counts as a device when it is enabled (no `status`, or "okay") and has a
`compatible`. It has a driver when one of its compatible strings is in the uncompressed
kernel image, or in one of the modules built beside it, as a whole string: that is how a
driver's match table, an early-init table (clocks, timers, interrupt controllers) or a
string the core matches on is stored. The image is the kernel without the tree, so a
tree's own strings are not in it.

This proves less than a boot: a driver that is present can still fail to bind. It is for
the release kernel, which nothing can boot before the unit; the emulator check's `bound`
case does the same on a running utility kernel.

What is enabled and has no driver must be in NO_DRIVER below, with why. An entry there
that is no longer needed is also a failure, so the table stays true.
"""
import json, os, re, struct, sys

# Enabled in the deck's tree, no driver in the release kernel, and that is right: the first
# compatible of the node, and the reason.
NO_DRIVER = {
    "arm,cortex-a9": "a CPU: brought up by the architecture code, not by a driver",
    "arm,cortex-a9-pmu": "performance counters: neither image has perf events",
    "fsl,imx-capture-subsystem": "the SoC's camera capture: the deck has no camera",
    "video-mux": "camera input multiplexers: no camera",
    "mmio-mux": "the multiplexer control those use: no camera",
    "fsl,imx6q-vpu": "the SoC's video codec: the deck plays no video",
    "fsl,imx6q-vdoa": "the video codec's de-interlacer: no video",
    "fsl,sec-v4.0": "the SoC's cryptographic accelerator: nothing of ours uses it",
    "fsl,sec-v4.0-job-ring": "the accelerator's job rings: unused with it",
    "fsl,imx6q-snvs-lpgpr": "a general-purpose register that survives power-off: nothing of ours stores anything there",
    "fsl,sec-v4.0-mon-rtc-lp": "the SNVS clock: on the unit it starts at 1970 after power-off, so the board does not keep it running and a driver for it sets nothing useful",
    "fsl,imx53-asrc": "the sample-rate converter: the sound card is two SSI links straight to the DSP",
}


def nodes(dtb):
    """Every node of a flattened tree as (path, {property: bytes})."""
    magic, _, off_struct, off_strings = struct.unpack(">4I", dtb[:16])
    if magic != 0xD00DFEED:
        raise SystemExit("not a device tree blob")
    pos, path, props, out = off_struct, [], [], []
    while True:
        (tag,) = struct.unpack(">I", dtb[pos:pos + 4])
        pos += 4
        if tag == 1:        # begin node
            end = dtb.index(b"\0", pos)
            path.append(dtb[pos:end].decode())
            props.append({})
            pos = (end + 4) & ~3
        elif tag == 2:      # end node
            out.append(("/".join(path) or "/", props.pop()))
            path.pop()
        elif tag == 3:      # property
            length, name = struct.unpack(">2I", dtb[pos:pos + 8])
            end = dtb.index(b"\0", off_strings + name)
            props[-1][dtb[off_strings + name:end].decode()] = dtb[pos + 8:pos + 8 + length]
            pos = (pos + 8 + length + 3) & ~3
        elif tag == 9:      # end
            return out
        elif tag != 4:      # nop
            raise SystemExit(f"unexpected tag {tag} in the tree")


def devices(dtb):
    """Enabled nodes with a compatible: (path, [compatible, ...]). A node under a disabled
    node is disabled too."""
    all_nodes = nodes(dtb)
    off = sorted(p for p, pr in all_nodes if pr.get("status", b"okay\0").rstrip(b"\0") not in (b"okay", b"ok"))
    out = []
    for path, pr in all_nodes:
        if "compatible" not in pr or any(path == o or path.startswith(o + "/") for o in off):
            continue
        out.append((path, [c.decode() for c in pr["compatible"].rstrip(b"\0").split(b"\0")]))
    return sorted(out)


def in_image(image, compatible):
    return re.search(rb"(?:\0|^)" + re.escape(compatible.encode()) + rb"\0", image) is not None


def audit(dtb, image):
    """(without, stale): devices whose compatibles are all absent from the image and not in
    NO_DRIVER; and NO_DRIVER entries that name nothing enabled, or something that has a driver."""
    without, seen = [], set()
    for path, compatibles in devices(dtb):
        if any(in_image(image, c) for c in compatibles):
            continue
        seen.add(compatibles[0])
        if compatibles[0] not in NO_DRIVER:
            without.append((path, compatibles))
    return without, sorted(set(NO_DRIVER) - seen)


USAGE = "usage: drivers.py [--check | --json] <tree.dtb> <Image> [<modules dir>]"


def main():
    options = [a for a in sys.argv[1:] if a.startswith("-")]
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if any(o not in ("--check", "--json") for o in options) or len(options) > 1 or len(args) not in (2, 3):
        print(USAGE)
        return 0 if options == ["--help"] else 2
    with open(args[0], "rb") as f:
        dtb = f.read()
    with open(args[1], "rb") as f:
        image = f.read()
    # our own drivers built as modules beside the image, in the same variant's build
    if len(args) == 3 and os.path.isdir(args[2]):
        for name in sorted(os.listdir(args[2])):
            if name.endswith(".ko"):
                with open(os.path.join(args[2], name), "rb") as f:
                    image += b"\0" + f.read()
    without, stale = audit(dtb, image)
    count = len(devices(dtb))
    if options == ["--json"]:
        json.dump({"enabled": count, "with_driver_or_listed": count - len(without),
                   "without": [{"path": p, "compatible": c} for p, c in without], "stale": stale,
                   "no_driver": NO_DRIVER}, sys.stdout, indent=1, sort_keys=True)
        print()
        return 0
    for path, compatibles in without:
        print(f"no driver: {path}  ({', '.join(compatibles)})")
    for c in stale:
        print(f"listed in NO_DRIVER and not needed there: {c}")
    print(f"{count} enabled devices, {count - len(without)} with a driver or listed, {len(without)} without, {len(stale)} stale entries")
    return 1 if options == ["--check"] and (without or stale) else 0


if __name__ == "__main__":
    sys.exit(main())
