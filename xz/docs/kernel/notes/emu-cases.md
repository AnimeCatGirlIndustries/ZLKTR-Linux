# The kernel's own emulator cases

The owner's decision, 2026-11-22: the kernel carries its own cases on the emulator, granular,
one property each, run on a key before it is handed to zlktr-xz. zlktr-xz's `test-deck` checks
what its programs need of the kernel, not the kernel itself. This note is how the cases are
made and what each checks; the task is `kernel.emu-cases`.

    uv run --project xz xzemu KEY [CASE...] [--wait SECONDS] [--list]

Every case, or the named ones (a name, or a group such as `link` or `nand.ecc`). One `PASS` or
`FAIL` line a case with what it read, then the counts, the host's load at the start and the
time taken; exit 0 only if every case passed. `--wait` queues that long for the emulator
lease, which xz-emu takes itself (`XZII_HOLDER` names the holder). `--list` names every case
with its property.

## The shape

| Piece | What it is |
|---|---|
| Where | `xz/tests/emu/` in this repository: outside the key (like `xz/tests/`), so a case changes without a new kernel. `xzemu/` is the runner and the cases (a console script of `xz/pyproject.toml`), `guest/` the test root's own sources |
| What it boots | a key's `utility` variant (`zImage`, `imx6q-xdj-xz-emu.dtb`), and for `ramoops.console` the `recovery` variant, taken from the store through `xzk` (in-process, after the consumer's checks), so a store filled by `xzk fetch` works the same. The machine is xz-emu's, by `xz-emu direct` (the checkout beside the main checkout, or `$XZ_EMU`), with the cases' own NAND image: a blank chip with known pages and one block marked bad the maker's way in `bb1` |
| The guest | the test root, built here and cached by the hash of its inputs in `xz/.cache/xzemu/` (below). No root of zlktr-xz's and no deck program: a case that needs the program's behaviour is zlktr-xz's |
| Reaching the guest | the root's command agent on port 22, which xz-emu forwards: one shell command a connection, its output and exit status back. No login and no keys: it exists only in this root, on the emulator's user network |
| The far ends | each case drives what it names of the machine: the five microcontrollers' sockets, the power controller's reply, the sound path's socket and `/machine/sound`, the touch controller, the NAND chip's cells and faults, the stick and the MIDI device on the hub, registers read over QMP |
| What is read from where | what a device is (labels, buses, lines, partitions, LEDs, rails, the touch plate) from the tree the machine boots; the link lengths from the driver's own line at binding; the outputs call's frames from the key's `link.zig`; the fuse words and the revision from the machine's registers. Nothing restates another project's tables |
| A case | one property, one name, pass or fail with what it read. The utility cases share one boot and run in a fixed order, each leaving the machine as it found it; the cases that end a run of the kernel (`cases/resets.py`) come last and each starts the machine again |
| A run | every case takes about 2.5 minutes on the development host. A run directory under `xz/.cache/xzemu/runs/` is removed when its cases pass and kept, without its NAND image, when one fails |

## The test root

