# The kernel's own emulator cases

The owner's decision, 2026-11-22: the kernel carries its own cases on the emulator, granular,
one property each, run on a key before it is handed to zlktr-xz. zlktr-xz's `test-deck` checks
what its programs need of the kernel, not the kernel itself. This note is how the cases are
made and what each checks; the task is `kernel.emu-cases`.

    uv run --project xz xzemu KEY [CASE...] [--changed BASE] [--list]

Every case, or the named ones (a name, or a group such as `link` or `nand.ecc`), or those that the
files changed since BASE need ([Targeted runs](#targeted-runs)). One `PASS` or
`FAIL` line a case with what it read and its host seconds, then the counts, the host's load at the start and the
time taken; exit 0 only if every case passed. A machine starts at once,
whatever else runs. `--list` names every case with its property.

## The shape

| Piece | What it is |
|---|---|
| Where | `xz/tests/emu/` in this repository: outside the key (like `xz/tests/`), so a case changes without a new kernel. `xzemu/` is the runner and the cases (a console script of `xz/pyproject.toml`), `guest/` the test root's own sources |
| What it boots | a key's `utility` variant (`zImage`, `imx6q-xdj-xz-emu.dtb`), and for `ramoops.console`, `usb.stick-recovery`, `touch.recovery`, `link.recovery`, `leds.recovery` and the kexec cases the `recovery` variant (`kexec.round` the `release` too), taken from the store through `xzk` (in-process, after the consumer's checks), so a store filled by `xzk fetch` works the same. The machine is xz-emu's, by `zlktr-emu direct` of the build the cases are written against: the tag `EMU_TAG` in `xzemu/cli.py` (`v20270102-1`, xz-emu `4064313`: the pads' registers kept over every reset but a power-on, the power controller's far end named `erp`, the acknowledgement between a guest's program and a case, `asked` and `done`, and the machine's clock over the monitor, `clock-ns` and the mark, the counted start, and on a counted start the bound on a round of the processors' turns, `round-ns`), taken from the emulator's store (`$ZLKTR_BUILD_DIR/emulator/<tag>/`), which keeps every tag; a run refuses to start if the tag is not there. `$ZLKTR_EMU_DIR` names a checkout or worktree to use instead, for work on the emulator itself. The run's first line says which build it is and each machine's line the commit its QEMU was built from. A new tag is a change of `EMU_TAG`, with the cases it moves. The machine has the cases' own NAND image: a blank chip with known pages and one block marked bad the maker's way in `bb1` |
| The guest | the test root, built here and cached by the hash of its inputs in `xz/.cache/xzemu/` (below). No root of zlktr-xz's and no deck program: a case that needs the program's behaviour is zlktr-xz's |
| A guest's program beside a case | where a case acts on something a guest's program has open (touch, the power switch's key, MIDI, the display held on, a jog's replies, a poll, a node held open), the program asks and the case answers, by the machine's `asked` and `done` (`Asking` in `cases/links.py`, `xzt ask` and the verbs' `asked`): neither has a fixed time to be ready in. An event is waited for up to 60 s of the guest's; a request not answered in that is said with both numbers |
| Reaching the guest | the root's command agent on port 22, which xz-emu forwards: one shell command a connection, its output and exit status back. No login and no keys: it exists only in this root, on the emulator's user network |
| The far ends | each case drives what it names of the machine: the five microcontrollers (below), the sound path's socket and `/machine/sound`, the touch controller, the NAND chip's cells and faults, the stick and the MIDI device on the hub, registers read over QMP |
| What is read from where | what a device is (labels, buses, lines, partitions, LEDs, rails, the touch plate) from the tree the machine boots; the link lengths from the driver's own line at binding; the mute call's frames from the key's `link.zig`; the fuse words and the revision from the machine's registers. Nothing restates another project's tables |
| A case | one property, one name, pass or fail with what it read. The utility cases share one boot and run in a fixed order, each leaving the machine as it found it; the cases that end a run of the kernel (`cases/resets.py`) come last and each starts the machine again |
| Time | no case asserts or reports a time of the host's clock: the host's clock only ends a wait on a machine that is hung (`HUNG_S`), stopped or not answering its monitor (`QMP_S`), or a try that is made again. A time is the guest's own (its uptime, a console line's stamp, a tool's stamp) or the machine's: `reset-ns` and the controller's `mute-changes` are exact; `clock-ns` (`Machine.clock`) is never ahead and, on a counted machine, behind, so it serves only as a time no earlier than the read; `Machine.mark` is a time known on both sides, and `Machine.uptime_at_zero` places the guest's uptime on the machine's clock between two marks, with its width. A machine is on the emulator's counted clock and takes one of the emulator's places; no option starts one on the host's clock (the readings below that compare the two were taken while there was one). A case's delay is the machine's (`Machine.passes`: a mark, then `clock-ns` until that much has passed), and so is the limit on a guest command (`Machine.sh`, `Machine.limit`: the machine's seconds while its clock moves, never fewer than the host's and, the clock's reading being behind, fewer than the machine's by that lag: a limit, not a measure; the host's alone for a stopped or hung machine). A try at a guest that may be starting is the longer of 1 s of the machine's and 5 s of the host's, every one alike, so a start is told within one try however slow it was (`Machine.wait_agent`: the agent's first answer, the switch's new boot; it ends at a kernel's panic and at the process's end). The host's sleeps left are polls where the machine may be stopped or about to be (a power-off, the stopped clock of `machine.mark`). Every other wait ends by the same limit: a polling loop (`Machine.until`), a boot (`BOOT_S`), a reset (`RESET_S`), a frame or a count at a far end (`find_transfer`, `recv`, `far_reaches`), and `drain`'s quiet is the machine's. So a loaded host makes a case slower and does not end its wait early; how often a loop asks is the host's, and says nothing. No case names the host's clock (a host test). A wait for the guest's uptime (`Machine.wait_uptime`) is a poll: hung only when the uptime stands for `HUNG_S`. `clock-ns`, the mark and the counted start (the emulator's own `--counted`) are the emulator's from `v20261226-1`, `round-ns` from `v20261226-2`. An emulator checkout older than `v20261226-1`, named by `$ZLKTR_EMU_DIR`, does not start |
| Uncovered | `backlight.levels`: that the trim comes before the enable line, and the gap between them, are shown only when a poll catches the PWM still off and the line still low; read 2026-12-26 on both clocks the line was already high when the PWM was found on, so the case then bounds only how late the line was, or says the gap was not measured. The property needs the machine's own stamps of the two events (the PWM's enable and the line's change, as the power controller's `mute-changes` is for the mute): an emulator change, not made |
| A run | every case takes about nine and a half minutes on a quiet development host, and up to twenty beside other sessions' machines. A run directory under `xz/.cache/xzemu/runs/` is removed when its cases pass and kept, without its NAND image, when one fails |

