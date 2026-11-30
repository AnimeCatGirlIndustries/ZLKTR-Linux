# The kernel project: what moved out of xzii

The record of the cut, as it was planned and made while xzii was the deck's project. xzii is
archived (its main is final at `bfd982e7`) and zlktr-xz is the kernel's consumer: the seams as
they are now are in this repository's `AGENTS.md` ("Who sets the kernel's requirements, and who
consumes it"), and the kernel's own emulator cases in [emu-cases.md](emu-cases.md). Below, the
plan as written.

The kernel leaves xzii for a fork of Linux, `/Volumes/PMD/Projects/xz-linux`, branch
`xdj-xz/7.3`: v7.3.4 with our patches as commits, and the trees, the fragments and the link
driver in their upstream places. The link driver is built in, not a module. The fork's content
is Firmware/Emulator's; the store (`/Volumes/PMD/build/kernel`) and its `xzk` commands are
xzii-services': one build for each set of inputs, its outputs kept by key and by commit with a
manifest. The seam with xzii
and xz-uboot is files and commands, never imports. Nothing moves until the baseline on xzii's
main has been taken: one kept whole check, and the hashes of the kernel's outputs. The project
is proved when it builds the same bytes from the same inputs.

## What moves

| From xzii | What it is |
|---|---|
| `third_party/linux` at v7.3.4 | the fork's base |
| `kernel/patches/` | six commits on the branch, their descriptions kept; `apply-patches.sh` goes |
| `kernel/configs/` | `arch/arm/configs/xz-*.config`: `xz-common`, `xz`, `xz-utility`, `xz-recovery`, `xz-recovery-fit` |
| `kernel/dts/` | the trees under `arch/arm/boot/dts/nxp/imx/`; `drivers.py` (each enabled device has a driver, writing `drivers.json` per variant) and `pads.py` under `xz/` |
| `drivers/mculink/` | `drivers/misc/mculink/` with Kconfig and Makefile entries, built in (`=y` in the fragments); `link.zig`'s host tests with it |
| `kernel/build_arm.sh`, `toolchain/kbuild-arm.Dockerfile` | `xz/build.sh` and `xz/kbuild.Dockerfile`, the image pinned by digest |
| the `kernel` step of `tools/build/steps.py`; `make kernel` with the `kernel-build` lease | the build's entry point and the one-at-a-time rule |
| the kernel's specs: `docs/components/kernel/`, `docs/components/mculink/` | with their status |

## The key: what one build is made from

A build is named by a hash over everything that can change its bytes:

| Input | Why it is in the key |
|---|---|
| the branch's commit | the source, the patches, the fragments, the trees, the driver and `xz/build.sh`: everything the fork holds |
| the container's image digest, and the cross compiler's version line (`CONFIG_CC_VERSION_TEXT`) | `debian:stable-slim` with unpinned packages gives another compiler on another day; the digest names the image used, and the version line is checked against it |
| the variant | one of the four below |

The build is already reproducible: `KBUILD_BUILD_USER`, `HOST`, `VERSION` and `TIMESTAMP` are
fixed, so the same inputs give the same bytes. On the fork the branch is past the v7.3.4 tag,
where `scripts/setlocalversion` appends `+` unless `LOCALVERSION` is set: `xz/build.sh`
passes it set and empty, so the release stays `7.3.4`. The store keeps one build for each key
and never rebuilds one it has.

## What a build gives, for each variant

`xz/build.sh` takes `VARIANTS` and `OUT` and writes `OUT/<variant>/`: `zImage`, `config`,
`imx6q-xdj-xz.dtb` (the unit's tree), `imx6q-xdj-xz-emu.dtb` (the emulator's), `System.map`,
`version.txt` and `drivers.json`, and `OUT/toolchain.txt` (the compiler's version line); the
store adds the manifest of each file's length and SHA-256 and the key's inputs. With the link
driver built in, a root carries no module of ours, and xs packages the image and the tree.

| Variant | Fragments | Started by |
|---|---|---|
| `release` | common, xz | the loader |
| `utility` | common, xz, utility | loader B only |
| `recovery` | common, recovery, recovery-fit | loader B |

## The interfaces across the seam

| Interface | Who reads it | Shape |
|---|---|---|
| The outputs, by key | xzii's root build, xs packaging, the emulator's launcher | a directory per key and variant, holding the files above and `manifest.json`; looked up by the key, or by the kernel project's commit and the variant |
| The command line in each tree's `/chosen/bootargs` | the supervisor (xzii), xs | the whole line, which the trees own. Its words `dev`, `emu` and `recovery` are the supervisor's plan words (supervisor spec, Arguments), and `rdinit=/init` names xzii's init. A change to these words is a change to both projects, made together |
| The node and record formats of `/dev/mcu-*` | the deck program (xzii) | the mculink spec; the program parses them itself and imports nothing |
| The ramoops region at 0x4d000000, 1 MiB | xz-uboot's loader B, which reserves it | the recovery trees and B's control tree state the same range |

## Which cases go with the kernel

The kernel project's cases boot its outputs through the emulator project's launcher, on the
unit's path. xzii keeps the cases that exercise the program and the supervisor.

| Case | Goes to | Why |
|---|---|---|
| `nand`, `nand_ecc`, `nand_faults` | kernel | gpmi-nand, BCH, UBI and UBIFS under the chip model's faults |
| `fuses` | kernel | the OCOTP and thermal drivers |
| `bound`, `devices` (its first three lines), `power`, `dma`, `leds`, `probing` | kernel | drivers bound, the regulators, the DMA engines, the LED class, the tracing configuration |
| `link_receive`, `link_send`, `link_sequence`, `link_missing`, `wire` | kernel | the link driver, its pacing and its node, on the machine's microcontroller models |
| `watchdog`, `power_switch` | kernel and xzii, split | the kernel's part is imx2_wdt and the mculink power-off; the supervisor's heartbeat, stall and switch-off sequence stay with xzii's |
| `recovery` | kernel and xzii, split | the variant boots on its tree's line (kernel); the recovery plan's services (xzii) |
| `gpu2d`, `gpu3d`, `display` | kernel and emulator | etnaviv and DRM on the graphics models; the program's frames stay with xzii (`frames`) |
| `startup`, `identity`, `audio`, `frames`, `gfx_probe`, `ring_probe`, `program_*`, `stick`, `disk` | xzii | the program, the supervisor and their probes |

A split case becomes two cases, one in each project; nothing is shared between them but the
machine they boot on.

## Order

1. xz-uboot's suite passes and loader B is installed.
2. `make kernel` taking the `kernel-build` lease lands in xzii, with its loaded check.
3. The baseline on xzii's main: one whole check kept, and the hashes of every variant's outputs.
4. The fork: the six patches as commits, then one commit moving the trees and fragments into
   place with `xz/build.sh` (the link driver still a module, built as today). Proved by the same
   bytes as the baseline for every output of all four variants. Then the link driver in tree
   and built in, with the supervisor's `insmod` step removed in xzii in the same change: new
   bytes, proved by the emulator project's whole check on the new key.
5. The emulator project ([its note](../../../../../xz-emu/docs/notes/project-cut.md)).
6. Parity: xzii's whole check passes from the two projects' outputs. Then the kernel's files
   leave xzii, in the same change that points xzii's root build at the store.