| Part | What it is, and how it is pinned |
|---|---|
| BusyBox | Alpine's `busybox-static` 1.38.0-r9 for armv7 (`https://dl-cdn.alpinelinux.org/alpine/v3.25/main/armv7/busybox-static-1.38.0-r9.apk`), a static PIE built with musl, checked against the SHA-256 in `xzemu/guest.py` before anything of it is used. A published binary of a stated version, with the applets the cases use (`mount`, `ifconfig`, `route`, `nanddump`, `nandwrite`, `od`, `base64`, `dd`, `nc`, `poweroff`, `reboot`) and no build of our own to keep. A new revision is a new pin, URL and SHA-256 together |
| `xzt` | `guest/xzt.zig`, one static program built with `~/.local/bin/zig` for `arm-linux-musleabihf`, a verb for each thing a shell cannot do: the agent; the link nodes (records, writes, poll, the short read, the second reader, the 310-frame sequence); the outputs call; device events; input events; a spidev transfer; UBI volumes and direct writes; sleeps pinned and `SCHED_FIFO`; the watchdog; a DRM mode set and page flips; flips against the IPU's buffer-ready and current-buffer bits read through `/dev/mem`, at rest, with the display's interrupt thread kept from running, and after the interrupt was off (the same verb is the probe run on the unit); a PCM stream by ALSA's ioctls |
| `init` | `guest/init`: the file systems (proc, sys, devtmpfs, tmpfs, debugfs, tracefs, pstore), `10.0.2.15` on `eth0` with `10.0.2.2` as the way out (QEMU's user network), the agent. It exits when `/tmp/panic` exists, which panics the kernel: the panic case's way in, since the kernel has no sysrq |

## The cases

### Boot and the tree

| Case | Property |
|---|---|
| `drivers.release` | without booting: every device the deck's tree enables has a driver in the release variant, or is listed with why (the variant's `drivers.json`, which `xz/drivers.py` writes at the build) |
| `config.variants` | without booting: every variant's configuration has what every consumer relies on (`IO_URING`, `SIGNALFD`, no `MODULES`, no `ATAGS`, `PANIC_TIMEOUT=10`, `WATCHDOG_HANDLE_BOOT_ENABLED`) |
| `boot.cmdline` | the machine starts on the emulator tree's own `/chosen/bootargs`, with no word from anywhere else; `/proc/cmdline` equals it |
| `boot.tree` | the running tree's compatible and model are the emulator tree's |
| `boot.log-clean` | no kernel line at warning level or above, except those listed with why (`kernel.log-warnings`); listed: the bad block the cases' image marks |
| `drivers.bound` | every device the emulator tree enables is bound, except those listed with why |
| `pmic.binds` | the PF0100 driver binds and a regulator of its device is registered for every rail the tree names |
| `pmic.unused-off` | after the regulator core's sweep (30 s after start) a rail the tree keeps (`regulator-always-on`) is on and a rail it does not keep is off, wherever the driver can switch it: the rails that feed nothing on the board are not left running |
| `gpio.names` | every line the tree names (`gpio-line-names`) carries that name in the kernel, on that bank and at that offset (read through the GPIO character device) |

### The microcontroller links (mculink) and the power controller

