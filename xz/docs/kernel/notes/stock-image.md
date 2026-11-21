# The stock 3.0.101 kernel by loader B and by kexec: plan

A plan, not yet built. The stock kernel is the vendor's Linux 3.0.101; xzii-services builds it
(`stock/`) with a RAM root that carries SSH, and today starts it one way only: a legacy
multi-image through stock loader A, which supplies the tags a 3.0 kernel needs. This plan adds
the two routes our own boot chain has, loader B's FIT and kexec from the utility kernel, so the
stock program can be run and measured without stock loader A, and lists what is still to
measure under it. Agreed in outline with linux, xzii - Orchestrator, uboot, xzii-services and
emu on 2026-11-21.

## What exists

| Piece | Where | State |
|---|---|---|
| The rebuilt kernel, three profiles: capture (ftrace, kprobes, usbmon, the `xz_bus`, `xz_config` and `xz_gpio` hooks, kexec, `/proc/atags`), base, and the unit's own shipped kernel binary wrapped unchanged. None has the NAND driver; the root refuses any MTD device | xzii-services `stock/` | capture has run on the unit through loader A (2026-11-17) and captures were taken on it; base and shipped are unchecked |
| The RAM root: the captured stock root with Dropbear (keys only), strace, the capture steps | the same | about 29.7 MB compressed |
| The legacy multi-image for loader A | `stock/tftp*.py` | the only route |
| A patched kernel entry and a tag blob for kexec | `stock/package.py` | written, never run: `xs load` passes neither the board number nor tags |

What the two new routes hand a kernel: loader B takes a FIT only and passes a tree in `r2`, no
tags, and will not gain legacy or tag support. Our kernel's kexec passes its own machine number
in `r1` (all ones on a kernel started with a tree) and the address of a loaded tree in `r2`.
The 3.0 kernel wants `r1` = 3980 and a tag list: memory, the board revision (the board file
picks the XZ by it), the root's place and the command line.

## The design

One small program in front of the 3.0 zImage, the shim. It is entered where the zImage would
be, reads the tree in `r2`, writes the tag list, sets `r1` and enters the zImage, which is not
changed.

| From the tree | Tag |
|---|---|
| `/memory` | MEM |
| nothing: the revision word stock loader A computes for this board | REVISION. No serial tag: loader A passes none |
| `/chosen/linux,initrd-start`, `-end`, as the loader wrote them: B moves the root, so the FIT's load address is not where it is | INITRD2 |
| `/chosen/bootargs`; and the Ethernet address, from the node the `ethernet0` alias names (loader B writes it) or from `xs load`'s address word, added as stock's `fec_mac=` | CMDLINE |
| the watchdog's control register, read by the shim | `xzii.watchdog=1` on the command line while it runs |

The shim carries a zImage header of its own (the magic and the size words), so kexec's loader
takes it as a zImage. The package is then a kernel, a tree and a root like any of ours:

| Route | How | Changed in the seam |
|---|---|---|
| Loader B | a `conf-xz` FIT over TFTP, the kernel at 0x12000000, the root in the 32 MiB window (2.3 MB to spare) | nothing |
| kexec | `xs load`: `kexec -l --dtb --initrd` from the utility image | nothing; the image is known afterwards by `xzii.image=` and `xzii.source=` in `/proc/cmdline`, as today |
| Loader A | the legacy multi-image, as now | nothing; it stays while a power-on enters stock loader A |

The tree is a carrier, not a board description: `/chosen/bootargs` with stock's words and
`xzii.profile=stock`, `/memory`, an `ethernet0` alias and its node. It holds nothing of a unit:
the Ethernet address arrives at boot. No `/chosen/framebuffer` node.

What the shim replaces goes in the same change: `board_entry`, `legacy_atags`, `kexec-zImage`
and `boot-atags.bin`.

### What a 3.0 kernel inherits, and what is done about it

