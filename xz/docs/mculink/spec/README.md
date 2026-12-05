# mculink: spec

## Purpose

The XZ has five microcontrollers that the SoC talks to over SPI
([hardware](../../../../../xzii/docs/boards/xdj-xz/hardware.md), Panel buses on the schematic). Each is a
separate device with its own job:

| Name | Part | Job on the deck |
|---|---|---|
| `power` | ERP microcontroller (M16C), on the standby rail | standby and power controller: switches the main supply, holds the resets of the other microcontrollers and, by its net name, of the SoC |
| `panel` | PNL microcontroller (M16C; PANELM in the update, the host's "Sub micon") | scans the mixer section's keys and knobs and drives its lights, for the mixer's microcontroller: none of it travels on the SoC's link |
| `mixer` | mixer microcontroller (SH7269) | host of the DSP: its reset, start and parameters; the converters, the master attenuator, the faders, the level meters; the panel microcontroller's master |
| `jog-l`, `jog-r` | jog display microcontrollers (on this unit the i.MX RT variant of the board, by its configuration and version; the original board's is an SH7269) | a jog wheel, its touch, PLAY and CUE, four key lights, the ring and the display |

What each microcontroller does with its frames, field by field, with the stock program's
names, its states, and what an emulator's model must do, is one file a link. They are the
one statement of it for the driver, the emulator and zlktr-xz's program:

| Link | Its protocol | How far it is established (2026-12-05) |
|---|---|---|
| `power` | [power-controller.md](power-controller.md) | from its firmware: the frame, the reply, the states, the mute and the power-down. Not known: two reply words, one key |
| `panel` | [panel.md](panel.md) | from its firmware and the host, whole: three constant blocks out, their echo back; both replies seen in the traced stock starts. Not read: its update's protocol, its link to the mixer's microcontroller |
| `mixer` | [mixer.md](mixer.md) | from its firmware (two readings) and the host: the transfer, every sent field's use, the states (start-up flag, one-way standby, test), what it controls. Partly: the reply (the effects' state, some switches and keys not named), four settings not named, the DSP's parameters. One trace not explained (reply byte 0 bit 3 on our kernel) |
| `jog-l`, `jog-r` | [jog.md](jog.md) | from the RT firmware and the host: the transfer, the header, both records, the six kinds, the status record, the reply, the states. Partly: what the display draws for some fields, a few status fields. Not read: the SH board's firmware. Not measured: its start's 6 s, the counts a turn |

Everything in them marked FW or HOST was read statically and not run; what was also seen on
the unit is marked TR there. The tasks for what is still unread: `mculink.frame-layouts-rest`.

The driver gives the deck program one device node per microcontroller, carrying that
microcontroller's frames in both directions with the time each arrived. It knows how to
move a frame and when; it does not know what a frame means, but for the power controller's,
which it composes: [the power controller's protocol](power-controller.md).

## Interfaces

### Device tree

One node per microcontroller under its ECSPI controller. The compatible says what the
device is, and with it everything the driver needs to know about it; nothing is passed
as a module parameter and no table in the driver is indexed by board.

```
mcu@0 {
    compatible = "pioneerdj,xdj-xz-jog-mcu";
    reg = <0>;
    label = "jog-l";
    spi-max-frequency = <2500000>;
    spi-cpha;
    ready-gpios = <&gpio4 24 GPIO_ACTIVE_LOW>;
};
```

| Compatible | Reply, written frame | Transfers | Devices |
|---|---|---|---|
| `pioneerdj,xdj-xz-power-mcu` | 36, 116 bytes | every 2 ms | `power` |
| `pioneerdj,xdj-xz-panel-mcu` | 20, 20 bytes | every 2 ms | `panel` |
| `pioneerdj,xdj-xz-mixer-mcu` | 56, 96 bytes | while `ready-gpios` is asserted | `mixer` |
| `pioneerdj,xdj-xz-jog-mcu` | 24, 148 bytes | while `ready-gpios` is asserted | `jog-l`, `jog-r` |

| Property | Meaning |
|---|---|
| `label` | the device's name: the node under `/dev`. Required |
| `ready-gpios` | the microcontroller allows a transfer while this line is asserted (low on the XZ). Required for `mixer` and the jogs |
| `request-gpios` | the `REQ` lines of `power` and `panel`, kept in the tree as wiring, active high. Each is an output its microcontroller's firmware holds low as the deck runs and moves only in a factory test mode or an update ([power-controller.md](power-controller.md), byte 108; [panel.md](panel.md)): not a request for a transfer. The driver does not use them: stock never reads them and neither moves on the unit |
| `spi-max-frequency`, `spi-cpha` | the bus's speed and mode, as for any SPI device |

The numbers are stock's on the unit: [the table of kinds](#the-table-of-kinds).

## Behaviour

Each device is independent: its own line, its own queue, its own timer, its own state.
One that fails does not delay another, including the two that share ECSPI4.

When a device transfers and what moves (`Pace` and `Link` in `drivers/misc/mculink/link.zig`,
tested on the host); the numbers and the reasons are in
[the table of kinds](#the-table-of-kinds):

| Rule | |
|---|---|
| A polled device (`power`, `panel`) transfers every 2 ms from the moment it binds | no line is looked at |
| A gated device (`mixer`, the jogs) transfers while its ready line is asserted, at least 1 ms apart | a line that stays asserted paces itself; idle, it costs nothing. A frame written while the line is not asserted waits for it, and after 500 ms the device is not answering |
| What is sent | on every transfer the longer of the two lengths. The panel, the mixer and the jogs: zeros until the first write, then the frame last written, which stays after its writer has closed the node (zeros are no frame to a microcontroller, and one transfer of them makes the mixer drop its host: byte 0 of its reply). The power controller: never zeros and never a written frame; the frame the driver composes ([its protocol](power-controller.md)); at the kernel's power-off, the last frame |
| The machine's outputs | the power controller holds the machine's analogue mute and releases it on a request in its frame (`bMuteOff`, the stock host's name: [its protocol](power-controller.md)). The driver never asks by itself. Unheld, from the first transfer after binding and whenever no file is open for writing on the node (a program stopped, or died): a frame the controller accepts, the release not requested, the lights dark. Held: what its holder asks through [the state calls](#the-power-controllers-calls). Bringing the outputs up is the deck program's alone (the owner's decision, 2026-11-20); a kernel with no program, recovery included, never asks. Once the controller has released the mute nothing the SoC sends closes it: only the controller's power-down does. So across a restart, a kexec, a halt, a program's stop or its death the outputs are as the last release left them, and the driver does nothing that pretends otherwise: no hardware the SoC reaches can mute them (the schematic: [the audit](../notes/power-controller-audit.md)) |
| One reader a node | a second open for reading is refused (`EBUSY`): records leave one queue and an open resets what its reader has been told. Writers are not counted, so one thread may read while another writes, on one shared file or two |
| When a write is taken | only while no frame written before it waits to go out: the node is writable (`EPOLLOUT`) exactly then; a non-blocking write is refused with `EAGAIN` and a blocking one waits. So each written frame goes out once, in the order written, and a writer that waits in its ring for `EPOLLOUT` is paced by the bus |
| A reply is checked | CRC-16/X-25; one that fails is counted and not queued. The first exchange after binding is not counted |
| The links stop at a frame's end on the way down | at a restart, a kexec or a halt every link stops after the transfer on the bus ends, so no frame is cut part way by the reset or the next kernel; at a power-off the power controller's link goes on, for the last frame. A cut frame is the likely source of a slip: on the unit the slips came after restarts from a kernel started by kexec (the power controller 6 bits, then the panel 3 bits), none after five restarts from a TFTP boot. With the stop (key `8088cc78ef2d`, zlktr-xz main `5b80cdf`, its test-deck passing): a restart, a kexec and a restart after that kexec on the unit, both links realigned 0 and bad-check 0; one run of each, against a chance of about 30% (power) and 5% (panel) a restart |
| A slipped device is realigned | a polled device's serial port counts bits from its own power-up, not from the chip select, and it is on the standby rail, so a slip of some bits lasts across our boots: every reply then fails its check though the device answers. On the unit on 2026-11-24 the power controller's replies were all its frame moved 6 bits late (they pass moved back), across several boots. When three replies in a row pass at the same slip of 1 to 7 bits, the next transfer clocks that many bits alone (one word, zeros out, its reply thrown away), which puts its frame back onto ours; not more often than every 100 ms. Logged at warning level, counted as `realigned` in the node's debugfs counters. The slip cleared at a boot that followed the unit being unreachable for some minutes (a mains cut, most likely), which fits the standby rail; the key with the realignment (`bd03c76ec2b1`, on zlktr-xz's main `13a48c3`, its test-deck passing) has since booted on the unit with the controller in step (bad-check 0, realigned 0): and on 2026-11-26 it ran: after a warm reboot from a kexec'd image (recovery from NAND before that), the boot's log has `its frame had slipped 6 bits: 6 bits clocked to bring it back` 9 ms after the node bound, the switch read 3 ms later, and the counters stood at bad-check 2, realigned 1 thereafter. Both slips seen were 6 bits, which points at a fixed cause (a whole number of clock edges the controller sees on some way down or up, such as the clock pad leaving or entering the ECSPI function at a reset or a kexec) rather than a transfer cut at a random bit; not shown |
| A device's reply is queued only when it differs from the last one queued | and once after every open and after the device was not answering, so a reader always starts with the present reply and is not woken by a device at rest |
| Received frames queue, 64 deep per device | when full, the oldest is dropped and `seq` shows the gap |
| The power switch | read from every good `power` reply; a change is logged, shown in the node's `switch` attribute, and switching off is one press of `KEY_POWER` on the driver's input device (`xdj-xz power switch`) |
| The kernel's power-off | stock's order, which both controllers' firmware expects. First the mixer is sent its standby request: the frame last written with byte 0 bit 7 set and its check stamped again (stock's byte 0, `a0`, on zeros if no program wrote one); the driver waits up to 500 ms for "standby prepared" (reply byte 0 bit 7), after which the mixer holds the DSP in reset and the converters are powered down. Then the power controller's last frame on every transfer: it closes the mute at once and removes the supply 310 ms later, whatever its switch says; with the switch on the machine then stands by, the standby light lit, until the second key or the switch. The driver goes on sending; a supply still there after 3 s is said once (`power-off: the supply is still on after 3000 ms: the power controller has not taken the last frame; it is still being sent`). The mixer's request is sent here only: the mixer lets the DSP go again at nothing short of a power cycle, so a restart, a kexec, a halt and a closed node never send it |

The driver never invents or repeats a received frame. Beyond the check and the switch byte
it does not interpret one.

### What the microcontrollers require

From the stock program's traffic and our transfers on the unit. What each microcontroller
does with a frame is in its own file ([the table above](#purpose)); the stock protocol as
first read off the unit is in xzii's [panel protocol reference](../../../../../xzii/docs/boards/xdj-xz/panel-protocol.md) (the record).

| Requirement | Why it is so |
|---|---|
| A frame ends with a CRC-16/X-25 over the bytes before it, stored high byte first, then two zero bytes; both directions, every link | every frame stock sends and receives has it |
| 8-bit SPI words, mode 1; the bytes as received are the reference's *normalized* order, which is this driver's | the check passes on the bytes as received on all five links (the stock driver uses 32-bit words and its buffers have each four bytes reversed) |
| Every transfer clocks the longer of the two lengths, zeros before the program's first write; from it on, the last written frame | a gated microcontroller sends its whole frame, that long, however few bytes a transfer clocks, and what a transfer leaves starts the next one: clocked at the read length, 6 jog replies in 7 and 1 mixer reply in 2 failed their check on the unit until the first write. Zeros of the whole length are answered with frames that pass; the mixer's and jogs' written frames carry a counter the program moves |
| `power` and `panel` are polled every 2 ms; `mixer` and the jogs transfer while their ready line is asserted, at least 1 ms apart | stock's periods on the unit; stock never reads the request lines of `power` and `panel`, and neither moves |
| The first exchange after binding is not a fault | the jog displays answer it 7 bits out of step and `power` all ones, under stock as under ours; from the second exchange on they are in step |
| The mixer takes its ready line away for 13 to 81 us after a transfer | measured; a 96-byte transfer takes about 370 us |
| The buses run by interrupt, without DMA | their transmit script is a SDMA RAM script, which the kernel does not load ([kernel spec](../../kernel/spec/README.md#source-and-our-changes)) |

### The table of kinds

Built and shown on the emulator ([How it is checked](#how-it-is-checked)); on the unit the
links have been driven through `spidev` only (`mculink.on-unit`).

| Kind | Read | Write | Check covers | When it transfers |
|---|---|---|---|---|
| `power` | 36 | 116 | bytes 0 to 31 | every 2 ms, no line |
| `panel` | 20 | 20 | 0 to 15 | every 2 ms, no line |
| `mixer` | 56 | 96 | 0 to 51 | while its ready line is asserted, at least 1 ms apart |
| `jog` | 24 | 148 | 0 to 19 | the same |

| Topic | Rule |
|---|---|
| What is sent | the longer of the two lengths on every transfer: zeros until the program's first write; from then the last written frame. A write is exactly the write length and need not be repeated; it is taken only while no frame written before it waits |
| How much is clocked | the longer of the two lengths on every transfer, from binding, before the first write as after it: the microcontroller's whole frame. The reply is the first read-length bytes |
| A frame record | the 16-byte header and exactly the read length, in wire order, check included |
| The check | a reply that fails it is counted (`bad-check` in the diagnostics) and not delivered. A first exchange after binding that fails is dropped like any other but not added to the counter (it is lost on some links); one that passes is delivered and counted in `seq` as usual |
| Every kind delivers changes only | a reply equal to the last delivered one is not queued; one is always delivered after an open and after the device was not answering. `seq` counts delivered records, so a gap still means records lost, and a record's time is the time of the change. Silence is a device at rest, never a device gone: that is the state record. No reply holds a counter of the microcontroller's own at rest (on the unit the mixer's reply changed twice in 16,384 transfers, a jog's not at all); whether a moving platter's reply changes at every transfer is not recorded |
| Gated kinds | every reply is delivered |
| The power switch | byte 27 of the `power` reply (`01` on, `00` off). The driver reports it as `KEY_POWER` on an input device and as the node's `switch` attribute (`/sys/class/misc/mcu-power/switch`: `on`, `off`, or `unknown` before the first good reply), for a program that has to tell a switch-off from another stop |
| The rest of the power controller's frames | every field of both, with its evidence: [the power controller's protocol](power-controller.md). The driver reads the switch and composes the sent frame; the rest of the reply (the second key in byte 24, the deck's controls) reaches the program in the node's records |
| The last frame | when the kernel powers off the driver sends the frame after which the power controller removes the supply (all zeros but bytes 109 = `01`, 111 = `0x53`, and its check in 112 and 113) on every transfer until the supply goes |

In the emulator each of the five is a model of its firmware, as its file here states it: it
answers every transfer by itself, with its own reply and check, and takes or refuses the
frame sent by the frame's check. A test stands a model's inputs (a whole reply written to
its socket), reads at the socket what the SoC sent (a polled one's frame when it differs from
the one before; the mixer's and the jogs' every transfer) and over the monitor what the model
made of it ([emu-cases](../../kernel/notes/emu-cases.md#the-microcontrollers-far-ends)).

### Data

Everything the driver holds, all of it static: nothing is allocated when a device binds,
transfers or is read. An open file allocates one 8-byte record (the device and its
generation) in `open`; that is the only allocation after the driver starts.

| Structure | Where | Holds | Size |
|---|---|---|---|
| `mculink_kind` | `dev.c`, one constant per compatible | the frame length and whether the line gates transfers | 8 bytes |
| `mculink_dev[8]` | `dev.c`, static | per slot: the SPI device, the line and its interrupt, the label, the device node, a mutex, the readers' wait queue, the assert-edge time (an atomic), one work item, one timer, the two transfer buffers | one per possible device |
| `Link[8]` | `link.zig`, static | per slot: `Pace`, `Queue`, the one frame waiting to be sent, why it is not answering if it is not, three counters | about 17.7 KiB each |
| `Pace` | in `Link` | whether the line is asserted, whether a frame waits and since when, the last transfer's time, whether the time-out was reported | plain fields |
| `Queue` | in `Link` | 64 records of header and frame, and two counters (queued, taken) whose difference is the fill | 64 x (16 + 256) bytes |

Values that can be one of several things are tagged unions, and the code that acts on one
is a `switch` that names every case: `Pace.Action` (`transfer`, `wait`, `ready_timeout`),
`Link.Step` (`transfer`, `idle`), `Link.Read` (`record`, `empty`, `too_small`).

### State

One device, as `Pace` and the state hold it. Nothing else decides what happens next.

| State | Is | Leaves on |
|---|---|---|
| idle | line released, nothing to send | the line's edge; a write |
| held | a frame waits for a ready line (gated devices only) | the line's edge (transfer); 500 ms (the state becomes not answering, reason 1; the frame keeps waiting) |
| spaced | a transfer is wanted, the last one ended less than 2 ms ago | the timer |
| transferring | one frame is on the wire; the mutex is not held | the transfer's end |

A device is also bound or unbound; unbound, it has no state here and no node.

### Calls and their side effects

The Zig half's functions are called by `dev.c` with the device's mutex held. Each is a
function of the device's `Link` and its arguments; none sleeps, allocates or calls the
kernel.

| Call | Changes | Other effects |
|---|---|---|
| `mculink_link_add(index, frame_len, gated)` | resets the slot | none |
| `mculink_link_remove(index)` | marks the slot free | none |
| `mculink_link_step(index, now, line, tx_out, wake)` | `Pace`; takes the waiting frame | fills `tx_out`; may set the state to not answering (reason 1); returns transfer-now, or when to be called again |
| `mculink_link_done(index, ok, rx, start, edge, after)` | queues the received frame, or counts an error; the last-transfer time | sets the state: not answering (reason 2) on a failure, answering otherwise; returns whether a reader should wake |
| `mculink_link_write(index, frame, len, now)` | takes the frame if none waits; `-EAGAIN` while one does; `-EOPNOTSUPP` on the power controller | none |
| `mculink_link_outputs`, `_power_set`, `_released` | the power controller's fields; its frame composed again | none |
| `mculink_link_read(index, out, len)` | takes the oldest record | none |
| `mculink_link_readable`, `_frame_len`, `_counters` | nothing | none |

The file operations, and what each does beyond its return value:

| Operation | Side effects |
|---|---|
| `open` | allocates the per-file record; nothing on the bus |
| `read` | removes one record from the queue. May sleep, in the caller's context, when nothing waits |
| `write` | takes the frame if none waits and queues the device's work (a transfer follows when the pacing allows); otherwise `EAGAIN`, or waits until the slot frees when the file is blocking |
| `poll` | none: readable when a record waits, writable when no written frame does |
| unbind | the node goes, readers are woken and get `ENODEV` |

### Hot path

The transfer path: line interrupt, work item, one SPI transfer, wake the reader. Its
bounds, which the code enforces:

| Bound | Value | Enforced by |
|---|---|---|
| Work in the line's handler (a thread, under the fully pre-emptible kernel) | one GPIO read, one atomic store, one work item queued | `mculink_line_irq` |
| Transfers per device | one per 2 ms on a polled device; one per 1 ms at most on a gated one | `Pace.decide` |
| Bytes per transfer | the kind's read length, or the longer of its two lengths once a frame is written: 148 at most | the kind |
| Copies per frame | one into the queue, one out of it | `Queue.push`, `Queue.pop` |
| Queue | 64 records; a 65th drops the oldest and is counted | `Queue.push` |
| Memory | none allocated; 272 bytes of stack in `write`, 308 in `read`, under 40 in the Zig functions | static state |

Where it departs from the real-time rules its path keeps (the path from a device's interrupt to the
record a reader takes: work bounded by a stated count, nothing allocated after the device binds,
no lock and no wait, what differs between kinds a table of data; as xzii's
[design guide](../../../../../xzii/docs/design/design-guide.md#real-time-code) stated them),
with the task that removes each departure:

| Departure | Why it is there | Task |
|---|---|---|
| The path takes the device's mutex, which a reader also takes for the length of one copy | it keeps the Zig half single-threaded with no locking of its own | `mculink.rt-path` |
| It runs on a shared high-priority work queue, not a thread with a real-time priority of its own | the simplest thing that sleeps for the SPI transfer. The kernel is fully pre-emptible, so the line's handler is itself a thread and the work queue runs behind every real-time thread: the frame's time is taken when the handler thread runs, later than the edge by its scheduling delay. The time must be taken in a hard-interrupt handler that does nothing else, and the transfers moved to a thread with a priority | `mculink.rt-path` |
| The counters are only in debugfs, which the release kernel does not have | they began as a development aid | `mculink.counters` |
| The kinds table is in `dev.c` and the gap and time-out are single constants in `link.zig` | two numbers per kind were enough | `mculink.kinds-table` |

### What can go wrong, and the one answer to each

Every row is normal operation: the driver has this answer and no other.

| Condition | Answer |
|---|---|
| A microcontroller does not answer (the transfer fails) | the state record says not answering, reason 2; the frame that was being sent is not kept; the next event tries again |
| A ready line never comes | the state record says not answering, reason 1, after 500 ms; the written frame keeps waiting, and further writes are refused until it goes |
| A line stuck asserted, or a microcontroller that asks without pause | transfers continue at one per 2 ms; the state stays answering, since frames are arriving |
| The reader stops reading | the queue keeps the newest 64 frames; older ones are dropped and counted, and `seq` shows the gap |
| The device is unbound or its bus goes | the node goes with a `remove` event; open files get `ENODEV`; a later bind brings the node back with an `add` |
| Garbage on the wire | passed on as it came: the driver verifies nothing, and the program's check of the frame is the one check |

## Limits and budgets

| Limit | Value | From |
|---|---|---|
| Frame lengths | read 36, 20, 56, 24; written 116, 20, 96, 148 (`power`, `panel`, `mixer`, a jog) | stock on the unit |
| Period or gap | 2 ms on `power` and `panel`; 1 ms at least on `mixer` and the jogs | stock on the unit ([what the microcontrollers require](#what-the-microcontrollers-require)) |
| Ready time-out | 500 ms | far above any plausible transfer period, short enough to show on a panel |
| Receive queue | 64 frames per device | about 200 ms at the stock rate before a stalled reader loses frames |
| Bus speed | 1.5 MHz (`power`, `panel`), 2.5 MHz (`mixer`, jogs) | the stock board file |
| Transfer time | about 0.6 ms for 116 bytes at 1.5 MHz, about 0.5 ms for 148 at 2.5 MHz | arithmetic |
| Power-off wait | 3 s for the supply to go after the last frame starts | the unit went off within two seconds of the first one |

## How it is checked

| Check | Covers |
|---|---|
| zlktr-xz's `zig build test-deck` on the emulator, its runner the power controller's far end | the switch read on and off from replies with their check; a switch-off ends in the machine's own shutdown; a power-off asked with the switch back on logs `the supply is still on after 3000 ms: restarting` 3 s after the last frame and starts again, with no panic (key `4a89c67194ef`, zlktr-xz `a113e8e`, 2026-11-22). The kernel's `reboot: Power down` stands between the two lines: it is upstream's, printed before the power-off handlers run, and true of what was asked |
| `zig test drivers/misc/mculink/link.zig` (20 tests; run by `xz/build.sh` before any kernel is built) | a write refused while the frame before it waits and taken once it has gone; the check, against the power controller's reply at rest and stock's last frame as captured on the unit; every pacing rule, polled and gated; the record layout, exactly the read length, and per-device sequence numbers; zeros before the first write, the written frame on every transfer after, the longer length clocked; the power controller's frame composed from its fields, equal to stock's two frames byte for byte, accepted and without the request from the first transfer, unheld again when its writer closes, a written frame refused, asked and carried; the mixer's standby request and its answer; a failed check counted and not queued, the first exchange not counted; a polled reply queued only on a change and once after an open; the power switch read and its changes; the state record in every order; the full queue dropping the oldest |
| The kernel's emulator cases `link.*` and `power.*` (`xzemu`, [emu-cases](../../kernel/notes/emu-cases.md)), the five microcontrollers' firmware models as the far ends and the test root's `xzt` on the nodes; the run that note records | the five nodes bound from the tree; the polled two asked every 2 ms and never faster; the gated three clocked without pause while their lines stay ready, never closer than 1 ms; zeros of the longer length until the first write (refused at the far end), then the written frame on every transfer (accepted there); changes only, and once after an open; a record the header and exactly the read length, next in sequence, stamped; poll, the short buffer and wrong lengths; a frame for a polled or a gated device going out with its next transfer and staying; not writable while a frame waits, and a write then refused; 310 frames once each and in order with a reader beside; the state record at an open; the debugfs record of first transfers; spidev both ways with the shared bus kept apart, and one device event each when given back; the switch as a level and as one key press; the power controller's calls, frames and refusals; a power-off in stock's order (the mixer's request, its prepared, the last frame) ending with the supply gone. Not on the emulator, since no firmware model makes them (that note's Not built): a line that stays idle or never comes, not answering and its state records, a reply whose check fails; those are the host tests' above |

There is no fake microcontroller inside the driver. Frames in the emulator come from the
far end of the machine's bus sockets ([emulator](../../../../../xz-emu/docs/spec/README.md)),
through the same interrupt and transfer path a deck uses.

### The Zig object in the driver

The driver is built into the kernel image (`CONFIG_XZ_MCULINK`, a `bool`) from two objects: `dev.o` from C and `link.o` from Zig. What was verified, on
Linux 7.3.4 for 32-bit ARM with Zig 0.17.1:

| Point | State |
|---|---|
| How it is built | by a rule in `drivers/misc/mculink/Makefile`: `zig build-obj link.zig -target thumb-freestanding-eabi -mcpu=generic+v7a+soft_float -O ReleaseSmall -fno-stack-check -fno-stack-protector -fno-unwind-tables -fstrip`. The kernel is Thumb-2 (`THUMB2_KERNEL`), and so is the object |
| Floating point and NEON | none in the object (disassembly checked). A float operation would compile to a call to an EABI helper the kernel does not have, and fail at link |
| What it needs from the linker | the EABI memory helpers `__aeabi_memcpy`, `__aeabi_memclr`, `__aeabi_memclr8`. The kernel exports `memcpy` and `memset` but not those names; `dev.c` supplies the whole family as wrappers |
| 64-bit division | the object must not need `__aeabi_uldivmod`. The file divides a `u64` only by powers of two, which compile to shifts and masks; a division that needs the helper fails at link |
| Panics and safety checks | built `ReleaseSmall`: no safety checks are compiled in, so there is no panic path and no panic handler to supply. The checks run in the host tests, which build the same file in debug mode |
| Stack | the Zig functions use at most 36 bytes of frame; the largest frames are in `dev.c`, 308 bytes in read and 272 in write (a record or a frame on the stack), against the kernel's 8 KiB |
| Memory | no allocation in Zig: the state of all eight possible devices is static, about 142 KiB of `.bss` |
| Unwind tables | the object still carries a small `.ARM.exidx` section despite `-fno-unwind-tables`; the kernel is built with `ARM_UNWIND` and accepts it |
| Runs | built in, binds to the five microcontrollers and transfers in the emulator (zlktr-xz's `test-deck` on the key its `kernel.lock` names; xzii's whole check before it) |

Not verified: the driver on a unit; behaviour under memory pressure or with the kernel's
debugging options (lock checking, KASAN) on.

## Decisions

| Decision | Because |
|---|---|
| One device node per microcontroller, not one multiplexed device | the five are different devices; a reader waits on the ones it cares about, and a frame needs no bus tag |
| The kernel moves frames and does not interpret them | three of the five formats are unknown and all five will be refined against captures; that knowledge then lands in one place, the program's input code, without a kernel rebuild for each discovery |
| What a device is comes from its compatible | the device tree is the board description; a module parameter or a per-board table is a second one |
| One driver with a compatible per kind, not a module per kind | today the kinds differ only in two numbers. A kind gets its own driver when it has behaviour of its own; the power controller is the likely first (see Gaps) |
| The logic is Zig, every kernel call is C | Linux 7.3 has no Rust bindings for SPI drivers, GPIO interrupts or timers, and its Rust device-node binding hands out the device only through reference counting; a Rust half ended up as shared pointers, locks and unsafe calls into C, without the ownership checking Rust is chosen for. Zig has no kernel bindings either, so the split is honest: C talks to the kernel, Zig holds the state machine as plain data that the host can test, and the program is Zig too |
| The C half takes a per-device mutex around every call into the Zig half | the logic is then single-threaded per device and needs no locking of its own. The mutex is not held across the SPI transfer, so a reader or writer never waits for the bus |
| The device states are static, a slot per possible device | nothing is allocated or freed as devices bind and unbind, and a file left open on a device that went can be told so (a generation number per slot) without holding memory alive |
| Payload-only writes, a 16-byte header on reads | a write has nothing to say but the frame; a read needs the time and the sequence |
| No mock in the driver | a fake device belongs to the emulator, where it exercises the real interrupt and transfer path |

### The power controller's calls

On `/dev/mcu-power` only (any other node: `ENOTTY`). The controller's frame is the driver's:
composed from the fields below ([its protocol](power-controller.md)), never written whole; a
`write` to this node is refused (`EOPNOTSUPP`).

| Call | Number | Does |
|---|---|---|
| `MCULINK_IOC_OUTPUTS` | `_IOW(0xd8, 1, int)` = `0x4004d801` | 1 (up) or 0 (down); the file must be open for writing (`EBADF`), another value is `EINVAL`. Sets the request to release the mute and returns at once; the frame goes out with the next poll. For a holder that has set no state of its own, up also lights stock's settled lights (the frame is then stock's settled frame byte for byte) and down darkens them |
| `MCULINK_IOC_OUTPUTS_STATE` | `_IOR(0xd8, 2, int)` = `0x8004d802` | bit 0: what was asked (1 up); bit 1: a transfer has carried it to the controller. What the controller then does is its own: a release 2 s after the request and not before 10 s from its start; a request taken back after the release closes nothing |
| `MCULINK_IOC_POWER_SET` | `_IOW(0xd8, 3, struct mculink_power_state)` = `0x406cd803` | every field at once: `u8 lights[2][52]` (sent bytes 0 to 51 and 52 to 103), `u8 unmute`, `u8 standby_light`, `u8 reserved[2]` (zero); a value out of range is `EINVAL`. Returns at once |
| `MCULINK_IOC_POWER_GET` | `_IOR(0xd8, 4, struct mculink_power_state)` = `0x806cd804` | the fields as they stand |
| `MCULINK_IOC_OUTPUTS_WAIT` | `_IOW(0xd8, 5, int)` = `0x4004d805` | as `MCULINK_IOC_OUTPUTS`, returning only when a transfer has carried it: for a caller that is leaving. `ETIMEDOUT` if the link carried nothing for 500 ms; `EINTR` on a signal (the frame is set all the same) |

The node is writable (`EPOLLOUT`) again once the state last set has gone out on the wire,
as every node is once the frame last written has: that is how a writer knows a frame is out.
When the last file open for writing is closed the fields go back to the unheld state, and
the next holder starts from it.

### The first transfers after binding

With debugfs (the utility variant), the driver keeps every transfer of each link from binding
until 16,384 of them are kept, and gives them as `/sys/kernel/debug/mculink/<label>.first`.
The node's own queue holds the latest 64 good replies, and the program opens the node seconds
after binding: how a microcontroller answers in its first seconds, and when the DSP's host
comes up against the kernel's clock, is seen nowhere else.

| A record, little endian | |
|---|---|
| `u64` | when the transfer ended, `CLOCK_MONOTONIC` nanoseconds (the kernel log's clock) |
| `u32` | the transfer's number from 0 |
| `u16` | the reply's length (the kind's read length) |
| `u8` | 1 if the transfer went |
| `u8` | 1 if what was sent was not all zeros |
| the reply | the read length, as received, check or no check |

At a transfer a millisecond the mixer's and the jogs' 16,384 are about sixteen seconds; the
power controller's and the panel's, polled every 2 ms, about thirty-three.

## Gaps

| Gap | Task |
|---|---|
| Nothing the SoC sends closes the analogue mute once it was released (the controller's firmware, read twice independently, and the schematic); what was heard on the unit as the wound-down frame muting is not the controller's doing and is unexplained by it. The firmware is being run in a harness to show it by execution; [the audit](../notes/power-controller-audit.md#what-closes-the-mute) has what settles it | `mculink.power-fields` |
| The mixer's reply byte 0 bit 3 (`08`) is the mixer's idle flag, not a sign that it takes the host for present ([mixer.md](mixer.md)). On our kernel it was seen to fall after one transfer of zeros and return about a second (694 transfers) after the program's frames began, from one warm start: the firmware has no path for that, and under stock it holds from the second reply on. Not explained | `mculink.frame-layouts-rest` |
| The click 1.6 to 1.8 s into a boot and the pop at a reset (2026-12-05), and the history of what was heard since 2026-11-20 against the controller's own timing (a release not before 10 s from its start, then 2 s; none needed again after a warm reset): [the audit](../notes/power-controller-audit.md#the-click-at-a-boot). The composed frame, the unheld state and the power-off in stock's order are built; on the unit the test is the power switch off and on | `mculink.power-fields` |
| What each frame holds: [panel.md](panel.md), [mixer.md](mixer.md), [jog.md](jog.md), [power-controller.md](power-controller.md). What is still unread or unnamed is listed at the end of each | `mculink.frame-layouts-rest` |
| On all five links the transfer on the wire is as the driver assumes ([what the microcontrollers require](#what-the-microcontrollers-require)). The clock and the wire itself have not been looked at with an instrument | `mculink.on-unit` |
| The first exchange after boot is lost on the jog links (7 bits out of step) and on `power` (the reply all ones); `mixer` and `panel` answered from the first. The cause is not established, and the driver does not count it; that it stays the only one is to see with the driver on the unit | `mculink.on-unit` |
| The power switch and the last frame are built and shown on the emulator; on the unit they are shown only through spidev ([hardware](../../../../../xzii/docs/boards/xdj-xz/hardware.md#power-reset-and-the-power-switch)). To see with the driver there: the key on a press, the supply going at a power-off, zeros held for longer than stock's fraction of a second. Unmeasured on the unit: a last frame sent with the switch on (the emulator's controller ignores it, a guess), which of the last frame's bytes matter, a time limit beyond 93 s | `kernel.power-controller-driver` |
| The stock program's mixer and jog frames carry a counter that moves with every frame it writes; the driver resends the last written frame unchanged. By their firmware neither microcontroller minds: the mixer skips bytes 10 to 91 of a frame whose counter stands still and still takes bytes 0 to 7 ([mixer.md](mixer.md)); a jog passes over a record whose sequence it has seen ([jog.md](jog.md)). Not seen on the unit | `mculink.on-unit` |
| `CONT` on `power` and `panel` is not driven. The panel's is read by its firmware only in a factory test mode and in its update, and its request line is held low as stock runs ([panel.md](panel.md)): nothing to drive. The power controller's: [power-controller.md](power-controller.md), sent byte 108 | `mculink.frame-layouts-rest` |
| The transfer path shares a mutex with readers and runs on a work queue, not a real-time thread; jitter on the jog path is **to measure** | `mculink.rt-path` |
| Counters are unreadable on the release kernel (debugfs only) | `mculink.counters` |
| The per-kind numbers are split between `dev.c` and `link.zig` | `mculink.kinds-table` |
| The driver has not run on a unit: the links were exercised there through `spidev` ([what the microcontrollers require](#what-the-microcontrollers-require)) | `mculink.on-unit` |
