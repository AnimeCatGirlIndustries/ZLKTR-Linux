# mculink: spec

## Purpose

The XZ has five microcontrollers that the SoC talks to over SPI
([hardware](../../../../../xzii/docs/boards/xdj-xz/hardware.md), Panel buses on the schematic). Each is a
separate device with its own job:

| Name | Part | Job on the deck |
|---|---|---|
| `power` | ERP microcontroller (M16C), on the standby rail | standby and power controller: switches the main supply, holds the resets of the other microcontrollers and, by its net name, of the SoC |
| `panel` | PNL microcontroller (M16C) | panel controls and lights |
| `mixer` | mixer microcontroller (SH7269) | the mixer section's controls; host of the DSP |
| `jog-l`, `jog-r` | jog display microcontrollers (SH7269) | a jog wheel and its display |

The driver gives the deck program one device node per microcontroller, carrying that
microcontroller's frames in both directions with the time each arrived. It knows how to
move a frame and when; it does not know what a frame means.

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
| `request-gpios` | the request lines of `power` and `panel`, kept in the tree as wiring. The driver does not use them: stock never reads them and neither moves on the unit |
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
| What is sent | on every transfer the longer of the two lengths: zeros until the first write, then the frame last written (for the power controller, written or asked for by the outputs call); at the kernel's power-off, the power controller's last frame |
| **The power controller's protocol** | **[power-controller.md](power-controller.md) is the one statement of what the power controller does**, from its firmware (2026-12-05). Where a row below says otherwise it is superseded and the driver's change is in hand: the mute is closed from the controller's power-on until 2 s after the host's first frame with the release request (sent byte 109 bit 0), no sooner than 12 s after its power-up, and nothing the SoC sends closes it again but the power-down (byte 111 = 0x53: the mute at once, the supply 310 ms later, obeyed with the switch on too, ending in the controller's standby). The wound-down frame darkens lights and mutes nothing; frames failing their check (zeros) are ignored whole |
| The machine's outputs | the power controller holds the machine's analogue mute: with stock's settled frame standing on its link the outputs are open; clocked zeros, or sent stock's wound-down frame, they are muted, master and headphones alike, whatever the DSP mixes. Bringing them up and taking them down is the deck program's alone, when the deck is ready and when it ends (the owner's decision, 2026-11-20): the driver sends neither frame of its own accord, not at binding and not when the system goes down, and the supervisor does not either. The driver gives the program the call for it ([the outputs call](#the-outputs-call)), so stock's bytes are in one place. A kernel with no program, recovery included, leaves the outputs muted |
| One reader a node | a second open for reading is refused (`EBUSY`): records leave one queue and an open resets what its reader has been told. Writers are not counted, so one thread may read while another writes, on one shared file or two |
| When a write is taken | only while no frame written before it waits to go out: the node is writable (`EPOLLOUT`) exactly then; a non-blocking write is refused with `EAGAIN` and a blocking one waits. So each written frame goes out once, in the order written, and a writer that waits in its ring for `EPOLLOUT` is paced by the bus |
| A reply is checked | CRC-16/X-25; one that fails is counted and not queued. The first exchange after binding is not counted |
| The links stop at a frame's end on the way down | at a restart, a kexec or a halt every link stops after the transfer on the bus ends, so no frame is cut part way by the reset or the next kernel; at a power-off the power controller's link goes on, for the last frame. A cut frame is the likely source of a slip: on the unit the slips came after restarts from a kernel started by kexec (the power controller 6 bits, then the panel 3 bits), none after five restarts from a TFTP boot. With the stop (key `8088cc78ef2d`, zlktr-xz main `5b80cdf`, its test-deck passing): a restart, a kexec and a restart after that kexec on the unit, both links realigned 0 and bad-check 0; one run of each, against a chance of about 30% (power) and 5% (panel) a restart |
| A slipped device is realigned | a polled device's serial port counts bits from its own power-up, not from the chip select, and it is on the standby rail, so a slip of some bits lasts across our boots: every reply then fails its check though the device answers. On the unit on 2026-11-24 the power controller's replies were all its frame moved 6 bits late (they pass moved back), across several boots. When three replies in a row pass at the same slip of 1 to 7 bits, the next transfer clocks that many bits alone (one word, zeros out, its reply thrown away), which puts its frame back onto ours; not more often than every 100 ms. Logged at warning level, counted as `realigned` in the node's debugfs counters. The slip cleared at a boot that followed the unit being unreachable for some minutes (a mains cut, most likely), which fits the standby rail; the key with the realignment (`bd03c76ec2b1`, on zlktr-xz's main `13a48c3`, its test-deck passing) has since booted on the unit with the controller in step (bad-check 0, realigned 0): and on 2026-11-26 it ran: after a warm reboot from a kexec'd image (recovery from NAND before that), the boot's log has `its frame had slipped 6 bits: 6 bits clocked to bring it back` 9 ms after the node bound, the switch read 3 ms later, and the counters stood at bad-check 2, realigned 1 thereafter. Both slips seen were 6 bits, which points at a fixed cause (a whole number of clock edges the controller sees on some way down or up, such as the clock pad leaving or entering the ECSPI function at a reset or a kexec) rather than a transfer cut at a random bit; not shown |
| A device's reply is queued only when it differs from the last one queued | and once after every open and after the device was not answering, so a reader always starts with the present reply and is not woken by a device at rest |
| Received frames queue, 64 deep per device | when full, the oldest is dropped and `seq` shows the gap |
| The power switch | read from every good `power` reply; a change is logged, shown in the node's `switch` attribute, and switching off is one press of `KEY_POWER` on the driver's input device (`xdj-xz power switch`) |
| The kernel's power-off | the driver is a power-off handler: it sends the last frame on every transfer and waits up to 3 s for the supply to go. The power controller keeps the supply while its switch is on, so a supply still there after the wait means the switch was put back on: the driver says so (`power-off: the supply is still on after 3000 ms: restarting`; the power controller keeps it while its switch is on, the likely reason, but it acknowledges nothing) and restarts the machine, where upstream would return to init, which exits, and panic ("attempted to kill init"), restarting only by the panic timeout (the owner's decision, 2026-11-22) |