| Left by | What | Dealt with |
|---|---|---|
| Loader B, and our kernel at a kexec | WDOG1 running and unstoppable: 60 s from B's jump, 128 s from our kernel's shutdown. The 3.0 driver services it only once its device is open; nothing in the stock root or program opens it | the shim reads the watchdog's control register and adds `xzii.watchdog=1` to the command line when it runs; on that word the root's first step starts BusyBox's `watchdog` on the device (the build refuses a root without the applet). Not on the route: stock loader A's netboot line names a source too, and its watchdog is off and has to stay off. A root that hangs is then reset back to loader A. After B the 60 s has to cover B's jump to the shim, the 3.0 kernel's start with a 29.7 MB root to unpack, and the root's first step: that interval is measured on the emulator in step 4 and stated here. If it is not well under 60 s the answer is a shorter way to the first step; a service at the shim's entry extends nothing, and the timeout is B's |
| Loader B | the panel lit and the IPU scanning out B's frame from RAM no tree reserves; stock loader A's state is not this | the IPU only reads, so the 3.0 kernel handing that memory out shows as garbage on the panel until stock's driver takes the IPU, not as a fault. First run as it is. If a clean picture matters, the MEM tag is shortened by the frame's range at the top of memory; no dark hand-over |
| Our kernel at a kexec | the display scanning out, our clock gates and parents, both core rails at 1.375 V, SDMA on ROM scripts, the secondary cores taken down, the microcontrollers as our program left them | the 3.0 clock start sets parents and rates itself and finds the LDB selector already where it wants it (read from its source; not run). The rest is measured by the register comparison below |
| Either loader | pad settings: the stock pad table leaves 147 pads' electrical settings to the loader. No comparison of what A and B leave exists | the register comparison; if they differ, a table of writes in the shim |

## Which route for which measurement

The microcontrollers are reset only by power. Loader B is reached only by a warm restart from
recovery, and a kexec follows our own program, so both are warm starts for them.