| Case | Property |
|---|---|
| `link.nodes` | the five nodes exist, one per microcontroller, bound to mculink |
| `link.polled-rate` | the polled two are asked every 2 ms, never faster (the count against the machine's clock, and the shortest gap in the driver's record of first transfers) |
| `link.gated-idle` | a gated device with its line idle is not clocked |
| `link.zeros-first` | zeros of the longer length until the first write, then the written frame on every transfer |
| `link.changes-only` | a reply equal to the last delivered is not delivered; one after every open and after not answering |
| `link.record` | a record is the header and exactly the read length, next in sequence, stamped |
| `link.calls` | poll, a short buffer and a wrong-length write behave as the spec says |
| `link.send-polled` | a frame for a polled device goes out with its next transfer and stays |
| `link.send-gated` | a frame for a gated device waits for its line and goes out when it comes |
| `link.ready-timeout` | a line that never comes is "not answering" after 500 ms, and other devices go on |
| `link.writable` | while a frame waits the node is not writable and a non-blocking write is refused |
| `link.sequence` | 310 distinct frames written without blocking reach the far end once each, in order, with a reader beside |
| `link.state` | not answering and answering again are state records, in order with the frames |
| `link.first` | the debugfs record of the first transfers holds them in its format |
| `link.spidev` | handed to spidev, bytes cross both ways, a gated line asserts while bytes wait, and the shared bus's chip selects keep its two devices apart; given back, one device event each |
| `power.switch-level` | the switch file reads `on` and `off` from byte 27 after a fresh binding; the switch back on, the controller starts the machine again and it reads `on` (`unknown` cannot be held from the far end: the controller's every reply passes its check) |
| `power.switch-key` | switching off is one press of KEY_POWER and nothing more while it stays off; the switch back on, the controller starts the machine again |
| `power.outputs` | the outputs call puts the running and wound-down frames on the link, and reads back; it wants a node open for writing, 0 or 1, and the power controller's node |
| `power.off-switch-on` | a power-off with the switch on restarts the machine, with the driver's line and no panic |
| `power.off` | a power-off with the switch off sends the last frame and the machine shuts down |

### NAND

| Case | Property |
|---|---|
| `nand.identify` | gpmi-nand names the chip as the deck's part and sizes it |
| `nand.partitions` | the tree's partitions exist, at its offsets and sizes, read-only where the tree says |
| `nand.bad-block` | the block the image marks bad is found bad |
| `nand.raw` | raw pages read are the image's bytes in the driver's arrangement |
| `nand.dma` | mxs-dma binds to the APBH model, which refuses nothing |
| `nand.ecc-erased` | a blank page reads as erased |
| `nand.ecc-layout` | a page written with correction is where the layout puts it, a parity after each block |
| `nand.ecc-corrects` | up to eight flipped bits a block come back corrected and counted |
| `nand.ecc-uncorrectable` | nine in a block is an uncorrectable page, counted |
| `nand.fault-program` | a program that fails part way gives the writer an error |
| `nand.fault-busy` | a chip that stays busy is a timed-out read; after a reset it answers |
| `nand.fault-ubi-bad` | a block whose erase and a page's program fail under UBI is marked bad, and UBI keeps the data. The faults persist (`times=always`): the erase on the whole block, the program on the page the write goes to, so the result does not depend on UBI's pending work and the bad-block mark can still be written |

### The SoC

| Case | Property |
|---|---|
| `fuses.words` | the fuse driver reads the machine's 128 fuse words, as its shadow registers hold them |
| `fuses.revision` | the kernel names the silicon revision the machine's revision word gives |
| `thermal.binds` | the thermal driver binds on the calibration word and reports the temperature its formula gives |
| `thermal.warmer` | a warmer die, set on the machine, reads warmer, and cools again |
| `pd.on-when-used` | the graphics supply is switched on through the power controller while a core is used (its device held active) |
| `pd.off-when-idle` | off when neither graphics core is used, on again for the next use |
| `pd.untouched-off` | no graphics core register is touched while its supply is off |
| `timers.isolated-wake` | a thread alone on core 3 at real-time priority, sleeping one period at a time, wakes on time |
| `irq.threads-placed` | every interrupt thread may run only where the kernel's interrupts are sent (the command line's `irqaffinity`), the threads of a chained domain's interrupts included: none on the isolated processor |
| `probing.kprobe` | a kprobe event counts a function's calls through tracefs and the kernel goes on |
| `probing.tracers` | the function tracer and the latency tracers are offered |

### The watchdog and resets

| Case | Property |
|---|---|
| `wdt.reset` | kicks that stop reset the machine one period later |
| `panic.restart` | a panic restarts the machine 10 s later |
| `ramoops.console` | the recovery kernel keeps the console of the boot before in the tree's ramoops region |

### Display, input, sound, USB, network