The driver never invents or repeats a received frame. Beyond the check and the switch byte
it does not interpret one.

### What the microcontrollers require

From the stock program's traffic and our transfers on the unit; the frames' contents, as the
program uses them, are in zlktr-xz's [links spec](../../../../../zlktr-xz/docs/components/deck/spec/links.md), and the stock
protocol as read off the unit in xzii's [panel protocol reference](../../../../../xzii/docs/boards/xdj-xz/panel-protocol.md) (the record).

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
| The rest of the power controller's frames | the driver reads nothing else of them. The power controller also scans controls and drives the deck's and pads' LEDs (the service manual, RRV4698 p. 20, RRV4699 UCOM 1/3: [`../xz-vault/manuals/pioneer-dj/xdj-xz/`](../../../../../xz-vault/manuals/pioneer-dj/xdj-xz/)), so its reply carries controls too: by zlktr-xz's static review of the stock host program (2026-11-24), reply bytes 24 and 25 become key events on change; sent bytes 0 to 51 and 52 to 103 are two 52-byte deck LED and control blocks, byte 109 is the host's mute-off field (1 once the engine is up) and byte 111 `0x53` is the standby request (the last frame). The service manual's start chart has an unmute request from the started main computer followed by a two-second wait. None of these but byte 27 and the two whole frames is shown on the unit |
| The last frame | when the kernel powers off the driver sends the frame after which the power controller removes the supply (all zeros but bytes 109 = `01`, 111 = `0x53`, and its check in 112 and 113) on every transfer until the supply goes |

In the emulator a polled microcontroller is a model that answers every transfer with its
present reply, as the real one does, and hands the test only the sent frames that differ
from the one before; the test sets the reply. The emulated power controller removes the
machine's supply when it has the last frame with its switch off, and not before.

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
| `mculink_link_write(index, frame, len, now)` | takes the frame if none waits; `-EAGAIN` while one does | none |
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
| `zig test drivers/misc/mculink/link.zig` (18 tests; run by `xz/build.sh` before any kernel is built) | a write refused while the frame before it waits and taken once it has gone; the check, against the power controller's reply at rest and stock's last frame as captured on the unit; every pacing rule, polled and gated; the record layout, exactly the read length, and per-device sequence numbers; zeros before the first write, the written frame on every transfer after, the longer length clocked; a failed check counted and not queued, the first exchange not counted; a polled reply queued only on a change and once after an open; the power switch read and its changes; the state record in every order; the full queue dropping the oldest |
| The kernel's emulator cases `link.*` and `power.*` (`xzemu`, [emu-cases](../../kernel/notes/emu-cases.md)), the machine's five sockets as the far ends and the test root's `xzt` on the nodes; on key `667da93315fd`, 2026-12-03, all 20 passed | the five nodes bound from the tree; the polled two asked every 2 ms and never faster (shortest gap 2.2 ms in the record of first transfers), the gated ones not at all while idle; zeros of the longer length until the first write, then the written frame on every transfer; changes only, and once after an open and after not answering; a record the header and exactly the read length, next in sequence, stamped; poll, the short buffer and wrong lengths; a frame for a polled device going out at once and staying, one for a gated device waiting for its line; not answering after 500 ms with other devices going on; not writable while a frame waits; 310 frames once each and in order with a reader beside; the state records in order; the debugfs record of first transfers; spidev both ways with the shared bus kept apart, and one device event each when given back; the switch as a level (`unknown` before a good reply) and as one key press; the outputs call's two frames and its refusals; a power-off with the switch off ending in the machine's shutdown, and with it on in a restart 3 s on, the driver's line and no panic |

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