| Route | Before the stock program | Valid for |
|---|---|---|
| Power-on, loader A, the legacy image | nothing of ours | every start sequence: each microcontroller's first frames and lengths, the power controller's and the mixer's cold behaviour, the DSP's cold start, boot time |
| Warm restart, loader B, the FIT | loader A, our recovery kernel (the power controller's link only), a watchdog reset | steady state; a start with the links untouched by our program |
| kexec from the utility image | our program and drivers | steady state, repeated quickly |

Each result names its route.

## What is to measure

| For | What | Route |
|---|---|---|
| Mixer, Timing | the power controller's frames and replies at start and in use (the fields, whether the mute returns when frames stop); the mixer's frame and reply with tempo moved, beat effects and quantize on and off | start: cold; in use: any |
| mculink (`mculink.power-running`, `.on-unit`, `.standby`) | when stock's first whole frame goes out and what it waited for (reply byte 7, about 10.97 s up); the mixer's byte 0 and the jogs' first exchange from cold; the second key and stock's switch-off sequence with the power link traced | cold; the key: any |
| UI/Interaction (`bench.output-map`) | what stock writes for each visible output state: every link's transmit frame and the GPIO writes for the twelve key lights, read live over SSH while each state is set at the panel and labelled as it happens; stock's screens grabbed while navigating. The program running as shipped. `tools/stock_capture.py` and `tools/stock_screen.py` already do both. The control map and the touch pressure are read under our kernel, not here | any |
| Audio (the kernel audio session; Audio/Deck's own list is not yet asked) | whether the DSP's link clocks ever stop or change rate in ordinary use: each playback stream's pointer and state from `/proc/asound`, once a second, against the SoC's clock, while the stock program is taken through its states (idle, a deck playing, each mode that could touch the audio path, standby, a stick out and in); one line a state. Optional: from a cold power-on, when each link's pointer first moves and whether the stock program had its streams open before. `SIER` and `SFCSR` of both SSIs with the program playing, only if the kept register block lacks them. Nothing but `/proc/asound`, a clock and `/dev/mem` reads: the stock program is the only holder of the PCMs. The SSI, audio mux and SDMA registers and the SDMA interrupt's core are settled and not read again | any; the optional one: cold |
| kernel (`kernel.unit-controller-registers`) | the SPI and I2C controllers' and the graphics cores' registers with the stock program stopped. The NAND controller's registers have never been read off the unit under any software (asked of every project, 2026-11-21): the layout words are settled by their effect, the unit's raw pages decoding and encoding bit for bit, and what a read would add is the timing and control words stock runs with. No profile here has stock's NAND driver. The read, if wanted: the unit's shipped kernel, whose driver has set them, with the two clock gates switched on for the read through `/dev/mem` and put back; no NAND command, and the owner's word for that run by name | any |
| kernel (`kernel.backlight`, `.key-led-levels`, `.dts-assumptions`, `.lan-switch`) | the backlight's level at each menu setting and a step while lit; the key LEDs' drive; `PNL_REQ`; what stock's Realtek driver leaves in the switch and its port map; the USB-A hub's six other registers; the touch controller's reports around a release | any |
| bench (`bench.baseline`) | per-thread CPU, latency, temperature; boot time | any; boot time: cold |

The positions are asked directly before the root's tools are fixed.

## Steps

| # | Step | Where it lands | Done when |
|---|---|---|---|
| 1 | (written and accepted by xzii-services, to land with 2 and 3) The shim, built freestanding in the stock container (GCC 4.9.4, the one toolchain `stock/` has) with its hash in the manifest, with host tests of the tree-to-tags part and of its header. The header is what kexec-tools 2.0.30's zImage loader takes (the utility and recovery roots' version): the magic at 0x24, start and end at 0x28 and 0x2c spanning the file. On the kexec route the address arrives as `xzii.utility.mac=`. The patched entry and tag blob deleted | xzii-services `stock/`, written on a branch in a scratch clone and handed to xzii-services | the tests pass; the unmodified zImage's hash is in the manifest |
| 2 | (written and accepted, but for `xs load`) The carrier tree, its line the one the stock kernel runs with from NAND less `fec_mac=` and `mtdparts=`, and a `stock` profile in `xs package`: `xzii.profile=stock`, no supervisor words, a FIT only. The kernel's memory is bounded from the lower of `_text` and `_stext`. Still xzii-services', with step 4: `xs load` admitting the one hardware form of a stock image on the emulator's machine too, and its wait taken from the profile | the same | a whole stock build packages as a FIT: 33,098,536 bytes, the root ending 0x3a7d41 under loader B's window |
| 3 | (the watchdog step written and accepted) The root: the watchdog fed from the first line of `/init` on the shim's word; the tools the measurements need (the output map's live trace and screen grab exist already: `tools/stock_capture.py`, `tools/stock_screen.py`); kexec for a way back | the same | the root's own checks |
| 4 | On the emulator, both routes: `r0` to `r2` and the tag list at the zImage's first instruction after B's jump and after a kexec, read through the machine's debugger stub; then the capture kernel's whole start, with the machine's list of addresses it has no model for read afterwards. The machine's record is a stock kernel reaching a shell when placed directly; its SDMA runs no RAM script, its PMIC holds no rail values and the microcontrollers answer nothing without a peer, and a 3.0 kernel taking over a running display or restarting parked cores after a kexec has not been run there | xz-emu's and xz-uboot's cases | the tags and registers are as designed; the 3.0 start reaches SSH or stops at a named lack of the machine, which emu fixes or which is said to be first run on the unit |
| 5 | On the unit, first by stock loader A: the watchdog step changes `/init` on the proven route too, and a fault in it must not be taken for one in the shim. Then kexec: `xs load` of the capture image from the utility image. Then loader B: the FIT selected for B, arm and restart from recovery | no checkout | the image answers by name; the log read; a failure returns to loader A's selection by the watchdog or a power cycle |
| 6 | The register comparison: pads, clocks, the analogue block, the PMIC, read under stock by each route against the cold one, by a reader that does not depend on the kernel it runs on, so linux runs it on our kernel started by B in the same sitting (`kernel.loader-handoff`) | xzii's `unit_capture/registers` tools; results in the board's hardware reference | the differences are listed; the shim gains a table only for those that matter |
| 7 | The measurements above, each by its route | each position's documents | each row has a result or a reason |
| 8 | The way back without a power cycle: `kexec --atags` from stock into `recovery-stock`; one try of `--dtb` into a tree-only variant | services' README | tried once; a power cycle remains the fallback |
| 9 | The documents: services' stock README (three routes), this note removed, the kernel spec's line on who starts what, `kernel.stock-image` done | each project | |

Steps 1 to 3 need nothing but the build; 4 needs the emulator lease; 5 to 8 need the unit lease
and the owner's word for each load, since a 3.0 kernel started these ways may need a reset. For
the first start the outputs' level is down: the stock program releases the mute at its own
moment. Nothing writes the unit's storage or boot environment. Any write to the power
controller beyond stock's own frames needs the owner's word.

Nothing of a unit goes into a commit, a manifest or a message: the wrapped shipped kernel, the
captured root and the Ethernet address stay in ignored build directories or arrive at boot.

## Open

| Question | Whose |
|---|---|
| The kexec from a running supervisor: the watchdog it opened, and what `--stop-deck` leaves | Runtime/Supervisor, xzii-services |
| The NAND controller's timing and control words under stock's driver: one read on the shipped kernel with the gates held on, or dropped | the owner |
| `recovery-stock` goes with stock loader A (`kernel.stock-loader-removal`): that task names it as the stock image's way back only if step 8 shows `--dtb` into a tree-only variant does not work | linux |
| When stock loader A is replaced, the legacy route goes and a power-on through the modern loader into this FIT becomes the cold route | xzii-services, uboot |