## Targeted runs

A change to a driver runs the cases of what it touches, a few minutes of them; a change that
reaches further (a device tree, a configuration, `kernel/`, the clocks, the build, the harness) runs
every case, and so does every key before it is qualified. From this
repository's root:

    ../tools/env uv run --locked --project xz xzemu KEY --changed origin/xdj-xz/7.3

KEY is the build of this checkout's commit, and is refused if it is not: another tree's key, or a
change of the kernel that is not committed and so is in no build. A change of the harness alone keeps
the key. The run starts with a line for each changed file, saying what
it chose and by which row, and the groups it runs; a run that is not the whole set ends by saying so
and naming the groups that were not run. The report of a landing names the groups that ran. Cases
named on the command line run beside the chosen ones. A change that needs no machine (notes, host
tools) starts none; a BASE since which nothing has changed ends 1.

The rows are `ROWS`, `NONE` and `EVERY` in `xz/tests/emu/xzemu/changed.py`, the one copy: a file
takes the longest prefix that names it. A file of cases chooses its own cases and those of the files
that use it. A file that nothing names chooses every case, and fails CI: `python -m xzemu.changed`
reads the list of files this fork changes against v7.3.4 and wants each one placed. Beside any
row's cases run `boot.log-clean`, `drivers.bound` and `irq.threads-placed`: a warning, a device left
unbound or a thread out of place can come of any driver. `config`, `machine` and `timers` are in no
row: they show the build as a whole, and run with every case. The device trees and the configurations choose every case although a change there is
often small, because what it reaches cannot be told from the file's name.