### The power controller's settings against the findings

The driver's settings and frames for `power`, set against zlktr-xz's power-controller review
(2026-11-24: the stock host program read statically, the service manual) and the unit's
records. Offsets are the normalized wire order of this driver.

| Setting | The driver | The finding |
|---|---|---|
| Bus | ECSPI4, chip select 0, 1.5 MHz, mode 1, 8-bit words | the same; the far end is a clock-synchronous UART on the M16C, not an SPI peripheral, so its bit count does not restart at the chip select: hence the realignment of a slipped frame |
| Pace | a transfer every 2 ms, from binding | stock's period; not a protocol deadline |
| Length | 116 bytes clocked, the reply in the first 36 | the same |
| Checks | sent: CRC-16/X-25 over 0 to 111 at 112 to 113; reply: over 0 to 31 at 32 to 33 | the same |

| Sent bytes | `power_running` | `power_wound_down` | last frame | The finding |
|---|---|---|---|---|
| 0 to 51, 52 to 103 | stock's pattern | zeros, `01` in every fourth byte | zeros | the host's two 52-byte deck LED and control blocks |
| 49 and 101 (offset 49 of each block) | `08`, `48` | `00` | `00` | not named; with 51, the only bytes outside the blocks' LED pattern that differ between the two frames |
| 51 (offset 51 of the first block) | `01` | `00` | `00` | not named; stock's cold start writes `00`, toggles it about every quarter second from 12.1 s, holds `01` from 17.1 s |
| 105 | `80` | `80` | `00` | not named |
| 109 | `01` | `01` | `01` | the host's mute-off field, set to 1 once its engine is up |
| 111 | `00` | `00` | `53` | the standby request: with it the supply goes |

So byte 109 is `01` in the wound-down frame too, the frame with which the outputs were heard
to go quiet: the mute is not byte 109 alone. Bytes 49, 51 and 101 are where the two frames
differ outside the LED pattern, and byte 51 is the one stock moves at its start; which of
them is the mute is not shown. The service manual's start chart has the main computer
request the unmute, then a two-second wait. In the reply the driver reads byte 27 (the
switch); the host turns bytes 24 and 25 into key events on change, which reach a reader of
the node in its records and nothing else.

### The outputs call

On `/dev/mcu-power` only (any other node: `ENOTTY`), two `ioctl`s whose argument points at a
32-bit integer:

| Call | Number | Does |
|---|---|---|
| `MCULINK_IOC_OUTPUTS` | `_IOW(0xd8, 1, int)` = `0x4004d801` | writes 1 (up) or 0 (down); the file must be open for writing (`EBADF`), another value is `EINVAL`. Up: stock's settled frame (`power_running` in `link.zig`, with its check) becomes what is sent, from the next poll and on every one after. Down: stock's wound-down frame (`power_wound_down`), the same way. Either replaces whatever stood before, at once |
| `MCULINK_IOC_OUTPUTS_STATE` | `_IOR(0xd8, 2, int)` = `0x8004d802` | reads what was last asked: 1 up, 0 down, -1 nothing since the node was bound, or a frame written to the node has since replaced it. After a rebind it is -1 and zeros are on the link: the outputs are down and the program brings them up again |

