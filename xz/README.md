# xz: the Pioneer DJ XDJ-XZ on this tree

This branch, `xdj-xz/7.3`, is Linux v7.3.4 with what the XDJ-XZ needs: our changes to the
kernel as commits, the deck's device trees in `arch/arm/boot/dts/nxp/imx/` (`imx6q-xdj-xz*`,
`xz-recovery.dtsi`), its configuration fragments in `arch/arm/configs/xz-*.config`, and in
this directory the build and the tools around it.

| File | What it is |
|---|---|
| `build.sh` | builds the variants into `$OUT`, in `kbuild.Dockerfile`'s container (its header says how) |
| `kbuild.Dockerfile` | the container: Debian 13.7 from a dated snapshot, the ARM cross compiler, Zig, Python |
| `mculink/` | the microcontroller link driver, built against each variant as a module |
| `drivers.py` | whether every device a tree enables has a driver; `drivers.json` per variant |
| `pads.py` | the pin settings of the stock kernel's board file, as a tree's |

## The variants

| Variant | Fragments | Started by |
|---|---|---|
| `release` | `xz-common`, `xz-stock-loader`, `xz` | either loader |
| `utility` | `xz-common`, `xz`, `xz-utility` | loader B only |
| `recovery` | `xz-common`, `xz-recovery`, `xz-recovery-fit` | loader B |
| `recovery-stock` | `xz-common`, `xz-stock-loader`, `xz-recovery` | stock loader A |

Each tree's `/chosen/bootargs` is the whole command line. Its words `dev`, `emu` and
`recovery` are the plan words of the deck's supervisor, and `rdinit=/init` names its init:
a change to them is made here and in the deck's project together.

## Building

A build is named by a key over this branch's commit, the container's image ID and the
variants, and is kept once in the store; `xzk build` runs `build.sh` under the `kernel-build`
lease. The same inputs give the same bytes: no host, user, time or build count goes into the
image, and `LOCALVERSION` is set, empty, so the release stays `7.3.4` past the tag.