What each row catches was tried once with one deliberate fault in one of its files (2026-12-27; three
throwaway kernels of 11, 9 and 4 faults, v20261226-2, the cases the table then picked for all of a
kernel's faults together). One fault shows that the row's cases reach the file, not that they would
find every fault in it: the outputs in the GPIO and pin controller rows (`leds`, `backlight`, `touch`, `power`), the
graphics cores' supply (`pd`), the warm restarts of the watchdog's row and the three cases beside
every row were added by reading, after it; of these only `drivers.bound` has been shown to catch a
fault of a row it was added to (the fuse words').

| Row | The fault | Caught by |
|---|---|---|
| `drivers/misc/mculink/` | a record's sequence number with its lowest bit turned | `link.record`, `link.state` |
| `drivers/mtd/` | corrected bits not counted | `nand.ecc-corrects` |
| `drivers/gpu/` | a flip's event not held for the frame's end after it | `display.flip-taken`, `display.flip-starved` |
| `include/video/imx-ipu-v3.h` | two of the IPU's interrupt numbers exchanged | `display.vblank` and the three `display.flip` cases, which could not set a mode or flip (EBUSY): they failed before their own property |
| `drivers/video/backlight/` | half the level | `backlight.levels` |
| `drivers/pwm/` | half the sample written | `backlight.levels` |
| `sound/` | the stopped clock not said; a byte short of every MIDI message received | `sound.clock-stopped`; `usb.midi-host` |
| `drivers/hid/` | relative motion's sign turned | `usb.pointer` |
| `drivers/input/` | evdev drops a key's release | `usb.keyboard`, `usb.pointer`, `power.switch-key`, `touch.release` |
| `drivers/pinctrl/` | a drive bit turned in every pad | `pads.as-tree` |
| `drivers/gpio/` | line names one line off | `gpio.names` |
| `drivers/leds/` | never lit | `leds.panel` |
| `drivers/thermal/` | 5 degrees too warm | `thermal.binds` |
| `drivers/nvmem/` | each fuse word read from its neighbour | `fuses.words`, `thermal.binds`, `thermal.warmer`, `drivers.bound` |
| `drivers/net/` | outgoing connection requests dropped | `net.fec` |
| `drivers/watchdog/` | three times the period | `wdt.reset` |
| `fs/pstore/` | a panic's record written empty | `panic.restart` |
| `drivers/regulator/` | the LDOs' enable bit wrong | `pmic.unused-off`, by VGEN5 in the chip's registers. It passed while it read only the driver's own word for a rail, which is wrong with it; run again on the same kernel, alone, after it was changed |
| `drivers/power/reset/` | the SoC's own power-off does nothing | **nothing**: the power controller cuts the supply, on the deck too, so nothing here depends on that driver (`ramoops.console`, which the row picks, was not run on this kernel). No case covers `syscon-poweroff.c`, and a run for a change to it says so; the restart words' two drivers have `restart.modes` |
| `drivers/spi/` | one bit turned in every word received | nine of the `link` cases, `power.switch-level`, `power.switch-key`, the two `power.mute` and the two `power.off` cases |
| `drivers/dma/` | the SDMA moves half of each period; the APBH's is 4 bytes short | `sound.playback` (`sound.capture` passed with it: it does not show the size of a period); every `nand` case, `nand.dma` by the refusals counted, the others because the chip was never identified: they failed before their own property |
| `drivers/usb/` | the hub not released | `usb.hub`; the four other `usb` cases there were then, which had no hub: they failed before their own property |

A case's line ends with its host seconds, and the line of counts with the host's load at the start
and the run's seconds: what the run cost, never what a case claims. Every case on one counted machine, beside
other sessions' machines (key 5673a1b1): 932 s, about 730 s of it work, before `pmic.unused-off` was
moved to the end of its boot; 631 s, 513 s of it work, after. That case waits for the guest's 36th
second, and took 90 s when it ran early and 1 s behind the others. One run each, and the host was not
equally busy: the rest of the difference is not the move's. The longest that remain are
`panic.restart` (71 s), `power.mute-open` (33 s), `wdt.reset` and `power.starting-frame` (30 s each);
the first three wait out the kernel's own delays or start the machine cold, which is the property.

Not built: `--machines N`, every case over N machines at once. Machines start at once and wait for
no other, and who starts them chooses how many ([the emulator](../../../../../docs/development/emulator.md),
which has what four at a time cost). The cases that end a boot stay together on one
machine, in their order; the rest are dealt by their host seconds, whole groups. It is shown by a
host test that deals every case once, and by the whole set passing at N of 1 and 2.

## The microcontrollers' far ends

xz-emu's five microcontrollers are models of their firmware, as
[the mculink spec's file a link](../../mculink/spec/README.md#purpose) states it: each answers by
itself, with its own reply and its own check. A case can no longer put bytes of its choosing
on a link, and does not need to. What it has instead:

| What | How | In `xzemu` |
|---|---|---|
| A microcontroller's inputs | a whole reply written to its socket stands as its inputs (keys, counts, the switch): the power controller's 36 bytes, the mixer's 96, a jog's 148; never part of one. The model answers with them in a reply whose state bits and check are its own. The panel has no inputs: its reply is the echo of the last frame it accepted | `Machine.send`; `links.reply`, `jog_reply`, `on_wire`, `panel_echo` |
| What the SoC sent | read from the socket: a polled microcontroller's frame when it differs from the one before; the mixer's and the jogs' every transfer, whole | `Machine.recv`, `find`, `forget`; `links.distinct` cuts it into frames |
| What the model made of it | over the monitor, `/machine/mcu-<label>`: `periods` (transfers seen), `accepted` and `refused` (frames whose check passed and failed there), and its states (the mixer's `prepared` and `state`, the power controller's `supply` and `last-frames`) | `Machine.far`, `far_reaches` |
| A frame a microcontroller accepts | the write length with its check, byte 0 zero (the mixer's and the jogs' standby and test requests are there, and the mixer's are left only by its reset), told apart by a byte the firmware does nothing lasting with | `links.good` |

The mixer's and the jogs' ready lines are low but while a frame is processed, on the model as
on the deck, so the driver clocks them without pause and their sockets are never quiet. No
wait in the harness is without a bound: `Machine.drain` waits for quiet only on the sockets
that speak on a change, a second at most; the monitor and the sockets have time-outs; a wait
for the far end is a wait for a count over the monitor. A case fails with a message; it does
not hang.

A reader starts from its open: the state, then the next good reply, whatever was queued
before. The number of that first reply counts those queued since the binding, so it is 1 where
one was. A case that acts for a reader waits until the reader's program asks (`Asking` in
`links.py`) or, where it does not ask, until the node is open (`reader`: the open file, seen in
`/proc`), since what comes before is passed over.

## The test root

| Part | What it is, and how it is pinned |
|---|---|
| BusyBox | Alpine's `busybox-static` 1.38.0-r9 for armv7 (`https://dl-cdn.alpinelinux.org/alpine/v3.25/main/armv7/busybox-static-1.38.0-r9.apk`), a static PIE built with musl, checked against the SHA-256 in `xzemu/guest.py` before anything of it is used. A published binary of a stated version, with the applets the cases use (`mount`, `ifconfig`, `route`, `nanddump`, `nandwrite`, `od`, `base64`, `dd`, `nc`, `poweroff`, `reboot`) and no build of our own to keep. Taken from the build store's `apk/<SHA-256>.apk` if it is there, then from the address; a copy in the store with another hash is said and the address tried, and the run refuses, naming the hash and both places, only when the address fails too. The address answered 404 on 2026-12-25, the mirror then listing only r13, so the store's copy, placed there by hand, is what a new checkout runs from: a download is kept in the checkout's cache and not put in the store. A new revision is a new pin, URL and SHA-256 together |
| `xzt` | `guest/xzt.zig`, one static program built with `~/.local/bin/zig` for `arm-linux-musleabihf`, a verb for each thing a shell cannot do: the agent; the link nodes (records, writes, poll, the short read, the second reader, the 310-frame sequence, the burst of writes that never waits); the mute call; device events; input events; a spidev transfer; UBI volumes and direct writes; a raw MIDI read; the request to a case and the wait for its answer (on the emulated machine only); sleeps pinned and `SCHED_FIFO`; the watchdog; a DRM mode set and page flips; flips against the IPU's buffer-ready and current-buffer bits read through `/dev/mem`, at rest, with the display's interrupt thread kept from running, and after the interrupt was off (the same verb is the probe run on the unit); a PCM stream by ALSA's ioctls |
| `init` | `guest/init`: the file systems (proc, sys, devtmpfs, tmpfs, debugfs, tracefs, pstore), `10.0.2.15` on `eth0` with `10.0.2.2` as the way out (QEMU's user network), the agent. It exits when `/tmp/panic` exists, which panics the kernel: the panic case's way in, since the kernel has no sysrq |

## The cases

### Boot and the tree

| Case | Property |
|---|---|
| `drivers.release` | without booting: every device the deck's tree enables has a driver in the release variant, or is listed with why (the variant's `drivers.json`, which `xz/drivers.py` writes at the build) |
| `config.variants` | without booting: every variant's configuration has what every consumer relies on (`IO_URING`, `SIGNALFD`, no `MODULES`, no `ATAGS`, `PANIC_TIMEOUT=10`, `WATCHDOG_HANDLE_BOOT_ENABLED`, `KEXEC`, `SYSCON_REBOOT_MODE`, `TOUCHSCREEN_TSC2007`) |
| `boot.cmdline` | the machine starts on the emulator tree's own `/chosen/bootargs`, with no word from anywhere else; `/proc/cmdline` equals it |
| `boot.tree` | the running tree's compatible and model are the emulator tree's |
| `boot.log-clean` | no kernel line at warning level or above, except those listed with why (`kernel.log-warnings`); listed: the bad block the cases' image marks |
| `drivers.bound` | every device the emulator tree enables is bound, except those listed with why |
| `pmic.binds` | the PF0100 driver binds and a regulator of its device is registered for every rail the tree names |
| `pmic.unused-off` | after the regulator core's sweep (30 s after start) a rail the tree keeps (`regulator-always-on`) is on and a rail it does not keep is off, wherever the driver can switch it: the rails that feed nothing on the board are not left running. By the driver's word and by the PF0100's own registers and its data sheet's bits (`PF0100_ON`), read past the driver's cache (which leaves the kernel two warnings and a user taint until it starts again, so the case stays behind `boot.log-clean`). VSNVS has no switch in the chip: the driver's word alone. xz-emu's PF0100 starts with every rail off and the unit's does not, so here the rails that are off were never on: only the kept ones show the driver switching |
| `pads.as-tree` | every pad of a pin group the running tree applies (a pinctrl-0 of an enabled device, the pad controller's own hogs included) is set as the group says, its mux, daisy input and pad control read back from the machine's IOMUXC (xz-emu v20261205-12 on) |
| `gpio.names` | every line the tree names (`gpio-line-names`) carries that name in the kernel, on that bank and at that offset (read through the GPIO character device) |

### The microcontroller links (mculink) and the power controller

| Case | Property |
|---|---|
| `link.nodes` | the five nodes exist, one per microcontroller, bound to mculink (the panel's as `panel-update`; the cases name each microcontroller by xz-emu's name and its node by the tree's label, `NODE` in `machine.py`) |
| `link.polled-rate` | the power controller polled every 2 ms from a transfer's start, never faster, keeping at least half its periods on the machine (97 % on the unit) while the gated three are clocked at every assertion of their lines (the mean between ends 2 ms or more; the count at most a period's) |
| `link.gated-pace` | a gated device is clocked once per assertion of its line: with a frame its microcontroller accepts standing, over two seconds each of the three is transferred as its line asks, its far end accepting as many as the driver counts and refusing none, no stall counted and nothing its far end counts `lost` (bytes clocked while its port was not armed: the driver without the line's leave); in the driver's record of first transfers the longest gap under the 500 ms after which a line that stayed asserted is clocked again. No rate is asked: how long a microcontroller holds its line after a frame is its own. A stall counted with `lost` 0 at every far end on an overloaded host is the starved guest taking its line's edge late (the spec's "A line stuck asserted"), not the driver: seen so, twice in five runs at load 93 to 138 (2026-12-07), never on a quiet host |
| `link.zeros-first` | zeros of the longer length until the first write, then the written frame on every transfer: at the mixer's far end everything heard from binding to the write is zeros, which it refuses; the next 20 transfers are each the frame, which it accepts. The panel's update port, written: no transfer from the rebind to its write, by its far end's count; then the written frame, on one transfer |
| `link.changes-only` | a reply equal to the last delivered is not delivered; one after every open: a jog's reply, changed by its inputs, set the same twice and then others, the jog clocked all the while |
| `link.record` | a record is the header and exactly the read length, next in sequence, stamped: the mixer's reply at the open, then one for each of two changes of its inputs, each holding them, its check passing, timed between the two changes |
| `link.calls` | poll times out on a device that is clocked and whose reply does not change, and wakes when its inputs change, the program seen asleep in it before; a short buffer and a wrong-length write are refused as the spec says |
| `link.given` | the mixer's and a jog's nodes give back the frame a program last wrote, as it was written, after that program's end, and the far ends go on hearing it; before any write `ENODATA`, another length `EINVAL`, the power controller's node `ENOTTY`, a file whose device was unbound `ENODEV`. That the frame given back after a power-off's standby request has none of it is the host test's: programs still run then and may ask, and no case does |
| `link.recovery` | the recovery kernel drives both jogs: from its binding until a program writes, a jog accepts no frame and its reply stands, a key held not in it; then it hears and accepts the frame written and the key is read |
| `link.send-written` | a frame for the written device (the panel's update port) goes out with one transfer and is not sent again: the driver's record holds that one, carrying it; the node writable again at once, a second write a second transfer |
| `link.panel-armed` | every frame written to the panel's update port is taken by its firmware, the gated three clocked beside it: 100 frames written one after another are 100 transfers its model accepts, none refused, none `missed` (begun before its port was enabled again) or `unseen` (after a select whose low no reading of its scan tick saw: panel.md, the transfer); no bad check in the driver; nothing sent in the second after; the reply to one frame more the echo of the hundredth |
| `link.counter` | the mixer's frames carry the driver's counter and check, the program's bytes there overwritten: with a file open for writing on the node, 50 transfers each one more than the last, the frame's content and a good check on each; with none, 20 transfers the same bytes; the `counter` attribute `none` before any frame and then the counter on the wire; `stats` counting |
| `link.send-gated` | a frame for a gated device goes out with its next transfer and stays: only zeros before it at the far end, which refused them; then every transfer the frame, accepted; the driver's record marks every transfer after it as sending |
| `link.writable` | while a frame waits the node is not writable and a non-blocking write is refused; once it has gone the next is taken: frames written one straight after another for 40 ms, poll asked before each. Some are refused, each of those after poll said not writable; the far end hears the taken ones, each, in order, whole, and none of the refused |
| `link.sequence` | 310 distinct frames written without blocking reach the far end once each, in order, whole, with a reader beside |
| `link.state` | a device that answers is state answering, said once, before its first frame and carrying its number; a far end that refuses every frame (zeros) answers all the same: the reply the open is owed, numbered after the one queued at binding, and no other record |
| `link.open-fresh` | an open for reading starts from the present: four replies of a jog queued with no reader, then an open is given the state and one frame, the last of the four, its number three or more |
| `link.ready-edge` | a gated link's line interrupts once a transfer, on its assertion: over two seconds each line's interrupts in `/proc/interrupts` are its transfers within a tenth: not twice them, and not half |
| `link.first` | the debugfs record of the first transfers holds them in its format: numbered, in time order, the read length, zeros or a frame sent, the reply as received (the mixer's, clocked from binding: zeros, then a written frame; each reply after the first with its check and the inputs stood) |
| `link.spidev` | handed to spidev, whole frames cross both ways: each microcontroller accepts the frame sent, and its reply comes back with its check and what it should hold (the power controller's switch, the panel's echo, the mixer's and the jogs' inputs; a jog's two transfers on); the shared bus's chip selects keep its two devices apart, by each far end's count of transfers; given back, one device event each |
| `power.switch-level` | the switch file reads `on` and `off` from byte 27 after a fresh binding; the switch back on, the controller starts the machine again and it reads `on` (`unknown` cannot be held from the far end: the controller's every reply passes its check) |
| `power.switch-key` | switching off is one press of KEY_POWER and nothing more in the 2 s after it while it stays off; the switch back on, the controller starts the machine again |
| `power.starting-frame` | from its first transfer after binding the power controller is sent a frame it accepts that does not ask for the mute's release, the lights dark; never zeros |
| `power.outputs` | the mute call puts the running and wound-down frames on the link, and reads back (the state's bits 0 and 1); it wants a node open for writing, 0 or 1, and the power controller's node |
| `power.state` | the state call composes the frame from its fields; stock's wound-down frame is the dark lights with the request; a reserved byte or a value out of range is refused |
| `power.node-closed` | when the last file open for writing on the node is closed, by a stop or by a program killed, the frame stands as it was with the mute's release no longer requested: every light as the program left it |
| `power.mute-open` | from a cold start (the switch off and on again: the controller cuts the supply and starts the machine, a power-on reset, its 10 s timer anew) the mute state reads the mute closed and no warm start, and GPR10 (`xp 0x020d8044`) the driver's cold mark (bit 0) without bit 1; the waiting mute call with 2 (`xzt mute ... up-open`) returns with bit 2, never before the controller's mute line went high (the rise by the controller's own record on the machine's clock, `mute-changes`; the call's return placed on that clock through the guest's `/proc/uptime` read between two marks of it) and not more than 3.0 s after it; the line's last change is high; GPR10 then has bit 1 too. The bound is set from the estimate, not yet measured: the driver places the release of the resets at its own clock's zero (later than the machine's start) and a request standing at the timer's end 0.24 s after it, which the model does not wait |
| `power.mute-warm` | after the mute opened, a warm restart (`reboot -f`): the first mute state read after it, before anything is asked, has bit 3 (a warm start) and bit 2 (the mute open); the line stays high with no change; the waiting call with 2 returns at once; GPR10 keeps both bits |
| `restart.modes` | a restart with each of the restart words leaves its bits in SRC_GPR10 (`xp 0x020d8044`) and the link driver's two beside them set, the mute opened first; a word that is no mode leaves what stood; a restart with none is `normal`. Every variant's tree has the same words |
| `kexec.round` | utility, recovery, utility, recovery, release, recovery, each started by the one before with no reset between, each with the test root from a stick; in each a UBIFS volume the one before wrote and left mounted reads back whole and takes more, the display flips, and the touch controller, the power controller's, the mixer's and the jogs' links, the restart words and (not in recovery) the sound card are there; no WARNING, BUG or Oops |
| `power.off-switch-on` | a power-off with the switch on is a power-off all the same, and the mute, open before, closes first: the last frame goes to the power controller; then the mixer's far end hears the standby request on the frame a program last wrote, accepts it and becomes prepared by itself, and both jogs stand by (`display-dark`, `lights` 0, `backlight` 0, `ring` off); the supply goes. The order by the driver's lines on the console and by the far ends read together (never the mixer prepared, which puts the DSP in reset, or a jog standing by with the mute open); no restart, no panic |
| `power.off` | a power-off with the switch off and no program having written the mixer or a jog since the start, as in recovery before its self test: the last frame goes and the driver says the mute closed (the line itself is `power.off-switch-on`'s), those three are sent no frame they accept, and the machine shuts down |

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
| `machine.mark` | the machine's own, on which every bracket of the guest's clock stands: a mark asked of a stopped machine does not come and reads 0, even asked with the number the last mark came with; it comes when the machine runs, no earlier than the mark before; 0 is refused as a number |
| `machine.round` | the machine's own, without which a counted boot's clock differs from run to run (no case compares two boots): a counted machine's `round-ns` reads what its start recorded in `machine.json` and is at least 1,000 ns, a round under 1,000 ns is refused and changes nothing, and the kernel's last `stop_machine` pass of boot (`Freeing unused kernel image` to `Run /init`: one processor flushing the TLB a page at a time, the others spinning) takes under 1 s of the kernel's clock (0.06 s read; 8.9 to 22.8 s on v20261226-1, which had no bound and charged each spinning processor a whole turn a page). The second tells a bounded round from none, not one bound from another: the first does that. |
| `irq.threads-placed` | every interrupt thread may run only where the kernel's interrupts are sent (the command line's `irqaffinity`), the threads of a chained domain's interrupts included: none on the isolated processor |
| `probing.kprobe` | a kprobe event counts a function's calls through tracefs and the kernel goes on |
| `probing.tracers` | the function tracer and the latency tracers are offered |

### The watchdog and resets

| Case | Property |
|---|---|
| `wdt.reset` | kicks that stop reset the machine one period later: 4.5 to 5.5 s of the guest's clock from the last kick's own stamp to the machine's reset (`reset-ns`, placed on the guest's clock) |
| `panic.restart` | a panic restarts the machine 10 s later (9.5 to 10.5 s of the guest's clock from the line's stamp to the machine's reset), and the kernel then finds the panic in pstore (the ramoops region, every variant) |
| `ramoops.console` | the recovery kernel keeps the console of the boot before in the tree's ramoops region |
| `kexec.recovery-stick` | recovery started by kexec from the running utility kernel, with no reset between and a stick left in its socket: its kernel, root and tree are read from that stick (`xzt kexec`, `kexec_load` with its own segments), and it finds the stick at the same path from the USB bus on (`usb1/1-1/1-1.1/…`; the controller before it is `ci_hdrc.0` there and `ci_hdrc.1` on the deck's tree, for recovery has the USB-B port off) and reads the release on it whole; no WARNING, BUG or Oops. The stick has a GPT, `usb.stick-recovery`'s an MBR |

### Display, input, sound, USB, network

| Case | Property |
|---|---|
| `display.bound` | the IPU, the LDB and the panel's backlight bind |
| `display.scanout` | a mode set and a frame reach the IPU's scan-out |
| `display.vblank` | a client that flips at every event is shown a frame a refresh: 60 flips, the event's sequence rising by one a flip, the events a frame apart and as far apart in time as their sequence says. A flip the client itself asked for more than half a frame after the event before it is not held against the kernel; more than six and the run says nothing |
| `display.flip-taken` | a flip's event does not come before the IPU takes the flip's buffer: the channel's buffer-ready bits, read from the IPU's registers through `/dev/mem` after the event, are never seen set more than a quarter of a frame after it (the IPU takes a buffer 0.48 ms after the frame's end). The buffers the IPU took are the flips and the program's first picture, a flip too where the display was on. 20 flips at rest, and 20 asked just after a frame's end whose interrupt thread has not yet run: every processor it may run on is kept busy above it until after the flip, and the flip is a commit made in the case's own thread. A held flip the case came to ask too late made no race and is void; most must make it |
| `display.flip-starved` | the same with the interrupt thread kept from running across two frames' ends, the flip asked after the second: 10 flips |
| `display.flip-idle` | the first flip after the display's interrupt was off: 10 flips, each after 400 ms of nothing with DRM's vblank-off delay at 50 ms for the case. A frame's end from that time is not taken for one that followed the flip |
| `display.kept` | what a program showed stays when it ends, by a kill and by itself, until the next one's first frame: the controller, its resets, the frames, the picture, the backlight's PWM and enable line read all through the second after each end and ten times or more while the next program starts and takes the display; a level other than the default is kept; the memory of the pictures before is free again |
| `backlight.levels` | the backlight's levels rise with the light, the PWM's duty falling: with the display on the default level is a duty of 64 % (stock's setting 3), the top level a duty of nothing, stock's dimmest one of 96 %, the period the one chosen with a level for each count of it, each sample what the driver makes of the level; level 0 is the PWM off and the enable line low; turned on from off, the panel lit after its `backlight-after-frames` whole frames, the trim first and the enable straight after |
| `touch.reports` | a touch set on the model reports X, Y and pressure as set |
| `touch.release` | a release reports BTN_TOUCH 0 with pressure 0, after at most one report from the reading it fell inside: xz-emu's touch changes at once, so that reading's four conversions straddle it and its pressure is anything up to the full (seen 3300 and 1944) |
| `touch.recovery` | the recovery kernel has what the maintenance program is used by: a touch reports its place, the mixer's node delivers its replies; the audio links' eight pads are inputs, the six that only receive with no drive, which a reset alone would not give |
| `leds.panel`, `leds.recovery` | every LED the tree names exists, starts off, and drives its line high when lit; the second in the recovery kernel |
| `sound.card` | the deck's card binds with its two links |
| `sound.playback` | a stream played reaches the link's far end, on each link |
| `sound.capture` | the record input is captured from the far end |
| `sound.clock-stopped` | a link whose clock stops suspends its stream |
| `sound.dma-stopped` | no sound DMA goes on once the kernel has shut its devices down, as before a kexec: with a stream playing on each link and the record input read, their three channels, enabled until then, are not after a halt |
| `sound.ends-in-silence` | a program killed while it plays a level, its stream asking for silence over the whole buffer and a stop one period past it, ends in an even ramp to zero and not in a step |
| `sound.panic-silent` | a panic stops both links' transmitters, 10 s before the restart |
| `sound.pads-off-at-shutdown` | the links' eight pads are on the links while the system runs, inputs after a halt and still after the reset, and on the links again after the next start; after a panic and a reset they are still on the links (each reset the monitor's, in place of the kernel's own); the six of them that only receive have drive strength 0 at each of these. That the pads' functions live through a warm reset was read on the unit; that their control registers do is the emulator's assumption. It has not what the mux's defaults drive |
| `usb.hub` | the hub driver releases the hub; 0451:8027 at high speed |
| `usb.stick` | a stick behind the hub is a disk at high speed; pulled and plugged again |
| `usb.stick-recovery` | the recovery kernel reads a release from a stick and writes a backup to it: in the hub's port 1, by the path zlktr-xz names that socket with; an exFAT partition mounted, 11 MB read with their hash, 24 MB written and read back after the stick was let go and mounted again; pulled during a write, the write ends with an error, the mount is let go, no WARNING, BUG or Oops, and the stick is found when plugged again |
| `usb.midi-host` | a MIDI device behind the hub is a raw MIDI node, bytes both ways (`kernel.usb-midi`) |
| `usb.keyboard` | a keyboard plugged behind the hub is an event node with letter keys, found by its capability bits; a key pressed and released is read there, the kernel's repeats aside; pulled with a key held, the key is released to the reader and the node goes |
| `usb.pointer` | a relative pointer plugged beside a keyboard is an event node of its own with X and Y; motion, a button and a wheel step are read there and a key on the keyboard's node, neither on the other's (sent interleaved, both readers open); pulled, its node goes and the keyboard's stays |
| `net.fec` | the FEC comes up on its fixed link and passes packets |
| `net.fec-stopped` | the FEC receives nothing more once the kernel has shut its devices down, as before a kexec: its receive ring (`RDAR`), active with the interface up, is not after a halt, and the kernel says no WARNING, BUG or Oops on the way, nor that the FEC's transmit stop did not complete; a second halt with the interface down the same |

### Not built

| Case | Property | Why |
|---|---|---|
| `wdt.boot-handover` | a watchdog running at entry is kept alive until opened, for at most 30 s | `zlktr-emu direct` starts the kernel with the watchdog stopped, and a reset stops it with everything else: a kernel entered with it running needs a loader that leaves it running, or a kexec from a kernel that started it, as `kexec.recovery-stick` starts one (`xzt kexec`), with the watchdog opened first. `kernel.emu-boot-handover` |

The firmware's models cannot make these, and neither can the deck (the mixer's and the jogs'
lines are away for a frame's processing, 2 ms at most, once their firmware runs; the 6 s a jog
has no line after its supply comes are a cold start's first seconds, which both `power.off`
cases and every `link` case but `link.nodes` wait out before they begin). They are `Pace`'s and
`Link`'s rules, checked on the host by `zig test drivers/misc/mculink/link.zig`:

| Case, as it was | Property | Why it is not built |
|---|---|---|
| `link.gated-idle` | a gated device with its line idle is not clocked | no line stays idle. Its other half is `link.gated-pace` |
| `link.ready-timeout` | a line that never comes is "not answering" after 500 ms, and other devices go on | the rule is gone: a line that does not come is no fault, however long (the link spec), as a jog's in its first 6 s |
| `link.send-gated`, the wait | a frame for a gated device waits for its line | a line stays away only in a jog's first 6 s, which the cases wait out; that the frame goes out and stays is still the case |
| `link.state`, the change | not answering and answering again are state records, in order with the frames | nothing makes a device not answering: neither a line that stays away nor a transfer that fails |
| `link.changes-only`, after not answering | a reply is delivered once after the device was not answering | the same |
| `link.spidev`, the line | a gated line asserts while bytes wait | the line is the model's own: ready whenever it is not processing a frame |
| a reply whose check fails | counted as `bad-check` and not delivered | every model's reply passes its check (`power.switch-level` says the same of `unknown`) |
| `power.off`, the last frame not taken | the mixer and the jogs are not asked, it is said after 3 s, and the frame goes on | the power controller's model takes it with the first transfer. That a failed or slipped transfer is not "taken" is the host test's; the wait on it, in `dev.c`, is checked by no case |

Not the kernel's, and left with zlktr-xz: what the supervisor and the deck program do (start and
stop, the heartbeat as the program runs it, the stick's configuration, identity, the screen's
content, lanes, timing of the program's own threads). Display hand-over from the loader is
uboot's case, through its own route.

Two cases start a kernel by kexec from a running one: `kexec.recovery-stick`, which asks for the
stick, and `kexec.round`. Every other starts its kernel on a fresh machine, or after a reset, so what the kernel
before left running does not show in it. The fault
of that kind seen so far, packets written into the next kernel's memory, is held from the other side, by
`net.fec-stopped`, and the sound's DMA by `sound.dma-stopped`; the emulator shows the first too, when a system that runs there loads a kernel.

## On key 5673a1b1, xz-emu v20261228-1

`5673a1b11964…`, 2026-12-28, on zlktr-emu `v20261228-1` (`00172f3`) from the store, counted: every
case at commit 8db0c18b7 of the cases, 84 passed and none failed in 698 s, the host's load at 4.8
at the start. `link.calls` was changed after it (it reads that the program sleeps in `poll`, not
only that it sleeps): the nine cases that change something under a running program of the guest's
were run again with that, 9 passed in 114 s.

## On key 5673a1b1, xz-emu v20261226-2

`5673a1b11964…`, 2026-12-26, on zlktr-emu `v20261226-2` (`003e311`) from the store: a counted
machine's processors take rounds of turns bounded at 20 µs (`machine.round`). On the host's
clock: every case, 84 passed and none failed in 343 s. Counted (`--counted`): 83 of 84 in 601 s,
`pmic.unused-off` failing: it waits in the guest for 36 s of the guest's uptime and gave the
host 96 s for that, which a counted boot on v20261226-1 met only because the boot itself had
taken most of the 36 s. With that one wait given 300 s of the host's: every case counted, 84
passed and none failed in 557 s on one machine (1,214 s, 82 of 83, on v20261226-1). How many of
the host's seconds the 36 take was not read (over 96, under 300), so the case now polls the
guest's uptime and takes the machine for hung only when the uptime stands (`Machine.wait_uptime`).
So, the two cases alone: counted, both pass in 102 s of the host's with the boot (the sweep read
at 36 s); on the host's clock in 41 s.
The host's clock run is 343 s against 595 s on v20261226-1 with nothing changed on that clock:
the host's load at either run was not recorded, and the difference is not explained. The boot's last `stop_machine` pass: 0.061 s counted,
0.028 s on the host's clock. The SPI transfer in PIO that timed out at one counted boot on
v20261226-1 did not recur in these runs; its cause is not shown. Not sized again for a counted
machine: the host's bounds on the cases' other guest commands, all met here.

### Two machines at once, and the cases' delays

2026-12-26, the same key and tag. Two counted runs of every case side by side, other sessions'
machines on the host between them: 949 s and 963 s, `link.calls` failing in both (its waiter
timed out before the change that should wake it) and `usb.keyboard` in one (its reader had not
opened the node). Both order a sleep of the host's against a wait of the guest's; read in
`link.calls` under a load of 5, 0.8 s of the host's was 0.38 to 0.51 s of the machine's clock.
The failures themselves were not reproduced alone, so the cause is what the cases' form allows,
not a failure caught in the act. With the 66 delays moved to the machine's clock, one run
(load 3 to 6.7): on the host's clock 84 of 84 in 619 s; counted 83 of 84 in 912 s,
`power.mute-open` failing on the host's 40 s for a call the guest waits some 10 s in. With every
guest command's limit on the machine's clock as well, two counted runs side by side: 84 of 84
and 84 of 84, in 1,214 s and 1,197 s, the host's load reaching 12.3 (another session's loader
cases beside them, one of which waited 600 s for a place and gave up). So: the cases hold under
a load that slows the machine to a fraction of the host; two of these runs beside other
machines is more than the workstation carries (load over 8), and a run of every case is then
twenty minutes, not ten.

After the review (a poll's limit is the host's; a closed monitor ends a limit, not the command's
caller), one place, one other session's machine beside it, load 3 to 5: on the host's clock 84
of 84 in 798 s, counted 84 of 84 in 711 s, each time with its wait for the place.

## On key 5673a1b1, xz-emu v20261226-1

`5673a1b11964…`, 2026-12-26, the cases moved off the host's clock, on zlktr-emu `v20261226-1`
(`d136aff`) from the store. On the host's clock: every case, 83 passed and none failed in 595 s;
again with the host's load at 3, 82 of 83 in 754 s, `link.gated-pace` failing (the left jog 1,078
transfers where the right had 1,448 and the mixer 1,543, one stall counted: a rate, on host
time); the link and power groups twice after it, 26 of 26 each. Counted (`--counted`, shift 1):
82 of 83 in 1,214 s, `boot.log-clean` failing on an SPI transfer in PIO that timed out at the
boot (`mculink spi4.0: I/O Error in PIO`, -110), seen once and not in the counted run of the
82 cases before it (82 of 82 in 1,347 s beside a second counted machine). Before the move, on
`v20261210-1`: 81 of 82 in 374 s, `power.mute-open` failing by the host's clock.

Failed and uncovered: `link.gated-pace` and the other rates still read host time on a machine
that is not counted; the counted boot's SPI time-out is not explained; `backlight.levels` (the
Uncovered row above); the cases' host bounds were sized for a machine on the host's clock.

## On key 2f0e990a

`2f0e990a0419…`, 2026-12-12 (a tree comment stating stock's flash reading outright; every zImage
and tree byte-identical to b895ea0c's), every case on zlktr-emu `v20261210-1` (`5f32fc3`): 80
passed and none failed in 272 s.

## On key bb0d9356

`bb0d9356c169…`, 2026-12-12 (comments only: findings cited by what, when and who; every zImage
and tree byte-identical to b895ea0c's), every case on zlktr-emu `v20261210-1` (`5f32fc3`): 80
passed and none failed in 278 s.

## On key b895ea0c

`b895ea0c8005…`, 2026-12-10 (the emulator tree's one virtio transport; every zImage and the
deck's trees byte-identical to 5def0f99's, only the five emulator trees differ), every case on
zlktr-emu `v20261210-1` (`5f32fc3`): 80 passed and none failed in 262 s.

## On key 5def0f99

`5def0f99f90a…`, 2026-12-06 (the frames' counter and check the driver's; no ready time-out; the
power-off woken by the standby answers; the mute's mark at the release's taking; the switch
notifying), every case on xz-emu `v20261205-18`: 80 passed and none failed in 271 s;
link.counter: 50 held transfers each one more, 20 unheld all the same, the attribute as the wire.
On the unit, both slots holding it (2026-12-06, the release from nand-a, read over SSH with
nothing restarted): every link's stats with no error and no failed check (power, mixer and both
jogs counting; the panel's update node at 0 transfers while the program ran), the mixer's counter
moving with its transfers, "a warm start, the mute open"; two frames written to
/dev/mcu-panel-update gave 2 transfers, both checks passing, and none after.

## On key df10ea06

`df10ea0634bc…`, 2026-12-06 (the panel's port its update port: transferred per written frame,
never polled, its select held 150 us), every case on xz-emu `v20261205-18` (`9d9d279`): 79
passed and none failed in 268 s; link.panel-armed: 100 written, 100 taken, unseen 0, missed 0,
none more in the second after; link.gated-pace: no stall, no byte lost at any far end.

## On key feae4f63

`feae4f6351a1…`, 2026-12-06 (the display driven in every variant; pwm-backlight upstream's, the
panel after one whole frame; debugfs in release), every case on xz-emu `v20261205-14`: 78 passed
and none failed in 287 s; backlight.levels: the enable 2 ms after the trim, no fixed time.

## On key 2416543f

`2416543f57c6…`, 2026-12-06 (the panel lit after `backlight-after-frames` whole frames, the LVDS
driver waiting one end of frame and then that many more; debugfs in the release variant; the
power-off watch reading the machine's stop after the supply), every case on xz-emu
`v20261205-14`: 78 passed and none failed in 276 s.

## On key 146fb086

`146fb08699e1…`, 2026-12-06 (ce0a06dd with the backlight's post-pwm-on-delay-ms; every zImage the
same), every case on xz-emu `v20261205-14`: 77 of 78 in one run, `backlight.levels` failing as it
read the enable line at the PWM's start; with the case waiting for the line, it passes: the line
high 202 ms after the PWM, the tree's delay 200 ms. 78 of 78.

## On key ce0a06dd

`ce0a06dd55e4…`, 2026-12-06, every case on xz-emu `v20261205-14` (`84c37df`), both places held:
78 passed and none failed in 280 s, the host's load 3.0 at the start. New: `power.mute-open`
(bit 2 2.48 s after the controller's line went high, never before it: the kernel's clock starts
after its decompressor), `power.mute-warm` (bits 2 and 3 at the first read after a warm
restart), and the power-off cases asking the mixer and both jogs prepared before the last frame.

## On key 06ff7cae

`06ff7cae8fcb…`, 2026-12-05, every case on xz-emu `v20261205-12` (`4a3cd55`: the pad controller
readable), both places held: 76 passed and none failed (75 in one run, `ramoops.console` alone
after, the run having stopped at its time limit while that case waited for both places); on
`v20261205-11` before it, 75 of 75 in 244 s. `pads.as-tree`: 16 groups applied, 400 registers,
every one as the tree says. On `v20261205-13` (`b625a2b`: the power controller's mode byte
driving its side lines, the over-current and card-detect lines high at rest), 76 of 76 in 420 s. On the unit by kexec: the
recovery variant twice and the utility once, no zero reply from the power controller, the five
links with no bad check and no stall, the first USB-A redriver's line held by nothing, the flash
volumes mounted and the deck program running.

## On key 8d19913a

`8d19913a5eb6…`, 2026-12-05, every case on xz-emu `v20261205-11` (`9f81a4e`: the polled two miss a
transfer begun within 0.5 ms of the last, as the unit's firmware does), both places held: 75 passed
and none failed in 277 s, the host's load 1.6 at the start; on `v20261205-9` before it, 75 in 605 s
at a load of 20.5. On the unit by kexec:
the recovery variant three times and the utility once with no zero reply from the power
controller (the previous key: two to eight in each recovery start); the five links with no bad
check and no stall; the polled two at 489 a second, the mixer at 2,220, each jog at 1,670; the
kernel's system time 24 % of the four processors.

## On key 651398ba

`651398ba3cd8…`, 2026-12-05, every case on xz-emu `v20261205-9` (`4140ba9`: the ECSPI's
transfers take their wire time), both of the emulator's places held: three runs, 74, 73 and 74
of 75 passed. What failed is the rate the machine's processors can carry, not a property of
the key: `link.polled-rate` (the polled two at 33 to 75 % of their periods in a whole run,
91 % alone, twice) and once `link.gated-pace` (one stall on jog-r). With the gated three
clocked at every assertion of their lines the machine's four processors, several times slower
than the unit's under emulation and slower still with the host loaded, run out; on the unit the
same kernel keeps the polled two at 98 % of their periods (489 a second each), the mixer at
2,223 and each jog at 1,667, with no bad check, no stall and the kernel's system time at 25 %
of the four processors (kexec, 10 s, key 651398ba). Each gated transfer there costs one
controller interrupt and two edges of its line.

## On key c011bf6b

`c011bf6b00b6…`, 2026-12-05, every case, on xz-emu `v20261205-7` (`5023e4a`): 73 passed and 2
failed in 712 s, both by time while another machine shared the host (`display.vblank`: 11 flips
asked late by the client, 43.5 frames a second; `display.flip-starved`: 3 asked too late); the
four display cases again alone, at once after: all four passed, 61.6 frames a second.

Before it, every case on xz-emu `v20261205-6` (`6487dc2`: the five
microcontrollers as models of their firmware): 75 passed and none failed in 340 s, the host's
load 10.4 at the start; the same on `v20261205-5` (289 s, load 5.1) and `v20261205-4` (327 s, load 8.9) before it.

On the unit, the key's utility kernel by kexec, 2026-12-05: at 89 s the PMIC's VGEN1, 2, 3, 4
and 6 disabled and the rest on, the five links counting with no error, both sound streams
running, Ethernet up, the USB-A hub present, the flash volumes mounted, the deck program running. Then a warm restart
through the loader with those five rails off: the loader fetched the image by TFTP and the kernel
came up the same, the rails off again by 53 s, the log's one line at warning level the chip's bad block.

The same cases on that key and `v20261205-4` with the host's load 15.2 at the start: 71 passed and 4
failed in 390 s, all four by time: `link.polled-rate` (551 and 576 transfers in 1125 periods,
under the half it asks), `display.vblank`, `display.flip-taken` and `display.flip-starved`.
On key `d818480b65cd` with the load at 18.5, `timers.isolated-wake` (a worst wake of 188 ms).
None of these failed in the run above.

What the display and interrupt cases show on other keys, against xz-emu `1a48cc9` (its IPU
takes a flipped buffer 0.48 ms after the frame's end, as the unit's does):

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
