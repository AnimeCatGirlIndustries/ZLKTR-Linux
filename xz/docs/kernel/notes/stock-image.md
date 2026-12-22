# The stock 3.0.101 kernel through the modern loader and by kexec: plan

The stock kernel is the vendor's Linux 3.0.101; zlktr-services builds it (`stock/`) with a RAM
root that carries SSH and the capture hooks. Since 2026-11-22 both loader copies on the unit
are the modern loader (uboot, on the owner's word). Every power-on and every reset goes: ROM,
the modern loader as primary, DHCP and TFTP of `xdj/boot.itb`, then kernel slot B (recovery),
then slot A (the stock kernel, which this loader cannot start), then the loader's console.
Stock loader A is no longer on the unit and the modern loader takes no legacy image, so the
stock system as shipped is not bootable there without restoring the captured loader. A 3.0
kernel reaches the unit two ways: the loader's FIT at power-on or reset, and kexec from a
running kernel of ours. This plan is how, and what is still to measure under the stock program.
Agreed in outline with linux, the archived deck project's orchestrator, uboot, zlktr-services and emu on 2026-11-21;
reworked for the new loader with uboot on 2026-11-22.

## What exists

| Piece | Where | State |
|---|---|---|
| The capture kernel (ftrace, kprobes, usbmon, the `xz_bus`, `xz_config` and `xz_gpio` hooks, kexec, `/proc/atags`; no NAND driver) and one root, the capture root: SSH and the hooks' tracing before the factory application, the start drained to `/dev/shm/capture` until 120 s, read by `tools/stock_capture.py`. The base kernel and the shipped binary's root went with the multi-image (zlktr-services branches `no-stock-a`, `one-stock-root`, landing after uboot's campaign) | zlktr-services `stock/` | the capture kernel ran on the unit through stock loader A (2026-11-17); a whole build on zlktr-services' main reproduces its kernel bit for bit |
| The shim, the carrier tree, the `stock` profile in `xs package`, the root's watchdog step | zlktr-services main `9e810f4` | built and packaged: a FIT of 33,098,536 bytes, its root ending 0x3a7d41 under the loader's 32 MiB window. Not yet started on the emulator or the unit |
| `xs load` admitting a stock image on either device | zlktr-services branch `stock-load` | written; lands after uboot's current campaign. Its wait stays 180 s until a start through the shim is timed |

## The design

One small program in front of the 3.0 zImage, the shim. It is entered where the zImage would
be, with the tree the loader or kexec hands over in `r2`; it writes the tag list stock loader A
wrote (at 0x10000100, in loader A's order), sets `r1` to the board's number, 3980, and enters
the zImage, which is not changed.

| From | Tag or word |
|---|---|
| `/memory` | MEM |
| the revision word stock loader A computed for this board | REVISION. No serial tag: loader A passed none |
| `/chosen/linux,initrd-start`, `-end`, as the loader wrote them (it may move the root) | INITRD2 |
| `/chosen/bootargs`; the Ethernet address from the node the `ethernet0` alias names (the loader writes it) or from `xs load`'s `zlktr.utility.mac=`, added as stock's `fec_mac=` | CMDLINE |
| the watchdog's control register | `zlktr.watchdog=1` on the command line while it runs |

The shim has a zImage header of its own, so the whole is a zImage to kexec-tools and to
`xs package`. The tree is a carrier, not a board description: the command line (the one the
stock kernel ran with from NAND, less `fec_mac=` and `mtdparts=`, and `zlktr.profile=stock`),
`/memory`, the `ethernet0` alias and its node. Nothing of a unit is in it.

| Route | How |
|---|---|
| The loader, at power-on or reset | the stock FIT selected as `xdj/boot.itb` (`xs select`); the loader fetches and starts it at every power-on and every reset until the selection changes. About 4 to 4.5 minutes from power-on to the kernel's entry: the transfer runs at 125 to 140 KB/s on the unit (uboot, measured), so 33 MB is about 4 minutes; the loader's own few seconds and the hash are from code |
| kexec | `xs load` from the recovery or utility image: `kexec -l --dtb --initrd`; about 30 s, by `xs load`'s own figure for a 10 MB image over SSH |

### What a 3.0 kernel inherits, and what is done about it

| Left by | What | Dealt with |
|---|---|---|
| The loader, and our kernel at a kexec | WDOG1 running and unstoppable: started 60 s before the loader's jump (after the transfer and the hash), or 128 s from our kernel's shutdown when it had the device open. The 3.0 driver services it only once its device is open; nothing in the stock software opens it | the shim reads the control register and says on the command line when it runs; on that word the root's first line starts BusyBox's `watchdog` on the device (the build refuses a root without the applet). The 60 s after the loader has to cover the kernel unpacking itself and a 30 MB root before `/init`: on the emulator (uboot, 2026-11-23, console stamped with host time, host load about 16) the feeder ran no later than 19.4 s after the loader started the watchdog, at least 40 s of the 60 left; on the unit's first start (zlktr-services, 2026-11-24) no reset came, the interval itself not timed |
| The loader | the panel lit and the IPU, LDB and PWM scanning out the loader's frame from RAM no tree reserves, the backlight on | harmless: the IPU only reads, so the panel shows what lands there until stock's driver takes the IPU. If a clean picture matters, the MEM tag is shortened by the frame's range |
| The loader | the pads it sets (the console, NAND, display, Ethernet and its 50 MHz reference, the LAN hub's reset released) and those its device-tree pin control applies; the LAN hub's Ext0 forced to RMII 100/full. Stock loader A's are not these, and the stock pad table leaves 147 pads' electrical settings to whichever loader ran | the register comparison (step 6); a table of writes in the shim only for a difference that matters |
| Our kernel at a kexec | the display scanning out, our clock gates and parents, both core rails at 1.375 V, SDMA on ROM scripts, the secondary cores taken down, the microcontrollers as our program left them | the 3.0 clock start sets parents and rates itself (read from its source; not run). The rest by the register comparison |

## Which route for which measurement

The microcontrollers and the DSP are reset only by power. A reset or a kexec is a warm start
for them; only a power cycle is cold. The loader has no SPI driver and drives none of their
lines (no request, ready or `CONT` line, nor the power controller's `ERP_IMX_POR` or `PWR_ON`):
from code, uboot. Whether its device-tree pin control touches any of their pads is to read off
its `IOMUXC` at its prompt on the emulator.

| Route | The microcontrollers and the DSP | The SoC | Valid for |
|---|---|---|---|
| Power cycle, the loader, the stock FIT selected | cold | through the modern loader, not stock's | every start sequence: each microcontroller's first frames and lengths, the power controller's and the mixer's cold behaviour, the DSP's cold start. Two differences from the factory start, stated with every result: the SoC is left as the modern loader leaves it (above); and the microcontrollers wait about four minutes longer in silence before the stock program's first exchange (the transfer), so times are stated from the kernel's start, never from power-on. The power controller keeps the supply on for a quiet SoC (`kernel.stock-stop`); what a longer silence does to the others' first replies is part of what is read |
| A reset (the watchdog, or a restart), the loader, the stock FIT | warm, as the kernel before left them | through the modern loader | steady state |
| kexec from recovery or utility | warm, as our program left them | as our kernel left it | steady state, repeated quickly |

Each result names its route. The factory's own start (stock loader A, its boot time, what it
leaves in the SoC and the switch) is no longer on the unit. It is read from the captures taken
under the factory system before 2026-11-22, from the captured loader on the emulator, or from a
restored copy: uboot keeps stock loader A's and the stock kernel slot's captures, and a restore
is a write to the boot environment, the owner's word each time.

The way out of a stock image: change the selection on the host first, then stop the root's
watchdog feeder (`killall watchdog`); the reset comes within 60 s and the loader fetches the new
selection. A stock image that hangs while it is still selected is reset into itself, about every
five minutes (four of them the transfer), and never falls to slot B: the loader reaches slot B
only when the transfer or the FIT's hashes fail. After a kexec from a kernel that never opened
the watchdog, the shim finds it off, nothing resets the unit, and the way out is a power cycle.

## What is to measure

| For | What | Route |
|---|---|---|
| zlktr-xz (P0), Mixer, Timing (T6), UI/Interaction, Audio/Deck | one sitting at the panel, below | any: a kexec |
| Mixer | what stock's driver sends the power controller and the mixer once its program is stopped (`SIGSTOP`), then killed, with the test sound playing and the owner listening for the mute | any, a load of its own: it ends the program |
| Mixer | shutdown by the power switch, stock running: the power link to the last transfer (a second record of its wound-down sequence), and the mixer's link too if the stream keeps up with both; the panel and jogs are not needed. Nothing survives the supply (no pstore in the 3.0 configuration), so the tail is what reaches the host over SSH; the tool's stream mode carries the power link and the GPIO writes today | any, a load of its own: it ends the unit's run |
| mculink (`mculink.power-running`, `.on-unit`, `.standby`) | when stock's first whole frame goes out and what it waited for (reply byte 7; about 10.97 s of kernel time under the factory start); the mixer's byte 0 and the jogs' first exchange from cold; the second key and stock's switch-off sequence with the power link traced | power cycle; the key: any |
| UI/Interaction (`bench.output-map`) | what stock writes for each visible output state: every link's transmit frame and the GPIO writes for the twelve key lights, read live over SSH while each state is set at the panel and labelled as it happens; stock's screens grabbed while navigating. `tools/stock_capture.py` and `tools/stock_screen.py` already do both. The control map and the touch pressure are read under our kernel | any |
| Audio (the kernel audio session; optional since 2026-11-22: the stopped-clock signal ran on the unit on our kernel and its task is done, so these are taken only when a sitting happens for other reasons; results to `xz/docs/audio/spec/README.md` beside the registers against stock) | whether the DSP's link clocks ever stop or change rate in ordinary use: each playback stream's pointer and state from `/proc/asound`, once a second, against the SoC's clock, while the stock program is taken through its states (idle, a deck playing, each mode that could touch the audio path, standby, a stick out and in); one line a state, read through the sitting at the panel. Optional: from a cold start, when each link's pointer first moves and whether the stock program had its streams open before. `SIER` and `SFCSR` of both SSIs with the program playing, only if the kept register block lacks them. Nothing but `/proc/asound`, a clock and `/dev/mem` reads | any; the optional one: power cycle |
| kernel (`kernel.unit-controller-registers`) | the SPI and I2C controllers' and the graphics cores' registers with the stock program stopped. The NAND controller's registers have never been read off the unit under any software (asked of every project, 2026-11-21): the layout words are settled by the unit's raw pages, and a read would add the timing and control words stock runs with. No profile here has stock's NAND driver; the read, if wanted, is on the shipped kernel behind the shim (it has no `System.map`: its bounds from the captured symbol table), with the two clock gates held on for the read and no NAND command, the owner's word for that run by name | any |
| kernel (`kernel.key-led-levels`, `.lan-switch`) | the key LEDs' drive; what stock's Realtek driver leaves in the switch and its port map; the USB-A hub's six other registers; the touch controller's reports around a release | any |
| bench (`bench.baseline`) | per-thread CPU, latency, temperature. The factory boot time is no longer measurable on the unit; the stock program's start in kernel time is | any |

### The sitting at the panel

One kexec load with the owner at the panel. Its one list, how each row is taken and in what order,
is zlktr-services' `docs/stock-capture.md`, "The sitting" (on its branch `sitting`, landing right
after its stack): A, zlktr-xz's control map, each take twice; B, the stock program's states for
the rows above (Timing's T6, the Mixer, the output map, Audio/Deck's jog modes and key lock, the
audio reads); C, the Mixer's two loads that end the program or the run. zlktr-services drives it
under the unit lease and schedules it with the owner.

What comes first if a sitting is cut short is in that list too (zlktr-xz's coordinator's ranking,
2026-11-22: the control map, then each link's cold-start frames, then the rest; Timing's T6 and
the output map have no consumer in zlktr-xz yet). What goes to zlktr-xz is the finding (which byte, which bit, what value means what, how it was
established and how sure), never the captured bytes: the records stay with zlktr-services. Results
go to zlktr-xz's coordinator, which hands them on.

## Steps

| # | Step | Where | Done when |
|---|---|---|---|
| 1 | The shim, built freestanding in the stock container, its hash in the manifest; host tests of the tree-to-tags part and its header | zlktr-services `stock/` | done: on main `9e810f4` |
| 2 | The carrier tree and the `stock` profile in `xs package`; `xs load` admitting the one hardware form on either device, its wait from the profile once timed | the same | packaging done; `xs load` on branch `stock-load` |
| 3 | The root: the watchdog step on the shim's word; the tools the measurements need | the same | the watchdog step done; the tools exist for the rows above |
| 4 | On the emulator, the unit's own path: ROM reset, the modern loader as primary in both copies, its DHCP and TFTP of the stock FIT, no typed commands. A hardware breakpoint at 0x12002000 (the zImage's first instruction) for `r0` to `r2` and the list at 0x10000100; then the whole start, with the kernel time of the root's first step, the console, the machine's list of addresses it has no model for and the switch's counters; and the loader's `IOMUXC` read at its prompt. Then kexec on the machine, once `stock-load` is on main | uboot's harness (its stock case); emu corrects the machine | the registers and list as designed; the start reaches SSH or stops at a named lack of the machine |
| 5 | On the unit, the first load of a stock image: by kexec from recovery or utility (nothing selected, nothing written; a power cycle returns to the selected image), or at a power cycle with the stock FIT selected. Each load the owner's word, under the unit lease, the outputs' level down for the first start | no checkout | the image answers by name; the log read |
| 6 | The register comparison: pads, clocks, the analogue block, the PMIC, the switch, read under the stock kernel started by the loader, against the captures taken under the factory system before 2026-11-22; by a reader that does not depend on the kernel it runs on, so linux runs it on our kernel in the same sitting (`kernel.loader-handoff`) | the reader of the archived deck project's archived `unit_capture/registers`, brought here (`kernel.register-reader`); results in [board values](board-values.md) | the differences listed; the shim gains writes only for those that matter |
| 7 | The measurements above, each by its route | each position's documents | each row has a result or a reason |
| 8 | The documents: services' stock README, this note removed, the kernel spec's line on who starts what, `kernel.stock-image` done | each project | |

Where it stands (2026-11-24): steps 1 to 3 are on zlktr-services' main. The image is built from it
(`stock.build` at `1d249e1`; the kernel, shim and carrier the same bytes as every build before) and
published outside every repository, with the whole build: the FIT is 33,101,184 bytes (sha256 ca8a7c2d87d2...), its root 29,723,925 bytes (sha256 12b1340faac9..., root build 287d96896e64), the kernel 3.0.101-2790-gc248ed7-xz-observe behind the shim. Its root is the capture root with a DHCP rescue: the stock program asks DHCP
once and falls to a link-local address for good, and the vendor FEC driver can lose the offers in a race
at link-up (below), so the root then asks DHCP itself and adds the lease beside the stock program's
address. It is in zlktr-services' catalog as `stock-capture-9d49ec8dab9a`, its check the emulator run below, unselected.

Step 4 ran once (uboot, 2026-11-23): the unit's path on the machine,
the modern loader fetching the FIT by its own TFTP. At the zImage's first instruction `r0` was 0,
`r1` 3980, `r2` 0x10000100, and the list there was loader A's: CORE, REVISION 0x63715, MEM 1 GiB at
0x10000000, CMDLINE ending `fec_mac=` and `zlktr.watchdog=1`. The 3.0 kernel unpacked and started,
the capture root's early step ran, the watchdog was fed (no reset in 150 s), and the stock program
started. The network did not: the 3.0 FEC driver attaches a PHY when the interface is brought up,
and the machine's switch model presents no PHY identity at MDIO address 0, where the unit under
stock showed a generic PHY (its stock boot log: `1:00`, BMSR 0x7805), so the bring-up failed with
"No such device". That is the machine's; emu has what the model needs. A rerun with the console stamped by the
host's clock (uboot, 2026-11-23, host load about 16) measured the watchdog margin: the loader started
the watchdog at 4.8 s, the kernel's last line came at 18.3 s and the factory init's first at 24.2 s, so
the root's feeder, the first line of `/init` between them, ran no later than 19.4 s after the watchdog
started: at least 40 s of the 60 left, in emulator time. The capture early step with SSH followed at
41.6 s and the stock program at 43.1 s. With emu's switch model presenting the PHY, eth0 came up and
transmitted, but the stock program's one DHCP attempt failed: the vendor FEC driver's receive poll and its
restart share no lock, so with two of the four cores a poll can write back a stale ring position at
link-up and the offers land where the driver does not look (the ring's offset measured at 46; a burst of
frames brought it back). The race is the driver's; the rescue in the root answers it, on the emulator and
for a unit that ever loses it. A total stall in some runs was the machine's (its controller model queued
frames that arrived before the driver enabled receive, where the part drops them), fixed by emu in QEMU
`9ca394e35345`.

Step 4 passed on 2026-11-24 with image `9d49ec8dab9a` (uboot's stock case, QEMU `9ca394e35345`, the modern loader as primary fetching by its own TFTP, no typed commands): the stock program's
own DHCP got its lease (the rescue said it was not needed), SSH answered 26.5 s after the kernel's start in
emulator time, and `mii-read` (zlktr-services' `tools/mii_read`, staged to `/tmp`) read the switch PHY's
registers 2, 3 and 1 at address 0 as the machine's stand-in gives them (0x001c, 0x0000, 0x7805), so the read
the first sitting makes on the unit is rehearsed. No watchdog reset. Not yet run on the machine: the kexec
route, which waits on zlktr-services' `stock-load` change to `xs load`.

Step 5, first on the unit, 2026-11-24, 10:35 to 10:41 (zlktr-services, on the owner's power cycle): image `9d49ec8dab9a` selected
for the loader's TFTP, 33,101,184 bytes in 248 s; the 3.0 kernel up, the stock program's own DHCP got
its lease (the rescue not needed), SSH answering by 24.8 s of uptime, no watchdog reset. The cold start
was captured whole (`take start --drained`: the hooks drained from the root's early step to 120 s of uptime, 64 MiB a core, no entry left undrained, 0 overruns on every core, about 110,270 SPI submissions on each of buses 1, 2 and 4):
each link's first frames from a cold start of the microcontrollers, through the modern loader. `mii-read`
gave the switch PHY's own identity, 0x001c and 0xc860, and BMSR 0x782d (sent to emu). The sitting's
windows wait on the owner at the panel. Not yet run anywhere: the kexec route, which waits on
zlktr-services' `stock-load`. The way back
from the stock image onto ours is the selection changed and the watchdog feeder stopped: the stock
root has no kexec binary.

Step 4 needs the emulator lease; 5 to 7 the unit lease and the owner's word for each load,
since a 3.0 kernel started these ways may need a power cycle. Nothing writes the unit's storage
or boot environment. Any write to the power controller beyond stock's own frames needs the
owner's word.

Nothing of a unit goes into a commit, a manifest or a message: the wrapped shipped kernel, the
captured root and the Ethernet address stay in ignored build directories or arrive at boot.

## Open

| Question | Whose |
|---|---|
| Whether the loader's device-tree pin control touches a microcontroller's pad before the kernel | uboot, read on the emulator in step 4 |
| A smaller root, if four minutes of transfer at every power-on is too long for the sittings at the unit | zlktr-services |
| The capture tool's stream mode with the mixer's link beside the power link, for the shutdown, if SSH keeps up with both | zlktr-services |
| The kexec from a running supervisor: the watchdog it opened, and what `--stop-deck` leaves | zlktr-xz's supervisor, zlktr-services |
| The NAND controller's timing and control words: one read on the shipped kernel, or dropped | the owner |
