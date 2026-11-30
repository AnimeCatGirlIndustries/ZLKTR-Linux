# The kernel's own emulator cases

The owner's decision, 2026-11-22: the kernel carries its own cases on the emulator, granular,
one property each, run on a key before it is handed to zlktr-xz. Until then the kernel's
properties were checked inside xzii's whole check (frozen with xzii at `bfd982e7`), mixed with
the deck program's; zlktr-xz's `test-deck` checks what its programs need of the kernel, not the
kernel itself. This note is the breakdown; the task is `kernel.emu-cases`.


Until these cases exist, xzii's whole check stands in, by the owner's decision of 2026-11-30: copied
here as it was at `bfd982e7` (`xz/tests/emu/frozen/`), booting a key's kernel from the store with
xzii's last roots and program from a frozen store outside the repository. On 2026-11-30 it passed
384 and failed 16 on `8088cc78`, and passed 363 and failed 14 on `510055db`; each failure is
explained in [its README](../../../tests/emu/frozen/README.md) (the kernel changed on purpose, the
frozen program is older than the case, or the host's load), none a kernel regression. Each case
here retires the frozen cases it replaces.
## The shape

| Piece | What it is |
|---|---|
| Where | `xz/tests/emu/` in this repository: outside the key (like `xz/tests/`), so a case changes without a new kernel |
| What it boots | a key's `utility` variant (`zImage`, `imx6q-xdj-xz-emu.dtb`) from the store through `xzk path`, and for the recovery cases the `recovery` variant; the machine is xz-emu's, by `xz-emu direct`, under the emulator lease |
| The guest | a test initramfs of our own, built here: busybox (static, armhf) and small static test programs in Zig for what a shell cannot do (ioctls, timing, mapped pages). No root of zlktr-xz's and no deck program: a case that needs the program's behaviour is zlktr-xz's |
| The far ends | each case names the machine's sockets and monitor properties it drives: the five microcontrollers' sockets, the power controller's reply, the touch controller, the NAND chip's faults, the stick and MIDI devices on the hub |
| A case | one property, one name, pass or fail with the lines it read; cases share a boot where they can and say so, so a failure names one property |
| A run | `uv run --project xz xzemu KEY [CASE...]`: every case, or the named ones; it says how many passed and failed, and the host's load at the start |

## The cases

Each row is one case. "Record" names the frozen xzii case it comes from, as the record of what was
measured there; new ones have none.

### Boot and the tree

| Case | Property | Record |
|---|---|---|
| `boot.cmdline` | the machine starts on the emulator tree's own `/chosen/bootargs`, with no word from anywhere else; `/proc/cmdline` equals it | startup, recovery |
| `boot.tree` | the running tree's compatible and model are the emulator tree's | startup |
| `boot.log-clean` | no kernel line at warning level or above, except those listed with why (`kernel.log-warnings`) | new |
| `drivers.bound` | every device the emulator tree enables is bound, except those listed with why | bound |
| `drivers.release` | without booting: every device the deck's tree enables has a driver in the release variant (`drivers.json`) | bound |
| `config.variants` | without booting: every variant's configuration has what every consumer relies on (`IO_URING`, `SIGNALFD`, no `MODULES`, no `ATAGS`, `PANIC_TIMEOUT=10`, `WATCHDOG_HANDLE_BOOT_ENABLED`) | new (zlktr-xz checks two of these) |
| `pmic.binds` | the PF0100 driver binds and its rails are registered | startup |

### The SoC

| Case | Property | Record |
|---|---|---|
| `fuses.words` | the fuse driver reads the machine's fuse words | fuses |
| `fuses.revision` | the kernel names the unit's silicon revision | fuses |
| `thermal.binds` | the thermal driver binds on the calibration word and reports a temperature | fuses |
| `thermal.warmer` | a warmer die, set on the machine, reads warmer | fuses |
| `pd.on-when-used` | the graphics supply is switched on through the power controller while a core is used | power |
| `pd.off-when-idle` | off when neither graphics core is used, on again for the next use | power |
| `pd.untouched-off` | no graphics core register is touched while its supply is off | power |
| `timers.isolated-wake` | a thread alone on core 3 at real-time priority, sleeping one period at a time, wakes on time | timers |
| `probing.kprobe` | a kprobe event counts a function's calls through tracefs and the kernel goes on | probing |
| `probing.tracers` | the function tracer and the latency tracers are offered | probing |

### The watchdog and resets

| Case | Property | Record |
|---|---|---|
| `wdt.boot-handover` | a watchdog running at entry is kept alive until opened, for at most 30 s | new |
| `wdt.reset` | kicks that stop reset the machine one period later | watchdog |
| `panic.restart` | a panic restarts the machine 10 s later | recovery |
| `ramoops.console` | the recovery kernel keeps the console of the boot before in the tree's ramoops region | recovery |

### NAND

| Case | Property | Record |
|---|---|---|
| `nand.identify` | gpmi-nand names the chip as the deck's part and sizes it | nand |
| `nand.partitions` | the tree's partitions exist, read-only where the tree says | nand |
| `nand.bad-block` | the block the image marks bad is found bad | nand |
| `nand.raw` | raw pages read are the image's bytes in the driver's arrangement | nand |
| `nand.dma` | mxs-dma binds to the APBH model, which refuses nothing | dma |
| `nand.ecc-erased` | a blank page reads as erased | nand_ecc |
| `nand.ecc-layout` | a page written with correction is where the layout puts it, a parity after each block | nand_ecc |
| `nand.ecc-corrects` | up to eight flipped bits a block come back corrected and counted | nand_ecc |
| `nand.ecc-uncorrectable` | nine in a block is an uncorrectable page, counted | nand_ecc |
| `nand.fault-program` | a program that fails part way gives the writer an error | nand_faults |
| `nand.fault-busy` | a chip that stays busy is a timed-out read; after a reset it answers | nand_faults |
| `nand.fault-ubi-bad` | a block whose program and erase fail under UBI is marked bad | nand_faults |

### The microcontroller links (mculink)

| Case | Property | Record |
|---|---|---|
| `link.nodes` | the five nodes exist, one per microcontroller, bound to mculink | devices |
| `link.polled-rate` | the polled two are asked every 2 ms, never faster | link_receive |
| `link.gated-idle` | a gated device with its line idle is not clocked | link_receive |
| `link.zeros-first` | zeros of the longer length until the first write, then the written frame on every transfer | link_receive |
| `link.changes-only` | a reply equal to the last delivered is not delivered; one after every open and after not answering | link_receive |
| `link.record` | a record is the header and exactly the read length, next in sequence, stamped | link_receive |
| `link.calls` | poll, a short buffer and a wrong-length write behave as the spec says | link_receive |
| `link.send-polled` | a frame for a polled device goes out with its next transfer and stays | link_send |
| `link.send-gated` | a frame for a gated device waits for its line and goes out when it comes | link_send |
| `link.ready-timeout` | a line that never comes is "not answering" after 500 ms, and other devices go on | link_send |
| `link.writable` | while a frame waits the node is not writable and a non-blocking write is refused | link_send |
| `link.sequence` | 310 distinct frames written without blocking reach the far end once each, in order, with a reader beside | link_sequence |
| `link.state` | not answering and answering again are state records, in order with the frames | link_receive |
| `link.first` | the debugfs record of the first transfers holds them in its format | new |
| `link.spidev` | handed to spidev, bytes cross both ways and the shared bus's chip selects keep its two devices apart | wire |
| `power.switch-level` | the switch file reads `unknown` before a good reply, then `on` and `off` from byte 27 | power_switch |
| `power.switch-key` | switching off is one press of KEY_POWER; on raises none | power_switch |
| `power.outputs` | the outputs call puts the running and wound-down frames on the link, and reads back | outputs |
| `power.off` | a power-off with the switch off sends the last frame and the machine shuts down | power_switch |
| `power.off-switch-on` | a power-off with the switch on restarts the machine, with the driver's line and no panic | new (zlktr-xz's `restart`) |