A frame written to the node still replaces what the call set, as for every kind; the program
writes none to the power controller today. The call returns when the frame is set, not when it
has gone out: the power controller is polled about every 2.8 ms.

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
| The outputs call runs on the unit and in xzii's whole check (key `a6b8afad8f40`, xzii `f3f5e150`): the program opens the outputs at deck ready and takes them down at a requested stop, and writes the power controller no frame itself. At the kernel's power-off the driver still sends the last frame, which removes the supply, with whatever the program left standing before it; that the program's down comes first is the program's. Which bytes of either frame the power controller looks at is not known (against the settled frame the wound-down one differs, beyond the lights, in bytes 49 and 97) | `mculink.power-running` |
| The mixer's reply holds byte 0 = `08` while it takes the host for present: `08` under stock from its first frame; on our kernel dropped by one transfer of zeros and back about a second (694 transfers) after the program's frames begin. Read from one warm start; what the mixer and the DSP do from a cold power-on is not recorded | `mculink.on-unit` |
| The release of the analogue mute on the unit (2026-11-20): by stock's settled frame written by hand, clean; sent by a driver default from binding (key `d02e8f4d5340`, 0.7 s) and two seconds after it (key `ef19b3434062`, 2.697 s), a transient that clips; ten seconds after it (key `b8c59330478a`), clean, the tone heard with nothing written by hand; on a settled system with no stream open, the faintest tick. At the two-second release the mixer's reply had held byte 0 = `08` for 0.45 s and the program's streams were not running; by the program's call at deck ready, 4.937 s up (key `a6b8afad8f40`), a mild click on channel 1; a requested stop and the next start on a machine minutes up, clean. In that boot's records the power controller's reply holds byte 7 = `80` from its second exchange (0.695 s) to 2.621 s and `00` after (under stock, whose first exchange is about 10.97 s after its kernel starts, byte 7 is `00` in every reply of both traced starts: the stretch is the controller's own time since the restart, not set off by the link), the mixer's byte 0 is back at `08` from 2.172 s, and no reply's status changes after 2.621 s: the links were still for 2.3 s at the mild click and for 8.1 s at the clean release, so what settles is not a state the links carry. The display was taken over 33 ms before that release (4.903 s), which is not ruled out as its cause. What the clean release needs is not known; the driver has no default and the wait, if any, is the program's. Heard again on 2026-11-28 at 1.3 s after the kernel's start (zlktr-xz); its program now waits 10 s from the kernel's start (`config.control.outputs_after_ms`), heard clean by the owner. Stock's own time for its first whole frame: 11.07 s and about 11.27 s after its kernel starts. A stock cold start captured on the unit (2026-11-24, xzii-services' stock-capture, read out by zlktr-xz): the program writes the power controller from 11.00 s; byte 51 is `00` to 12.14 s, turns over about every quarter second, and holds `01` from 17.08 s, from when the frame is exactly `power_running`. Whether byte 51 is the mute or a light (a quarter-second blink is a light's rhythm) is not known; if it is the mute, stock opens the outputs about 6 s after its first frame Which bytes of the settled frame matter, and whether zeros put the mute back, are not known | `mculink.power-running` |
| What each frame holds is the program's, not this driver's; the fields found so far are in zlktr-xz's [links spec](../../../../../zlktr-xz/docs/components/deck/spec/links.md) and [jog display spec](../../../../../zlktr-xz/docs/components/deck/spec/jog-display.md) | `mculink.frame-layouts` |
| On all five links the transfer on the wire is as the driver assumes ([what the microcontrollers require](#what-the-microcontrollers-require)). The clock and the wire itself have not been looked at with an instrument | `mculink.on-unit` |
| The first exchange after boot is lost on the jog links (7 bits out of step) and on `power` (the reply all ones); `mixer` and `panel` answered from the first. The cause is not established, and the driver does not count it; that it stays the only one is to see with the driver on the unit | `mculink.on-unit` |
| The power switch and the last frame are built and shown on the emulator; on the unit they are shown only through spidev ([hardware](../../../../../xzii/docs/boards/xdj-xz/hardware.md#power-reset-and-the-power-switch)). To see with the driver there: the key on a press, the supply going at a power-off, zeros held for longer than stock's fraction of a second. Unmeasured on the unit: a last frame sent with the switch on (the emulator's controller ignores it, a guess), which of the last frame's bytes matter, a time limit beyond 93 s | `kernel.power-controller-driver` |
| The stock program's mixer and jog frames carry a counter that moves with every frame it writes; the driver resends the last written frame unchanged, so the counter moves only when the program writes. Whether those microcontrollers mind is to see on the unit | `mculink.on-unit` |
| `CONT` on `power` and `panel` (SoC outputs of unknown meaning) is not driven | `mculink.frame-layouts` |
| The transfer path shares a mutex with readers and runs on a work queue, not a real-time thread; jitter on the jog path is **to measure** | `mculink.rt-path` |
| Counters are unreadable on the release kernel (debugfs only) | `mculink.counters` |
| The per-kind numbers are split between `dev.c` and `link.zig` | `mculink.kinds-table` |
| The driver has not run on a unit: the links were exercised there through `spidev` ([what the microcontrollers require](#what-the-microcontrollers-require)) | `mculink.on-unit` |