| Case | Property |
|---|---|
| `display.bound` | the IPU, the LDB and the panel's backlight bind |
| `display.scanout` | a mode set and a frame reach the IPU's scan-out |
| `display.vblank` | a client that flips at every event is shown a frame a refresh: 60 flips, the event's sequence rising by one a flip, the events a frame apart and as far apart in time as their sequence says. A flip the client itself asked for more than half a frame after the event before it is not held against the kernel; more than six and the run says nothing |
| `display.flip-taken` | a flip's event does not come before the IPU takes the flip's buffer: the channel's buffer-ready bits, read from the IPU's registers through `/dev/mem` after the event, are never seen set more than a quarter of a frame after it (the IPU takes a buffer 0.48 ms after the frame's end). 20 flips at rest, and 20 asked just after a frame's end whose interrupt thread has not yet run: every processor it may run on is kept busy above it until after the flip, and the flip is a commit made in the case's own thread. A held flip the case came to ask too late made no race and is void; most must make it |
| `display.flip-starved` | the same with the interrupt thread kept from running across two frames' ends, the flip asked after the second: 10 flips |
| `display.flip-idle` | the first flip after the display's interrupt was off: 10 flips, each after 400 ms of nothing with DRM's vblank-off delay at 50 ms for the case. A frame's end from that time is not taken for one that followed the flip |
| `backlight.levels` | the backlight's levels rise with the light, the PWM's duty falling: with the display on the default level is a sample of 846 of 1320 counts (64 %, stock's setting 3), the top level a duty of nothing, level 10 a sample of 1266 (96 %, stock's dimmest); level 0 is the PWM off and the enable line low |
| `touch.reports` | a touch set on the model reports X, Y and pressure as set |
| `touch.release` | a release reports BTN_TOUCH 0 with pressure 0, after at most one report from the reading it fell inside: xz-emu's touch changes at once, so that reading's four conversions straddle it and its pressure is anything up to the full (seen 3300 and 1944) |
| `leds.panel` | every LED the tree names exists, starts off, and drives its line high when lit |
| `sound.card` | the deck's card binds with its two links |
| `sound.playback` | a stream played reaches the link's far end, on each link |
| `sound.capture` | the record input is captured from the far end |
| `sound.clock-stopped` | a link whose clock stops suspends its stream |
| `usb.hub` | the hub driver releases the hub; 0451:8027 at high speed |
| `usb.stick` | a stick behind the hub is a disk at high speed; pulled and plugged again |
| `usb.midi-host` | a MIDI device behind the hub is a raw MIDI node, bytes both ways (`kernel.usb-midi`) |
| `net.fec` | the FEC comes up on its fixed link and passes packets |

### Not built

| Case | Property | Why |
|---|---|---|
| `wdt.boot-handover` | a watchdog running at entry is kept alive until opened, for at most 30 s | `xz-emu direct` starts the kernel with the watchdog stopped, and a reset stops it with everything else: a kernel entered with it running needs a loader that leaves it running, or a kexec from the utility kernel (`kexec_load` with segments of its own; 32-bit ARM has no `kexec_file_load`). `kernel.emu-boot-handover` |

Not the kernel's, and left with zlktr-xz: what the supervisor and the deck program do (start and
stop, the heartbeat as the program runs it, the stick's configuration, identity, the screen's
content, lanes, timing of the program's own threads). Display hand-over from the loader is
uboot's case, through its own route.

## On key d69f3a77

`d69f3a776058…`, 2026-12-05, every case, on xz-emu `1a48cc9` (its IPU takes a flipped buffer
0.48 ms after the frame's end, as the unit's does): 70 passed and 1 failed in 220 s, the
host's load 3.7 at the start. The failure is `boot.log-clean`: five lines at warning or above.
Four are of the kinds `kernel.log-warnings` names from the unit (the L2 cache's aux control,
two `usb_phy_generic` dummy supplies, kernel memory protection not selected); the fifth is
`ci_hdrc ci_hdrc.0: no supported roles`, from the ChipIdea controller whose device port the
machine does not model (`drivers.bound` lists it). That task settles them.

What the display and interrupt cases show on other keys, against the same xz-emu:

| Key | What it is | Cases that fail |
|---|---|---|
| `e2ce2909918f` | no change for the flip event | `display.flip-taken` (19 or 20 of 20 held flips early), `display.flip-starved` (9 or 10 of 10), `display.flip-idle` (6 to 9 of 10), `irq.threads-placed` (6 of 28 threads allowed on processors 0-3) |
| `b430ae7172f1` | the first change, which halved the rate on the unit | `display.vblank` (55.2 frames a second, seven flips taking two refreshes), and the flip cases. On xz-emu's earlier model, which took the buffer with the end-of-frame interrupt, every case passed on it |
| `488803d9aad8` | the flip changes without the interrupt core's | `irq.threads-placed` |

These are timing cases on an emulated machine: on a host busy enough to keep the guest from
running they can fail on any key (a start-line load above about 6 has done it). The flip cases
therefore go by readings, a ready bit seen set too long after the event and not the time
the case came to look, and set aside a held flip they came to ask too late; `display.vblank`
sets aside a flip its client asked late. On the unit the same probe needs none of that: its
times repeat to within microseconds (kernel spec, Page flips).