### Display, input, sound, USB, network

| Case | Property | Record |
|---|---|---|
| `display.bound` | the IPU, the LDB and the panel's backlight bind | display |
| `display.scanout` | a mode set and a frame reach the IPU's scan-out | display |
| `display.vblank` | the flip event's sequence rises by one a flip, at the panel's rate | frames |
| `touch.reports` | a touch set on the model reports X, Y and pressure as set | touch |
| `touch.release` | a release reports BTN_TOUCH 0 (and the full-pressure report before it, as the driver does) | touch |
| `leds.panel` | every LED the tree names exists, starts off, and drives its line high when lit | leds |
| `sound.card` | the deck's card binds with its two links | audio |
| `sound.playback` | a stream played reaches the link's far end | audio |
| `sound.capture` | the record input is captured from the far end | ring_probe |
| `sound.clock-stopped` | a link whose clock stops suspends its stream | clock_stopped |
| `usb.hub` | the hub driver releases the hub; 0451:8027 at high speed | new |
| `usb.stick` | a stick behind the hub is a disk at high speed; pulled and plugged again | new |
| `usb.midi-host` | a MIDI device behind the hub is a raw MIDI node, bytes both ways (`kernel.usb-midi`) | new |
| `net.fec` | the FEC comes up on its fixed link and passes packets | new |

Not the kernel's, and left with zlktr-xz: what the supervisor and the deck program do (start and
stop, the heartbeat as the program runs it, the stick's configuration, identity, the screen's
content, lanes, timing of the program's own threads). Display hand-over from the loader is
uboot's case, through its own route.

## Order

1. The harness: the runner, the initramfs, one boot, `boot.cmdline` and `drivers.bound`.
2. The link cases and `power.*`: the kernel's own driver, and the far ends zlktr-xz's runner
   already drives.
3. NAND, the watchdog and resets, the SoC.
4. Display, input, sound, USB, network.
Each group, once it passes, is run on every key before it is handed over.
