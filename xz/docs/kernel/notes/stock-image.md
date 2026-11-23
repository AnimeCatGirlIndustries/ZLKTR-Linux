# The stock 3.0.101 kernel through the modern loader and by kexec: plan

The stock kernel is the vendor's Linux 3.0.101; xzii-services builds it (`stock/`) with a RAM
root that carries SSH and the capture hooks. Since 2026-11-22 both loader copies on the unit
are the modern loader (uboot, on the owner's word). Every power-on and every reset goes: ROM,
the modern loader as primary, DHCP and TFTP of `xdj/boot.itb`, then kernel slot B (recovery),
then slot A (the stock kernel, which this loader cannot start), then the loader's console.
Stock loader A is no longer on the unit and the modern loader takes no legacy image, so the
stock system as shipped is not bootable there without restoring the captured loader. A 3.0
kernel reaches the unit two ways: the loader's FIT at power-on or reset, and kexec from a
running kernel of ours. This plan is how, and what is still to measure under the stock program.
Agreed in outline with linux, xzii - Orchestrator, uboot, xzii-services and emu on 2026-11-21;
reworked for the new loader with uboot on 2026-11-22.

## What exists

| Piece | Where | State |
|---|---|---|
| The capture kernel (ftrace, kprobes, usbmon, the `xz_bus`, `xz_config` and `xz_gpio` hooks, kexec, `/proc/atags`; no NAND driver) and one root, the capture root: SSH and the hooks' tracing before the factory application, the start drained to `/dev/shm/capture` until 120 s, read by `tools/stock_capture.py`. The base kernel and the shipped binary's root went with the multi-image (xzii-services branches `no-stock-a`, `one-stock-root`, landing after uboot's campaign) | xzii-services `stock/` | the capture kernel ran on the unit through stock loader A (2026-11-17); a whole build on xzii-services' main reproduces its kernel bit for bit |
| The shim, the carrier tree, the `stock` profile in `xs package`, the root's watchdog step | xzii-services main `9e810f4` | built and packaged: a FIT of 33,098,536 bytes, its root ending 0x3a7d41 under the loader's 32 MiB window. Not yet started on the emulator or the unit |
| `xs load` admitting a stock image on either device | xzii-services branch `stock-load` | written; lands after uboot's current campaign. Its wait stays 180 s until a start through the shim is timed |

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
| `/chosen/bootargs`; the Ethernet address from the node the `ethernet0` alias names (the loader writes it) or from `xs load`'s `xzii.utility.mac=`, added as stock's `fec_mac=` | CMDLINE |
| the watchdog's control register | `xzii.watchdog=1` on the command line while it runs |

The shim has a zImage header of its own, so the whole is a zImage to kexec-tools and to
`xs package`. The tree is a carrier, not a board description: the command line (the one the
stock kernel ran with from NAND, less `fec_mac=` and `mtdparts=`, and `xzii.profile=stock`),
`/memory`, the `ethernet0` alias and its node. Nothing of a unit is in it.

| Route | How |
|---|---|
| The loader, at power-on or reset | the stock FIT selected as `xdj/boot.itb` (`xs select`); the loader fetches and starts it at every power-on and every reset until the selection changes. About 4 to 4.5 minutes from power-on to the kernel's entry: the transfer runs at 125 to 140 KB/s on the unit (uboot, measured), so 33 MB is about 4 minutes; the loader's own few seconds and the hash are from code |
| kexec | `xs load` from the recovery or utility image: `kexec -l --dtb --initrd`; about 30 s, by `xs load`'s own figure for a 10 MB image over SSH |

### What a 3.0 kernel inherits, and what is done about it

| Left by | What | Dealt with |
|---|---|---|
| The loader, and our kernel at a kexec | WDOG1 running and unstoppable: started 60 s before the loader's jump (after the transfer and the hash), or 128 s from our kernel's shutdown when it had the device open. The 3.0 driver services it only once its device is open; nothing in the stock software opens it | the shim reads the control register and says on the command line when it runs; on that word the root's first line starts BusyBox's `watchdog` on the device (the build refuses a root without the applet). The 60 s after the loader has to cover the kernel unpacking itself and a 30 MB root before `/init`: measured on the emulator in step 4 and stated here. If it is not well under 60 s the answer is a shorter way to the first step; the timeout is the loader's |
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
| kernel (`kernel.backlight`, `.key-led-levels`, `.dts-assumptions`, `.lan-switch`) | the backlight's level at each menu setting and a step while lit; the key LEDs' drive; `PNL_REQ`; what stock's Realtek driver leaves in the switch and its port map; the USB-A hub's six other registers; the touch controller's reports around a release | any |
| bench (`bench.baseline`) | per-thread CPU, latency, temperature. The factory boot time is no longer measurable on the unit; the stock program's start in kernel time is | any |

### The sitting at the panel

xzii-services owns the sitting at the unit, schedules it with the owner and drives it (zlktr-xz's
coordinator, 2026-11-22). zlktr-xz's prototype plan has its own list for the same sitting
(`docs/components/deck/notes/prototype-plan.md`, "The sitting", P0: PLAY, CUE, the jogs' touch and
counter, LOAD, the browse encoder, a tempo slider, each take twice). Merging the two into one list
is xzii-services'; the windows below are this plan's part of it.

What comes first, by zlktr-xz's coordinator (2026-11-22), if a sitting is cut short: the control
surface's uncharted bytes (P0's takes, which replace window 12 and the play press of window 13),
then each link's first frames from a cold start (the Mixer's; for zlktr-xz's links), then the
rest; Timing's T6 and the output map have no consumer in zlktr-xz yet. What goes to zlktr-xz is
the finding (which byte, which bit, what value means what, how it was established and how sure),
never the captured bytes: the records stay with xzii-services. Results go to zlktr-xz's
coordinator, which hands them on.

One load by kexec, the stock program running as shipped and idle at the start, a stick with two
tracks of constant tempo (120.00 and 128.00 beats a minute as stock analyses them). Every bus
traced, the ioctl and GPIO hooks on, no filter; each window a `take LABEL --seconds 10 --note`,
the owner noting what the screen shows. A capture's header gives each core's drops: the first
window says whether the buffer holds 10 s of every bus.

Throughout, not traced: each playback stream's `hw_params`, `sw_params` and `status` from
`/proc/asound` (Audio/Deck: stock's buffer against ours; `status` at a few moments while a deck
plays), and each stream's pointer and state once a second against the SoC's clock (the kernel
audio session: whether the links' clocks ever stop; one line a state). Plain reads over SSH; the
stock program is the only holder of the PCMs.

Order: 11a before anything is set, so before window 2 and before window 8's hot cue; 11d before
11e; 11j while a deck plays; 11k last. Nothing else depends on order.

| # | Window | For |
|---|---|---|
| 1 | both decks stopped | Timing |
| 2 | deck 1 playing the 120 track at tempo 0 | Timing |
| 3 | deck 1's tempo slider swept slowly to one end and back | Timing, Mixer |
| 4 | deck 1 held at a fixed offset | Timing |
| 5 | deck 2 playing the 128 track beside it; deck 2's SYNC on; MASTER from deck 1 to deck 2 | Timing |
| 6 | the mixer's AUTO against TAP, a few taps | Mixer |
| 7 | each beat effect on and off and its beat length changed; its tempo by tap if it has one | Timing, Mixer |
| 8 | DECK QUANTIZE on, a hot cue pressed while playing; off, the same | Timing, Mixer |
| 9 | a channel fader bottom to top; the crossfader end to end | Mixer |
| 10 | deck 1 stopped while deck 2 plays | Timing |
| 11 | each output state, one window a state, the screen grabbed in each, deck 1 then deck 2 where it applies: (a) a track loaded and stopped, PLAY and CUE as they sit, the pads in hot cue mode with none set; (b) CUE held at the cue point and let go, PLAY while paused; (c) playing; (d) hot cues A to H set one by one, each pad's colour; (e) each pad mode in turn; (f) a loop: IN, OUT, RELOOP or EXIT, back in; (g) SYNC on, MASTER moved (may share window 5); (h) MASTER TEMPO, SLIP, REVERSE on and off; (i) SHIFT held; (j) each channel's CUE, BEAT FX ON, the SOUND COLOR FX buttons, the level meters loud then quiet with a deck playing; (k) the LED brightness and the screen backlight settings in stock's utility menu, least to most, put back as found | UI/Interaction; (k) also `kernel.backlight`: the PWM's duty register read through `/dev/mem` at each backlight step |
| 12 | the jog links, deck 1 then deck 2, each a few seconds said aloud: the platter still; a hand resting on top; a slow forward turn on top; a fast spin let go; a nudge on the rim forwards and back; vinyl mode off and the same turn | Audio/Deck (`deck.jog-path`) |
| 13 | a track stopped and started on a deck, to see whether stock writes to the mixer or the power link at a play press | Audio/Deck |
| 14 | not traced: the same track at +6 % with MASTER TEMPO off, on, off, a minute each, per-thread CPU and each thread's core and policy sampled before and after each minute (whether stock resynthesises on the SoC) | Audio/Deck, for the Resynthesis position |

## Steps

| # | Step | Where | Done when |
|---|---|---|---|
| 1 | The shim, built freestanding in the stock container, its hash in the manifest; host tests of the tree-to-tags part and its header | xzii-services `stock/` | done: on main `9e810f4` |
| 2 | The carrier tree and the `stock` profile in `xs package`; `xs load` admitting the one hardware form on either device, its wait from the profile once timed | the same | packaging done; `xs load` on branch `stock-load` |
| 3 | The root: the watchdog step on the shim's word; the tools the measurements need | the same | the watchdog step done; the tools exist for the rows above |
| 4 | On the emulator, the unit's own path: ROM reset, the modern loader as primary in both copies, its DHCP and TFTP of the stock FIT, no typed commands. A hardware breakpoint at 0x12002000 (the zImage's first instruction) for `r0` to `r2` and the list at 0x10000100; then the whole start, with the kernel time of the root's first step, the console, the machine's list of addresses it has no model for and the switch's counters; and the loader's `IOMUXC` read at its prompt. Then kexec on the machine, once `stock-load` is on main | uboot's harness (its stock case, inputs in its `build/inputs/stock-0e7ca7c7afd6`); emu corrects the machine | the registers and list as designed; the start reaches SSH or stops at a named lack of the machine |
| 5 | On the unit, the first load of a stock image: by kexec from recovery or utility (nothing selected, nothing written; a power cycle returns to the selected image), or at a power cycle with the stock FIT selected. Each load the owner's word, under the unit lease, the outputs' level down for the first start | no checkout | the image answers by name; the log read |
| 6 | The register comparison: pads, clocks, the analogue block, the PMIC, the switch, read under the stock kernel started by the loader, against the captures taken under the factory system before 2026-11-22; by a reader that does not depend on the kernel it runs on, so linux runs it on our kernel in the same sitting (`kernel.loader-handoff`) | xzii's `unit_capture/registers`; results in the board's hardware reference | the differences listed; the shim gains writes only for those that matter |
| 7 | The measurements above, each by its route | each position's documents | each row has a result or a reason |
| 8 | The documents: services' stock README, this note removed, the kernel spec's line on who starts what, `kernel.stock-image` done | each project | |

Where it stands (2026-11-22): steps 1 to 3 are on xzii-services' main, but for the one-root change
on its branch. When that lands, the next move is a rebuild: `stock.build` on xzii-services' main
under the `kernel-build` lease, with the input paths xzii-services holds (they are the deck's own
captures, in ignored directories), then `xs package` of the `package.toml` it writes; the kernel,
shim and carrier come out the same bytes, the root is new. Its directory and hashes go to uboot,
which replaces its `build/inputs/stock-0e7ca7c7afd6` (built with the observation root, now gone)
and runs its stock case (step 4). What that run returns goes on: the root's first-step time and
the time SSH answered to xzii-services for `xs load`'s wait; `void.log`, the console and the
switch's counters to emu; the pad dump to this note's register comparison. Then step 5, on the
owner's word.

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
| A smaller root, if four minutes of transfer at every power-on is too long for the sittings at the unit | xzii-services |
| The capture tool's stream mode with the mixer's link beside the power link, for the shutdown, if SSH keeps up with both | xzii-services |
| The kexec from a running supervisor: the watchdog it opened, and what `--stop-deck` leaves | Runtime/Supervisor, xzii-services |
| The NAND controller's timing and control words: one read on the shipped kernel, or dropped | the owner |
