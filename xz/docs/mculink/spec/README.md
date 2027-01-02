# mculink: spec

## Purpose

The XZ has five microcontrollers that the SoC talks to over SPI
(hardware, Panel buses on the schematic). Each is a
separate device with its own job:

| Name | Part | Job on the deck |
|---|---|---|
| `erp` | ERP microcontroller (M16C), on the standby rail | standby and power controller: switches the main supply, holds the resets of the other microcontrollers and, by its net name, of the SoC. On the SoC's link it is also the two decks' surface: its reply carries their keys with the power switch, its frame their lights ([power-controller.md](power-controller.md)) |
| `panel-update` | PNL microcontroller (M16C; PANELM in the update, the host's "Sub micon") | scans the mixer section's keys and knobs and drives its lights, for the mixer's microcontroller: none of it travels on the SoC's link, which is its update port (the schematic's "For Update from i.MX"; [panel.md](panel.md)) |
| `mixer` | mixer microcontroller (SH7269) | host of the DSP: its reset, start and parameters; the converters, the master attenuator, the faders, the level meters; the panel microcontroller's master |
| `jog-l`, `jog-r` | jog display microcontrollers (on this unit the i.MX RT variant of the board, by its configuration and version; the original board's is an SH7269) | a jog wheel, its touch, PLAY and CUE, four key lights, the ring and the display |

What each microcontroller does with its frames, field by field, with the stock program's
names, its states, and what an emulator's model must do, is one file a link. They are the
one statement of it for the driver, the emulator and zlktr-xz's program:

| Link | Its protocol | How far it is established (2026-12-05) |
|---|---|---|
| `erp` | [power-controller.md](power-controller.md) | from its firmware: the frame, the reply, the states, the mute and the power-down. Not known: two reply words, one key |
| `panel-update` | [panel.md](panel.md) | from its firmware and the host, whole: three constant blocks out, their echo back; both replies seen in the traced stock starts; its framing by chip select executed in a harness (2026-12-06). Not read: its update's protocol, its link to the mixer's microcontroller |
| `mixer` | [mixer.md](mixer.md) | from its firmware (two readings) and the host: the transfer, every sent field's use, the states (start-up flag, one-way standby, test), what it controls. Partly: the reply (the effects' state, some switches and keys not named), four settings not named, the DSP's parameters. Reply byte 0 bit 3 in our starts is read as a pulse at the DSP's input; two starts' pulse is not explained |
| `jog-l`, `jog-r` | [jog.md](jog.md) | from the RT firmware and the host: the transfer, the header, both records, the six kinds, the status record, the reply, the states. Partly: what the display draws for some fields, a few status fields. Not read: the SH board's firmware. Not measured: its start's 6 s, the counts a turn |

Everything in them marked FW or HOST was read statically and not run, but where it is also
marked executed (the power controller's firmware, run in a harness); what was also seen on the
unit is marked TR there. The tasks for what is still unread: `mculink.frame-layouts-rest`.

The driver gives the deck program one device node per microcontroller, carrying that
microcontroller's frames in both directions with the time each arrived. It knows how to
move a frame and when. Of what a frame means it knows only what it acts on: every reply's
check; the power controller's frame, which it composes ([its protocol](power-controller.md)),
and the power switch in its reply; when the controller's analogue mute opens, by the
controller's own timing from what it was sent and when (no reply byte reports it); and, at the
kernel's power-off, the mixer's and the jogs' standby request (sent byte 0 bit 7) and their
answer (reply byte 0 bit 7).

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
| `pioneerdj,xdj-xz-erp-mcu` | 36, 116 bytes | every 2 ms, start to start, and at least 1 ms after a transfer's end | `erp` |
| `pioneerdj,xdj-xz-panel-mcu` | 20, 20 bytes | once for each frame written, at least 2 ms after a transfer's end; never otherwise | `panel-update` |
| `pioneerdj,xdj-xz-mixer-mcu` | 56, 96 bytes | while `ready-gpios` is asserted | `mixer` |
| `pioneerdj,xdj-xz-jog-mcu` | 24, 148 bytes | while `ready-gpios` is asserted | `jog-l`, `jog-r` |

| Property | Meaning |
|---|---|
| `label` | the device's name: the node under `/dev`. Required |
| `ready-gpios` | the microcontroller allows a transfer while this line is asserted (low on the XZ). Required for `mixer` and the jogs |
| `pioneerdj,src` | on `erp`: the SRC (`&src`), whose GPR10 only a power-on reset clears. The driver keeps two bits there: whether this boot followed a supply-on, and whether the controller has taken the mute's release ([the mute](#the-power-controllers-mute)). Without it a start is taken as cold with the mute closed |
| `request-gpios` | the `REQ` lines of `erp` and `panel-update`, kept in the tree as wiring, active high. Each is an output its microcontroller's firmware holds low as the deck runs and moves only in a factory test mode or an update ([power-controller.md](power-controller.md), byte 108; [panel.md](panel.md)): not a request for a transfer. The driver does not use them: stock never reads them and neither moves on the unit |
| `spi-max-frequency`, `spi-cpha` | the bus's speed and mode, as for any SPI device |
| `spi-cs-hold-delay-ns` | on `panel-update`: 150 us, so that the select is low for at least 257 us, longer than any interval between its firmware's readings of it ([panel.md](panel.md#the-transfer)). The SPI core applies it before it releases the GPIO select |

The lengths and the polled period are stock's on the unit; a gated link transfers once each
time its ready line is asserted, faster than stock: [stock's timing](#stocks-link-timing). Stock
polled the panel's port as well; nothing on the deck needs it to (panel.md), so here it is
written.

## Behaviour

Each device is independent: its own line, its own queue, its own timer, its own state.
One that fails does not delay another, including the two that share ECSPI4.

When a device transfers and what moves (`Pace` and `Link` in `drivers/misc/mculink/link.zig`,
tested on the host); the numbers and the reasons are in
[the table of kinds](#the-table-of-kinds):

| Rule | |
|---|---|
| The polled device (`erp`) transfers from the moment it binds, every 2 ms from one transfer's start to the next's, as stock | it has no line to act on, and its replies carry the power switch and the deck's keys while its frame carries the lights and the mute's release, so a timer paces it. (Until this rule the period ran from a transfer's end, which put the polls about 2.6 to 2.8 ms apart: [the audit](../notes/power-controller-audit.md#what-the-driver-did-at-each-moment-and-does-now)) |
| The written device (`panel-update`) transfers once for each frame written to it, and never otherwise | it is the panel microcontroller's update port: the schematic (MAIN 1/15, "For Update from i.MX"; the block diagram, "SPI/CS For only update"), and its firmware, which only echoes what the SoC sends, while every key, knob and light of the mixer section travels on the mixer microcontroller's own link ([panel.md](panel.md)). Polled every 2 ms as stock did, it counted failed checks while the program ran its lights (36 in 1.56 million transfers on the unit, 2026-12-06, release from its flash): its firmware reads its select once per scan tick, 123 to 144 us apart in the firmware harness, and a 107 us frame can fall between two readings, after which the next transfer is answered with zeros (panel.md, the transfer) |
| A device framed by its chip select is not clocked sooner than its re-arm time after its last transfer ended: 1 ms for `erp`, 2 ms for `panel-update` | both arm their port again only some readings after the select goes high, and a transfer begun sooner is not received and reads back all zeros. The power controller's firmware, run in the harness, takes 0.4 to 0.85 ms (the kernel position, 2026-12-05): with the panel's port on the same bus a transfer can wait for the other's after its recorded start, and the 2 ms grid alone then brought the next one too soon (on the unit on keys a396bc29 and 651398ba, up to eight zero replies in a start; stock keeps no such gap, and 24 % of the power controller's replies in its cold-start trace are zeros, nearly all after a gap under 0.6 ms). The panel's arms at its third high reading after a low one and is enabled at the fourth: 0.55 ms at the latest in its harness, up to 1 ms in stock's trace (the kernel position, 2026-12-06); twice that. An all-zero reply fails its check: counted as `bad-check`, delivered to no one, the frame carried by the next transfer |
| A gated device (`mixer`, the jogs) transfers once each time its ready line is asserted, with no least gap: after a transfer the driver waits to see the line go away and come back before it clocks again | the rule: the driver acts on the signal a microcontroller emits where there is one, not on a timer (the owner's). The microcontroller paces the link by its line; idle, it costs nothing. A frame written while the line is not asserted waits for it, however long: a line that does not come is a device starting (a jog's 6 s), busy or held in reset by the power controller, which nothing on the SoC tells apart, so it is rest, not a fault, and no timer stands in for an event that does not exist (the owner, 2026-12-06: the 500 ms ready time-out, which made it "not answering", is gone). This runs faster than stock ever did: about 2,200 to 2,700 exchanges a second with the mixer by its frame and ready-drop times, against stock's 998 ([stock's timing](#stocks-link-timing)); on the unit it shows no bad check and costs a quarter of the four processors (2026-12-24), for which a period on the line is proposed ([the gated links' pacing](#the-gated-links-pacing-the-firmware-stocks-host-and-two-changes)). It replaced a least gap of 1 ms from a transfer's end, under which the unit exchanged about 705 times a second with the mixer and 625 with each jog (key `c011bf6b00b6`, 2026-12-05) |
| What is sent | on every transfer the longer of the two lengths. The panel's port, the mixer and the jogs: the frame last written (the panel's port is clocked for none other); the mixer and the jogs zeros until the first write, then the frame last written, which stays after its writer has closed the node (zeros are no frame to a microcontroller: each drops a frame whose check fails). The frame's counter (the mixer bytes 8 and 9, a jog's 78 and 79, high byte first) and its check (the last four bytes: the CRC, then two zeros) are the driver's, stamped on every transfer; the program writes content only and what it puts there is overwritten (the owner, 2026-12-06: the program reads and writes and does not manage the device). The counter is 1 on the first transfer that carries content after binding and moves by one on every transfer that carries content while a file is open for writing on the node, wrapping to 0; with none open the frame goes out exactly as it last went, its counter standing, as stock's wire does when its program has stopped ([notes/write-ring.md](../notes/write-ring.md)). The node's `counter` attribute says the counter last sent. The panel's port: its check stamped likewise. The power controller: never zeros and never a written frame; the frame the driver composes ([its protocol](power-controller.md)); at the kernel's power-off, the last frame |
| The machine's outputs | the power controller holds the machine's analogue mute and releases it on a request in its frame (`bMuteOff`, the stock host's name; `mute_off` in the state calls: [its protocol](power-controller.md)). The driver never asks by itself. From the first transfer after binding until a program sets a state: a frame the controller accepts, the release not requested, the lights dark. Held: what its holder asks through [the state calls](#the-power-controllers-calls). Once the last file open for writing is closed (a program stopped, or died): the same state with the release no longer requested, every light as it stood, so that the end of a program switches no light with the outputs open. An ordered stop is as quiet only if the program asks for no dark lights itself: the mute call's 0 darkens the lights of a program that set none by `MCULINK_IOC_ERP_SET`, so a program that restarts sets its lights by that call and ends without the mute call's 0. Bringing the outputs up is the deck program's alone (the owner's decision, 2026-11-20); a kernel with no program, recovery included, never asks. Once the controller has released the mute nothing the SoC sends closes it: only the controller's power-down does. So across a restart, a kexec, a halt, a program's stop or its death the outputs are as the last release left them, and the driver does nothing that pretends otherwise: no hardware the SoC reaches can mute them (the schematic: [the audit](../notes/power-controller-audit.md)). Whether the mute is open the driver derives from the controller's timing and says in the mute state ([the mute](#the-power-controllers-mute)) |
| One reader a node | a second open for reading is refused (`EBUSY`): records leave one queue, and an open empties it and resets what its reader has been told. Writers are not counted, so one thread may read while another writes, on one shared file or two |
| When a write is taken | only while no frame written before it waits to go out: the node is writable (`EPOLLOUT`) exactly then; a non-blocking write is refused with `EAGAIN` and a blocking one waits. So each written frame goes out once, in the order written, and a writer that waits in its ring for `EPOLLOUT` is paced by the bus |
| A reply is checked | CRC-16/X-25; one that fails is counted and not queued. The first exchange after binding is not counted |
| The links stop at a frame's end on the way down | at a restart, a kexec or a halt every link stops after the transfer on the bus ends, so no frame is cut part way by the reset or the next kernel; at a power-off the power controller's link goes on, for the last frame. It was built against a cut frame as the source of a slip, which the firmware does not bear out (next row): on the unit the slips came after restarts from a kernel started by kexec (the power controller 6 bits, then the panel 3 bits), none after five restarts from a TFTP boot. With the stop (key `8088cc78ef2d`, zlktr-xz main `5b80cdf`, its test-deck passing): a restart, a kexec and a restart after that kexec on the unit, both links realigned 0 and bad-check 0; one run of each, against a chance of about 30% (power) and 5% (panel) a restart |
| A slipped device is realigned | by their firmware both devices framed by a chip select frame a transfer by the chip select and throw a cut one away at the next arming ([power-controller.md](power-controller.md#the-transfer), [panel.md](panel.md#the-transfer)); yet slips of some bits were seen on the unit, lasting across our boots (both devices are on the standby rail), every reply then failing its check though the device answers. What causes a slip and why it lasts is not established ([panel.md](panel.md#the-transfer)). On the unit on 2026-11-24 the power controller's replies were all its frame moved 6 bits late (they pass moved back), across several boots. When three replies in a row pass at the same slip of 1 to 7 bits, the next transfer clocks that many bits alone (one word, zeros out, its reply thrown away), which puts its frame back onto ours; not more often than every 100 ms. Logged at warning level, counted as `realigned` in the node's `stats`. The slip cleared at a boot that followed the unit being unreachable for some minutes (a mains cut, most likely), which fits the standby rail; the key with the realignment (`bd03c76ec2b1`, on zlktr-xz's main `13a48c3`, its test-deck passing) has since booted on the unit with the controller in step (bad-check 0, realigned 0): and on 2026-11-26 it ran: after a warm reboot from a kexec'd image (recovery from NAND before that), the boot's log has `its frame had slipped 6 bits: 6 bits clocked to bring it back` 9 ms after the node bound, the switch read 3 ms later, and the counters stood at bad-check 2, realigned 1 thereafter. Both slips seen were 6 bits, which points at a fixed cause (a whole number of clock edges the controller sees on some way down or up, such as the clock pad leaving or entering the ECSPI function at a reset or a kexec) rather than a transfer cut at a random bit; not shown |
| A device's reply is queued only when it differs from the last one queued | and once after every open and after the device was not answering, so a reader is not woken by a device at rest |
| An open for reading starts from the present | the reader is given the state record, then the next good reply: what was queued while no reader held the node, or left unread by an earlier one, is passed over, since a program would take old replies for presses. `seq` counts every reply queued since the binding, so the first one's, less what an earlier reader had read, says how many went by. The open counts none of them as dropped; what overran the queue before it was counted then. An open for writing alone passes over nothing. A written device (`panel-update`) has no reply until a frame is written |
| Received frames queue, 64 deep per device | when full, the oldest is dropped and `seq` shows the gap |
| The power switch | read from byte 27 bit 0 of every good `erp` reply; a change is logged, shown in the node's `switch` attribute, and switching off is one press of `KEY_POWER` on the driver's input device (`xdj-xz power switch`) |
| The switch back on while the controller waits | once the switch is off the controller waits 100 s for the last frame; the switch back on during that wait makes it power down by itself, the supply off 318 ms later, whatever the SoC does ([its protocol](power-controller.md#the-power-switch-the-second-key-the-power-down)). The driver, reading the switch on again after it read it off, logs a warning and calls `emergency_sync()` and `emergency_remount()`, so that what can reach the flash in that time does and the file systems are left read-only |
| The kernel's power-off | the mute closes first. The power controller is sent its last frame on every transfer: it lowers the mute line 8 ms after the first it takes and removes the supply 310 ms after that, 318 ms after the frame (its firmware, executed), whatever its switch says; with the switch on the machine then stands by, the standby light lit, until the second key or the switch. Taken is a transfer that carried the frame and came back with a reply that passes its check; the driver waits for it, then 10 ms more. Then the mixer and both jogs are sent their standby request at once: the frame last written with byte 0 bit 7 set, its counter and check stamped as every frame's. One that no program wrote to since the kernel's start (in recovery the mixer, and a jog that the self test did not light) is not asked and not waited for: the frame to ask it on would be one made up by the driver, with every setting in it zero. Their links keep running, and from then on those nodes take no written frame (`EAGAIN`; a blocking write waits until the power goes), which would take the request away. The mixer then holds the DSP in reset, about 82 ms after the request, and the converters are powered down; a jog puts out its backlight, ring and four lights and drops its display: all with the mute closed. Stock asks them first and the power controller last; with the mute open until then, a jog slow to answer let the DSP's reset through to the outputs. Each one's "standby prepared" (reply byte 0 bit 7; a jog's comes in its reply two transfers after the frame, [jog.md](jog.md)) is waited for, all together, at most 200 ms, and said: the transfer that brings each answer wakes the wait, nothing polls, and the supply goes on time without them. A last frame not taken in 3 s is said once (`power-off: the power controller has not taken the last frame in 3000 ms; it is still being sent`), the link is realigned as at any time if it has slipped, and the mixer and the jogs are then not asked until it is taken: with the supply staying and the mute open, a DSP held in reset would be heard and stay silent. A supply still there 3 s after the answers' wait is said once too. The mixer's and the jogs' requests are sent here only: the mixer lets the DSP go again at nothing short of a power cycle and a jog's display comes back only at its reset, so a restart, a kexec, a halt and a closed node never send them |

The driver never invents or repeats a received frame. Of a reply it reads only the check, the
power switch and the mixer's and the jogs' "standby prepared"; of a sent frame it sets only the
mixer's and the jogs' standby request, at the power-off, and the power controller's, which it
composes.

### The power controller's mute

No reply byte reports the mute, so the driver derives it from what the controller was sent and
when, by its firmware's timing ([power-controller.md](power-controller.md#the-mute); `Mute` in
`link.zig`, tested on the host), and gives it as `MCULINK_IOC_MUTE_STATE` bit 2:

| Rule | |
|---|---|
| The timer's end | the controller's 10 s timer ends 10.44 s after it released the resets. The kernel places that release `mark` microseconds before its clock's zero, `mark` the loader's record of its jump (`/bootstage/stage@3`, "kernel jump": its `timer_get_us()` at the jump, from its GPT timer started early in its `board_f`, a TFTP fetch included; xz-uboot's `board/pioneerdj/xdj_xz/stage.c`), or at the zero itself without the record (the emulator's direct start). The boot ROM's time before the loader's timer starts and the kernel's own before its clock starts are not counted, since nothing on the i.MX6 counts from the reset's release: the release is placed no earlier than the truth, so the opening never sooner |
| Received | a frame counts as received at the end of the transfer that carried it, and only from a transfer whose reply passed its check (the controller's port was armed for it); the last frame of a power-off counts for nothing |
| The opening | the request first carried once the timer has ended: 2 s after that transfer. A request standing when the timer ends: 2.24 s after the end (taken at the controller's next main-loop step, 0.24 s on). A request taken back before it was taken counts for nothing (the firmware reads byte 109 only when it changes); once taken, byte 109 is no longer read and the opening goes ahead |
| Seen | on every transfer of the power controller, polled every 2 ms from binding to the power-off whether its transfers work or not: bit 2 sets within one period of the opening's time, never before it; the waiting calls with 2 are woken then |
| Closed | never again by anything the SoC sends: only a power-down, after which the next start is a supply-on |
| Cold or warm | the first binding of a boot reads SRC_GPR10 bit 0 (COLD_SEEN): clear, the boot followed a supply-on (a power-on reset), and the driver sets bit 0 and clears bit 1; set, a warm reset (a restart, a kexec, the watchdog), which the controller does not see. Bit 1 (RELEASED) is set when the controller takes the release: from then it opens the mute 2 s later whatever the SoC does, so a restart inside those 2 s finds it open too (setting it only at the opening left that window to a start that then took the mute for closed). A start finds the mute open when bit 1 is set (a warm start after a run in which the controller took the release, or a later binding of the same boot); otherwise its timing is placed as a cold start's on this boot's clock, which for a warm start is later still than the truth (the timer began at the last supply-on). Bit 3 says a warm start. Both bits are right from the node's creation, before any call or transfer |

### What the microcontrollers require

From the stock program's traffic and our transfers on the unit. What each microcontroller
does with a frame is in its own file ([the table above](#purpose)).

| Requirement | Why it is so |
|---|---|
| A frame ends with a CRC-16/X-25 over the bytes before it, stored high byte first, then two zero bytes; both directions, every link | every frame stock sends and receives has it |
| 8-bit SPI words, mode 1; the bytes as received are the reference's *normalized* order, which is this driver's | the check passes on the bytes as received on all five links (the stock driver uses 32-bit words and its buffers have each four bytes reversed) |
| Every transfer clocks the longer of the two lengths, zeros before the program's first write; from it on, the last written frame | a gated microcontroller sends its whole frame, that long, however few bytes a transfer clocks, and what a transfer leaves starts the next one: clocked at the read length, 6 jog replies in 7 and 1 mixer reply in 2 failed their check on the unit until the first write. Zeros of the whole length are answered with frames that pass; the mixer's and jogs' written frames carry a counter the program moves |
| `erp` is polled every 2 ms, start to start; `panel-update` is transferred for a written frame only; `mixer` and the jogs transfer once each time their ready line is asserted | the polled period is stock's ([stock's timing](#stocks-link-timing)); stock never reads the request lines of `erp` and the panel, and neither moves; the panel's port is its update port (panel.md). A gated microcontroller asks for each transfer with its line, and the driver acts on that signal rather than on a timer (the owner's rule), which is faster than stock's 1 ms pacing; the unit shows no bad check and a CPU cost, for which a period on the line is proposed ([the gated links' pacing](#the-gated-links-pacing-the-firmware-stocks-host-and-two-changes)) |
| The first exchange after binding is not a fault | the jog displays answer it 7 bits out of step, under stock as through `spidev`; from the second exchange on they are in step. `erp` answered it all ones in the sittings before 2026-12-05; on 2026-12-05 its first reply to the driver passed its check ([the audit](../notes/power-controller-audit.md#what-the-driver-did-at-each-moment-and-does-now)) |
| The mixer takes its ready line away for 13 to 81 us after a transfer | measured; a 96-byte transfer takes about 370 us |
| The buses run by interrupt, without DMA | their transmit script is a SDMA RAM script, which the kernel does not load ([kernel spec](../../kernel/spec/README.md#source-and-our-changes)) |

### Stock's link timing

The reference, measured from two captures of stock, every transfer logged
(112 s of a cold start, 2026-11-24; the mixer's crossfader curve changed, the archived deck project's bench, 2026-11-16).
Stock's driver (`arch/arm/mach-mx6/subucom_spi_rdy.c` and `subucom_spi.c` of the stock 3.0.101
tree) paces every link by a timer re-armed before each transfer, its period set by the program:
1 ms for the mixer and the jogs, 2 ms for bus 3. It waits on a ready line by polling it (busy
waits of 100 us).

| Link | Start to start, median | A second |
|---|---|---|
| `mixer` | 999 us | 997.7 |
| each jog | 1000 us | 997.6 |
| `erp`, `panel` | 1986 and 1980 us | about 404 to 449 (the median is 2 ms; stretches of up to 6 ms, while the shared bus or the power controller's long transfer holds it, bring the mean down) |

After a gated transfer stock waits only what is left of its millisecond: from a transfer's end
to the next start was seen as short as 7 to 13 us.

### The gated links' pacing: the firmware, stock's host, and two changes

What the mixer's and the jogs' firmware and stock's host do about when a transfer starts, read
for two changes to the driver proposed on 2026-12-24, (a) built and (b) not: (a) the ready line
interrupts on its assertion only; (b) the gated links paced on a grid, the line still the
trigger, each link's period to choose by measurement on the unit. Without
(b) a link has one transfer per assertion and no least gap. Sources: FW, each
microcontroller's firmware read statically (the mixer's and the
RT jog's link tasks, 2026-12-05; read again for this by the kernel audit on 2026-12-24, which
kept no record of its own); HOST, stock's kernel driver source and its program, read, for
comparison; TR, measured on the unit; INF, inferred.

Based on that analysis, the protocol is this.

| Topic | What is so | From |
|---|---|---|
| Who sets the rate | the host. Neither firmware holds a period for the link, a least interval or a time-out on its line. 1 ms is stock's program's setting of its driver's interval (the driver's own default is 3 ms) | FW; HOST; TR |
| Stock's host and the line | a one-shot timer wakes a real-time thread (priority 98), which reads the line as a level (100 us busy waits, a 1 ms sleep every tenth), arms the timer again one kernel tick ahead and transfers. It uses no edge of the line and does nothing at its release | HOST |
| Stock's 1 ms | the kernel's tick, not a least interval: the timer armed at a start fires at the next tick, 0 to 1 ms later, and a tick that falls during a transfer leaves the thread's flag set, so the next transfer follows as soon as the line is ready (7 to 13 us after the last one's end, above). A late transfer is caught up, and the rate holds at 998 a second | HOST; TR |
| Stock's processors | stock's driver binds its transfer threads to CPU 0, and stock's start script runs a helper that sets the interrupts: the SDMA's to CPU 3 (isolated, the audio's), the network's and USB's wake-up to CPU 2, the display's and the GPU's to CPU 1, every other, the SPI's among them, to CPU 0. Read back on the unit under stock (2026-11): the four SPI interrupts on CPU 0, the SDMA's on CPU 3, the network's on CPU 2, the GPU's left on all four. In stock's trace the shared bus's transfers also ran in work-queue threads on CPUs 0 to 2. So stock too had every link interrupt on one processor, at about two thirds of our transfers (some 3,850 a second against 5,816) | HOST (the standby position's reading, 2026-12-24; the helper not read again here); TR, the read-back seen again here |
| What stock's program sends | the mixer's frame content fresh every 2 ms, a jog's status about every 10 ms; the driver repeats the standing frame between | HOST; TR |
| The mixer's line | low once the reply is built, its check stamped and both DMA channels armed; high at the 96th received byte and kept high for the check, the frame's use and the next reply (13 to 81 us); kept high 2 ms after a bad check, a receive error or frame byte 0 bit 6 rising | FW; the 13 to 81 us TR |
| A jog's line | low once the newest reply is stamped and the 148-byte transfer armed; high at the 148th byte and kept high for the check and the frame's hand-over; kept high 2 of its ticks after a bad check or bit 6, and 6,000 after its reset. How long it stays high after a good frame is not measured: back low no later than 0.6 ms after a transfer's start, by the unit's 1,672 transfers a second (a period of 598 us, the driver's lateness in it). The frame's time on the wire is 474 us computed, and more as measured if it is as the mixer's (370 us against 307 computed), which leaves the hold some tens of microseconds | FW; the tick (1 ms) INF; the bound TR and INF |
| A host that comes late | nothing. The firmware waits with no limit, the armed reply as built before the line went low and not built again while it waits. Nothing overruns, no light or setting changes. Under stock the mixer waited so for more than half of every millisecond and a jog for about 0.4 ms of it | FW |
| The release | no path in either firmware needs the host to act on it or see it. Every recovery (the 2 ms, the jog's 6 s) ends in a new assertion | FW |
| Nothing counts transfers | a jog's count is absolute and its period its own timer's; keys and touch are debounced levels (1.7 to 19.8 ms); the mixer's keys are levels, its selector a count, its meters go to the panel and are not in its reply. A slower rate only ages a reply | FW |
| Faster than stock, a jog | a frame is dropped when its frame pool is empty, counted where the host cannot read it; no reply is built when its reply pool is empty, counted nowhere. The pools' sizes are not read. No bad check on the unit at 1,548 to 1,672 a second | FW; TR |
| Clocked while the line is high | the bytes are not received; if they run into the next armed transfer its frame is out of step, fails its check and costs the 2 ms | INF: not executed |
| `erp` | has no line; neither change touches it. Its re-arm (0.4 to 0.85 ms after the select goes high) is the rule above | FW, executed |

On the unit (2026-12-24, taken by the standby position over the unit's shell and kept with
the sitting's records; kernel key `5673a1b11964`;
10.09 s, the deck's program running): 2,231 transfers a second on the mixer, 1,547 and 1,549
on the jogs, 489 on `erp`, every error counter 0. Interrupts, all on CPU 0: one of the
ECSPI's a transfer (5,816 a second) and 4,462, 3,007 and 2,996 a second of the three ready
lines (1.96 a transfer: the assertion and the release), about 16,300 a second in all. The
kernel's system time 25 % of the four processors, and 43 % read as I/O wait, which nothing on
the transfer's path explains and neither change is expected to move (open, below).

| Change | By the analysis | In the driver | What it costs |
|---|---|---|---|
| (a) The line interrupts on its assertion only | allowed on all three: the firmware needs nothing at the release | built. The interrupt is asked for on the asserting edge alone; the handler stamps the time and counts (`asserts`), and that count, or a decision that sees the line away, lets the next transfer go (`asserted_anew` and `armed` in `Pace.decide`). Asked for on both edges, as it was, the release cost an interrupt and a run of the work, which decided nothing. The handler still reads the level: one that runs so late that a transfer has answered its assertion and the line is away neither stamps nor counts. Kept: the decision after each transfer, which reads the level and sets the 500 ms stall timer for a line that never left; the decision at binding, for a line already low | nothing found. To show on the unit: an assertion 13 us after a release is never missed: a missed one leaves the line low with no count, which is the 500 ms stall, so `stalled` 0 and the rates as now |
| (b) A grid | allowed on all three: the line comes back 0.38 to 0.45 ms after a mixer transfer's start and by 0.6 ms after a jog's, and waits low for the mark with no limit. Neither firmware gives a period: [the rate is ours](#the-jogs-rate-is-ours-to-choose), the mixer's as a jog's | `Pace` gains a period for a gated kind (`mculink_kind`). A mark falls every period; each mark allows one transfer, started when the line is asserted: at the mark if the line is already low, at the assertion if it comes later, the next mark where it was. So a late start is caught up, and two starts may be under a period apart. A line away for more than a period (the 2 ms, the 6 s) allows one transfer when it comes, not one for each mark missed. An asserted line that waits for its mark is spaced, not stalled | at 1 ms: a jog's reply at the most about 2.0 ms old when the program has it, against 1.3 ms now (the weighs below); the mixer's about 0.5 ms more. Written frames (a waveform, artwork) go at one a mark at most; the deck's program writes at most 400 a second to a jog (DECK, below) |

#### The jogs' rate is ours to choose

Stock's rate is a comparison, not a ground (the owner's ruling, 2026-12-24: the analysis is
for knowing exactly what the firmware does, and the unit is there to measure on). By the
firmware a jog accepts any rate: no period, no time-out, nothing that counts transfers, the
reply's count absolute and its period the jog's own timer's. Faster brings a newer reply and
nothing else; its limit is the jog's frame pool, whose size is not read. So the period is set
by what the deck's program needs against what a transfer costs, and settled on the unit.
DECK below is the deck's project: its constants (zlktr-xz, `src/deck/config.zig`) and its
controls spec, as its project gave them on 2026-12-24 for this.

| Weighs | Is | From |
|---|---|---|
| The reply's age when the program has it | at the most about two periods: 1.3 ms at 1,548 a second (no period), 1.5 ms at 0.75 ms, 2.0 at 1, 3.0 at 1.5, 4.0 at 2. Two if the wheel's count is taken when the reply is built (once for each accepted frame, sent two transfers on), one if at the arming; which is not read ([jog.md](jog.md)'s states have it as built from the frame, so two), and the age is not measured | FW (the lag of two transfers); INF |
| From the hand to the audio | the reply's age, the deck's look-back and one audio block (2.9 ms), at the most: about 6.2 ms with no period, 6.4 at 0.75 ms, 6.9 at 1 ms, 8.9 at 1.5 ms (the look-back then 3 ms), 9.9 to 10.9 at 2 ms (3 or 4 ms). The output device's buffer (up to 5.8 ms) comes on top at every period. Where a scratch begins to feel late is not known | DECK; not measured |
| The deck's look-back | 2 ms behind its turn's wake, so that the time wanted falls between two replies: enough for a period up to about 1.25 ms; a longer period needs it raised (`deck.jog.look_back_ms`, the deck's to change) | DECK |
| The longest period | 2 ms: a block is 2.9 ms, and two replies a block or more apart with the platter moving leave a block with no fresh reply | DECK |
| The reply's stamp | a constant lateness does no harm to the deck's tracker; its spread does | DECK |
| The deck's trace ring | 2,048 lines between beats, 345 a second the audio's: full at about 1,700 replies a second with the beat on time. With no period (1,548 to 1,672) a beat late by 1.5 to 8 % fills it; at 0.75 ms (1,333) one late by 22 % | DECK |
| Written frames | at most 400 a second to a jog; one a mark goes out | DECK |
| The jog's keys and touch | debounced by the jog (1.7 to 19.8 ms), so no state it reports is shorter than 1.7 ms and none is missed at these periods; a change reaches the program at the most about two periods after it, as the wheel | FW |
| A transfer's cost | an ECSPI interrupt, one or two of the line's and a run of the work, on CPU 0. The kernel's whole system time was 25 % of the four processors at 5,816 transfers a second and 14 % at 2,642 (key `c011bf6b00b6`); that the difference is the transfers' is INF | TR; INF |

The measurement, on the unit, on a kernel that takes a period for each gated link for the run,
with (a) in it throughout. Proposed, not built: a file for each gated link beside its
first-transfers record, `/sys/kernel/debug/mculink/<label>.period`, the period in microseconds,
0 for none, read and written, taken from the next transfer and standing for that label through a binding, until the next boot. One run is
`xz/tests/probes/pace-run.sh` (written against that file, not yet run), and the spacing is
read from the record by `python -m xzemu.pace` (`xz/tests/emu/xzemu/pace.py`, with host tests):

| | |
|---|---|
| The jogs' runs | no period, 0.75, 1, 1.5 and 2 ms on both jogs, the mixer at one period throughout (1 ms); the deck's look-back set for the period; each begun at a binding with the deck's program running and a track playing (the driver bound again; the program opens its node again within a second), so that the record is the turn's, and 60 s long: a steady fast turn within the first-transfers record's reach (its 16,384 transfers are 10 s with no period, 16 s at 1 ms, 33 s at 2 ms), then the same strokes of a scratch |
| Read at each | the kernel's system time and the interrupts a second; each jog link's transfers a second, bad checks and stalls; the spacing of its transfers (median, 99th percentile, longest) from its first-transfers record, which keeps every transfer's end for the first 16,384 after a binding (10 s with no period, 16 s at 1 ms), leaving out those before the program's first frame; the spacing of the records the program is given during a steady fast turn, counting only those whose count moved from the one before (a reply equal to the last is not queued, so a still or slow platter leaves gaps that are the platter's); the deck's count of look-backs that fell past the newest reply; the lost lines of its trace; the hand on a scratch, the period not told |
| A period passes | bad checks and stalls 0; look-backs past the newest reply 0 over the steady fast turn, its only test. Over the scratch the count for each turn-round is reported beside the no-period run's and decides nothing alone: the deck counts every block read past the newest reply with the speed not zero, a reply equal to the last is not queued, so every turn-round counts, and a period delays each slow reply by up to a period, so a few more are expected; no lost trace line (with no period the ring may fill, and that run is the comparison, not a candidate); the longest spacing of transfers, and of moving records in the fast turn, under a block (2.9 ms), which a run shows for the record's 16,384 transfers and no more |
| The period chosen | the longest that passes and that the hand does not tell from no period; the system time and interrupts saved are what it buys, reported for each |
| The mixer's runs | no period, 1, 2 and 4 ms, the jogs at the period chosen, an XPAD stroked steadily: the records a reader is given a second (each a reply that differs from the last) against `stats`' transfers. Where the records stop growing with the rate is how fast the XPAD's value changes; if they are the same at all four periods it changes slower than 250 a second and the run decides nothing between them. A hand turns the selector some tens of detents a second and its count is absolute, so it loses nothing at any of these; a key held shorter than a period could be lost, and a hand holds none so short. The period chosen is the longest at which the stroke's records are as many as with no period, or 4 ms while the XPAD is bound to nothing (no longer period was proposed: 4 ms already puts the mixer's cost at a quarter of a jog's at 1 ms) |

A grid or a least interval from the last start is not settled by the analysis. The firmware
does not care, and the longest spacing is the driver's own lateness under either. On a grid
a start late by less than a period is made up, so the count of transfers holds and the next
reply is not late as well; the cost is one short spacing after each long one, a wider spread
for a tracker that minds spread. A least interval has the long spacing only, and its rate
falls by the driver's lateness. The grid is this section's and the deck's project's choice;
what would show it wrong is the spacing's spread and the look-backs past the newest reply at
the period chosen. The owner has not yet said which; who makes the change is no longer a question ([any session, once agreed](#changes-proposed-to-the-driver-and-who-agrees)).

The mixer's rate is chosen the same way. Its reply ([mixer.md](mixer.md)) carries keys (levels,
from its own converter), switch positions and the XPAD's touches (from the
panel over the mixer's own link), the
selector's count (the mixer's own timer's), the on-air flags and the effects' state; no
meter. At rest it does not change: five distinct replies in about 110,000 of a traced start.
So its firmware sets no period either. What weighs, by DECK: the deck's program reads there
QUANTIZE, the two LOAD keys, MENU, the browser's key, the selector's count and push and two
on-air flags, each a level or an absolute count read on a change, none a timed control; 10 ms
more on a key or the selector is under the 16.24 ms a drawn frame takes to show it; the XPAD
is bound to nothing yet and, played by the beat, would want a few milliseconds; nothing
assumes a reply every 1 ms. It writes a few frames a second, one going out a mark (250 a
second at 4 ms), and a beat flag in a written frame must stand for one transfer only (a point
for the change: the driver moves the counter on every repeat). Against that, the same cost
of a transfer.

What disagrees, and what this adds:

| Where | Is | By the analysis |
|---|---|---|
| "the microcontroller paces the link by its line" (Behaviour, the gated row) | the reason given for one transfer per assertion | the line says only that a transfer is armed. The firmware sets no pace: stock's host did, at 1 ms. The owner's rule (act on the signal) holds under (b): the line still starts every transfer |
| The emulator's jog model | the line high 50 us after a frame, taken from the mixer's | not measured; under 124 us by the computed time on the wire, and perhaps under 30 us by the measured: the model may hold longer than the unit does. A run sets it (`hold-us`) |
| The emulator's mixer model | builds the reply at the exchange's first byte | the firmware builds it before the line goes low. The difference shows only in a case that reads how old a reply is |

What shows each change, to be written failing first:

| Check | (a) | (b) |
|---|---|---|
| Host tests (`link.zig`) | none: `Pace` already lets a transfer go on the assertion's count alone, a line asserted at binding gets its transfer and a stall is counted only with no assertion since. The change is in `dev.c` | an assertion before the mark waits to the mark and is no stall; one after the mark transfers at once and the next mark is not moved; a line away over three marks gets one transfer; the jog's standby answer still two transfers after the request |
| Emulator, beside `link.gated-pace` (which asserts no rate) | the guest's count of each ready line's interrupts over two seconds no more than its transfers and a few (`link.ready-edge`; two a transfer on the driver before); the far ends accepting at least the driver's count, `lost`, refused and `stalled` 0 | with a period of 1 ms: 990 to 1,000 transfers a second on each gated link; in any 10 ms no more than 11 starts; `lost`, refused, `stalled` 0; the same with the line's hold at 13, 81 and 170 us. With a jog's period 2 ms beside the mixer's 1 ms: each at its own rate (the kinds' periods are separate). With the hold at 900 us (the line back after the mark) and with the 2 ms after a bad check: a transfer at each assertion, nothing added, the rate the line's |
| The unit: the three ready lines in `/proc/interrupts` | equal to the transfers: 2,231, 1,548 and 1,548 a second (about 5,100 a second fewer in all) | with (a), one a transfer: each link's by its period |
| The unit: `stats` of `mixer`, `jog-l`, `jog-r` | the rates as now; bad checks and stalls 0 | each link within 1 % under its period's rate; bad checks and stalls 0 |
| The unit: the spacing of a jog link's transfers, from its first-transfers record after a binding (`jog-l.first`) | as now | the median the period, the 99th percentile under the period and 0.5 ms, none a block (2.9 ms) or more |
| The unit: `erp`'s `stats` | 489 a second or a little more | towards 500; bad checks no more |
| The unit: the kernel's system time | lower than 25 % | by the count of transfers (INF): about 17 % with all three at 1 ms (3,490 a second against 5,816 at 25 %; 14 % was read at 2,642 on key `c011bf6b00b6`: the mixer 692, each jog 614, each polled link 361) |
| The unit: the deck's trace of a fast turn (zlktr-xz, `deck.trace.ring`: 2,048 lines between beats, one for each jog reply and each audio block, 345 a second) | may lose lines: a jog gives 1,548 to 1,672 replies a second now, and a beat late by 1.5 to 8 % then fills the ring. A trace taken before (b) is read knowing it may have gaps | none lost at a period of 0.75 ms or more: 1,678 lines a second at 0.75 ms, 1,345 at 1 ms |
| The unit: a jog turned and stopped by hand | as now | not told from no period, at the period chosen |

Not settled by the analysis, and what would settle each:

| Open | Settled by |
|---|---|
| How long a jog holds its line high after a frame | an instrument on the line. The first-transfers record stamps ends, so it gives only the bound the rate gives |
| A jog's tick (taken as 1 ms: the 2 ms, the 6 s; the mixer's is 1 ms by its timer's set-up in one of its two readings). Nothing of the mixer's was executed. Of the RT jog's, only the encoder sampler, under emulation on made-up register pairs against a reconstruction (zlktr-periphery's docs/jog.md, read at its pin c931ac3 on 2026-12-25): it shows how the count and the direction are derived (the count drops bit 0 and is 16 bits; the direction is kept on equality) and restates the reply's fields. It settles nothing of the pacing: the serializer, the capture timer and any interrupt deadline are untested there, and the ready line is not modelled | a harness run of each, as the power controller's; on the unit the gap after a bad check |
| The jogs' period and the mixer's | the measurement above |
| The period of the mixer's own link to the panel, which brings it the switch positions and the XPAD's touches | its firmware, read; the mixer's runs above bound it |
| The jog's pool sizes: the rate at which it drops frames | the firmware, read |
| How late the driver's own start is after the line or the mark (its interrupt thread and work queue): the tail of the starts' spacing under (b) | the unit's starts after (b); `mculink.rt-path` |
| What reads as 43 % I/O wait on the unit: nothing on the transfer's path sleeps as I/O | a function trace of `io_schedule_prepare` with stacks, on the utility kernel |

### The table of kinds

Built and shown on the emulator ([How it is checked](#how-it-is-checked)), and running on the
unit since November: on 2026-12-05 key `c011bf6b00b6` there, by kexec and through the loader,
the five links counting with no error ([emu-cases](../../kernel/notes/emu-cases.md#on-key-c011bf6b)).
The numbers are per kind in `dev.c` (`mculink_kind`).

| Kind | Read | Write | Check covers | When it transfers |
|---|---|---|---|---|
| `erp` | 36 | 116 | bytes 0 to 31 | every 2 ms, start to start, at least 1 ms after the last transfer's end; no line |
| `panel-update` | 20 | 20 | 0 to 15 | once for each frame written, at least 2 ms after the last transfer's end; the select held low 150 us after the frame |
| `mixer` | 56 | 96 | 0 to 51 | once each time its ready line is asserted |
| `jog` | 24 | 148 | 0 to 19 | the same |

| Topic | Rule |
|---|---|
| What is sent | the longer of the two lengths on every transfer: zeros until the program's first write; from then the last written frame, with the driver's counter (the mixer, a jog) and check on it. A write is exactly the write length, holds content only and need not be repeated; it is taken only while no frame written before it waits |
| How much is clocked | the longer of the two lengths on every transfer, from binding, before the first write as after it: the microcontroller's whole frame. The reply is the first read-length bytes |
| A frame record | the 16-byte header and exactly the read length, in wire order, check included |
| The check | a reply that fails it is counted (`bad-check` in the diagnostics) and not delivered. A first exchange after binding that fails is dropped like any other but not added to the counter (it is lost on some links); one that passes is delivered and counted in `seq` as usual |
| Every kind delivers changes only | a reply equal to the last delivered one is not queued; one is always delivered after an open and after the device was not answering. `seq` counts delivered records, so a gap still means records lost, and a record's time is the time of the change. Silence is a device at rest, never a device gone: that is the state record. No reply holds a counter of the microcontroller's own at rest (on the unit the mixer's reply changed twice in 16,384 transfers, a jog's not at all); whether a moving platter's reply changes at every transfer is not recorded |
| The power switch | byte 27 bit 0 of the `erp` reply (1 on). The driver reports it as `KEY_POWER` on an input device and as the node's `switch` attribute (`/sys/class/misc/mcu-erp/switch`: `on`, `off`, or `unknown` before the first good reply), for a program that has to tell a switch-off from another stop |
| The rest of the power controller's frames | every field of both, with its evidence: [the power controller's protocol](power-controller.md). The driver reads the switch and composes the sent frame; the rest of the reply (the second key in byte 24, the deck's controls) reaches the program in the node's records |
| The last frame | when the kernel powers off the driver sends the frame after which the power controller removes the supply (all zeros but byte 109, `mute_off`, at `01` and byte 111, `power_down`, at `0x53`; its check in 112 and 113) on every transfer until the supply goes |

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

| Structure | Where | Holds |
|---|---|---|
| `mculink_kind` | `dev.c`, one constant per compatible; `Kind` in `link.zig`, the same layout | the read, write and check lengths; the polled period (none for a kind written or gated by its ready line); the re-arm time of a kind framed by its chip select; whether it is written; whether it is the power controller; whether it takes the standby request (the mixer, the jogs) |
| `mculink_dev[8]` | `dev.c`, static | per slot: the SPI device, the line and its interrupt, the device node, the transfer buffers, the work item and the timer |
| `Link[8]` | `link.zig`, static | per slot: the pacing (`Pace`), the queue of 64 records (`Queue`, most of the slot's size), the frame last written, the reply last delivered, the power controller's fields and its mute (`Mute`), the slip state, and five counters: transfers, errors, dropped, bad check, realignments |

The fields themselves are in the two files. Values that can be one of several things are
tagged unions, and the code that acts on one is a `switch` that names every case
(`Pace.Action`, `Link.Step`, `Link.Read`).

### State

One device, as `Pace` and the state hold it. Nothing else decides what happens next.

| State | Is | Leaves on |
|---|---|---|
| idle | line released, nothing to send; a written device with no frame waiting | the line's edge; a write |
| held | a frame waits for a ready line (gated devices only) | the line's edge (transfer); nothing else: no timer, no change of state |
| spaced | a polled device whose last transfer started less than its period ago, or ended less than its re-arm time ago; a written device with a frame waiting whose last transfer ended less than its re-arm time ago; a gated device whose line has not gone away since its last transfer | the timer (polled, written); the line going away and coming back (gated) |
| transferring | one frame is on the wire; the mutex is not held | the transfer's end |

A device is also bound or unbound; unbound, it has no state here and no node.

### Calls and their side effects

The Zig half's functions (`export fn mculink_link_*` at the end of `link.zig`, each with its
comment there) are called by `dev.c` with the device's mutex held. Each is a function of the
device's `Link` and its arguments; none sleeps, allocates or calls the kernel.

| Calls | What they are for |
|---|---|
| `_add(index, kind, now)`, `_remove`, `_opened`, `_released` | a device bound and gone; its node opened; its last writer gone (the power controller's release request taken back, its lights kept) |
| `_step`, `_done`, `_realigned` | the transfer path: what to do now and what to send; a transfer's end, with its reply; a slipped device's partial transfer |
| `_write`, `_writable`, `_read`, `_readable`, `_counters` | the node's file operations; the six counters for its `stats` attribute (transfers, errors, dropped, bad-check, realigned, stalled: a gated line still asserted 500 ms after a transfer, clocked once more) |
| `_held`, `_counter` | the first file open for writing (the counter moves while one is), and the counter as last sent for the `counter` attribute |
| `_switch`, `_mute`, `_mute_state`, `_mute_waited`, `_erp_set`, `_erp_get`, `_power_off` | the power controller: its switch, its calls, the last frame |
| `_mute_start` | the power controller's mute at binding: cold or warm, seen open, when the resets were released |
| `_standby`, `_standby_prepared` | the mixer's and the jogs' standby request at the power-off, and their answer |

The file operations, and what each does beyond its return value:

| Operation | Side effects |
|---|---|
| `open` | allocates the per-file record; for reading, passes over what the queue held, and the reader is told the state and the present reply anew; nothing on the bus |
| `read` | removes one record from the queue. May sleep, in the caller's context, when nothing waits |
| `write` | takes the frame if none waits and queues the device's work (a transfer follows when the pacing allows); otherwise `EAGAIN`, or waits until the slot frees when the file is blocking. On `/dev/mcu-erp` refused (`EOPNOTSUPP`) whatever its length |
| `poll` | none: readable when a record waits, writable when no written frame does |
| unbind | the node goes, readers are woken and get `ENODEV` |

### Hot path

The transfer path: line interrupt, work item, one SPI transfer, wake the reader. Its
bounds, which the code enforces:

| Bound | Value | Enforced by |
|---|---|---|
| Work in the line's handler (a thread, under the fully pre-emptible kernel) | one GPIO read, one atomic store, one work item queued | `mculink_line_irq` |
| Transfers per device | one per 2 ms, start to start, and none within 1 ms of the last one's end, on the polled device; one per frame written, none within 2 ms of the last one's end, on the written one; on a gated one, one per assertion of its line | `Pace.decide` |
| Bytes per transfer | the longer of the kind's two lengths, from binding: 148 at most (a realignment clocks 1 to 7 bits) | the kind |
| Copies per frame | one into the queue, one out of it | `Queue.push`, `Queue.pop` |
| Queue | 64 records; a 65th drops the oldest and is counted | `Queue.push` |
| Memory | none allocated; 272 bytes of stack in `write`, 308 in `read`, under 40 in the Zig functions | static state |

Where it departs from the real-time rules its path keeps (the path from a device's interrupt to the
record a reader takes: work bounded by a stated count, nothing allocated after the device binds,
no lock and no wait, what differs between kinds a table of data),
with the task that removes each departure:

| Departure | Why it is there | Task |
|---|---|---|
| The path takes the device's mutex, which a reader also takes for the length of one copy | it keeps the Zig half single-threaded with no locking of its own | `mculink.rt-path` |
| It runs on a shared high-priority work queue, not a thread with a real-time priority of its own | the simplest thing that sleeps for the SPI transfer. The kernel is fully pre-emptible, so the line's handler is itself a thread and the work queue runs behind every real-time thread: the frame's time is taken when the handler thread runs, later than the edge by its scheduling delay. The time must be taken in a hard-interrupt handler that does nothing else, and the transfers moved to a thread with a priority | `mculink.rt-path` |

### What can go wrong, and the one answer to each

Every row is normal operation: the driver has this answer and no other.

| Condition | Answer |
|---|---|
| A microcontroller does not answer (the transfer fails) | the state record says not answering, reason 2; a written frame that transfer carried keeps waiting and goes with the next; the next event tries again |
| A ready line never comes | nothing: the device is at rest (starting, busy or held in reset, which the SoC cannot tell apart); the written frame keeps waiting, the node is not writable, and a write waits or is refused (`EAGAIN`) until it goes. The state record's reason 1, which said this after 500 ms, is retired and never sent |
| A line stuck asserted | one transfer; if the line is still asserted 500 ms after it with no asserting edge since (`stall_ns`), one transfer more, counted (`stalled` in `stats`) and logged at warning level, and so every 500 ms while it stays. By their firmware the mixer and a jog drop the line at a frame's last byte and have no time-out, so a line that stays is a device still waiting for the rest of a frame, its clock edges lost: the transfer more completes its frame (its check fails there) and it arms again. This is the one timer that stands in for a signal, kept because nothing else brings such a device back. On the unit `stalled` has read 0 in every reading. On the emulator it was counted only with the host overloaded (load 93 to 138 on 8 processors, 2026-12-07: twice on the mixer in five runs, and once on jog-r and once on the mixer before), each time with `lost` 0 at every far end, so the driver had clocked no port that was not armed: the guest, starved, let 500 ms of its own time pass before its interrupt thread took the line's edge, and the transfer more was one the line had asked for. A stall with `lost` 0 on a loaded host is that; one on a quiet host, or with `lost` above 0, is not |
| A microcontroller that asks without pause | one transfer per assertion, as fast as its line asks; the state stays answering, since frames are arriving |
| The reader stops reading | the queue keeps the newest 64 frames; older ones are dropped and counted, and `seq` shows the gap |
| The device is unbound or its bus goes | the node goes with a `remove` event; open files get `ENODEV`; a later bind brings the node back with an `add` |
| Garbage on the wire | every reply is checked: one that fails is counted (`bad-check`) and not delivered, and the device stays answering, since the transfer worked; a polled device whose replies pass at a slip of some bits is realigned (Behaviour) |

## Limits and budgets

| Limit | Value | From |
|---|---|---|
| Frame lengths | read 36, 20, 56, 24; written 116, 20, 96, 148 (`erp`, `panel-update`, `mixer`, a jog) | stock on the unit |
| Period | 2 ms start to start on `erp`; none on `panel-update`, transferred for a written frame only, nor on `mixer` and the jogs, which transfer once per assertion of their line | the period stock's ([stock's timing](#stocks-link-timing)); the gated links by the owner's rule (signals, not timers); the panel's port by what it is (panel.md); [what the microcontrollers require](#what-the-microcontrollers-require) |
| Re-arm time | 1 ms on `erp`, 2 ms on `panel-update`, from a transfer's end | their firmware, executed (the rule above) |
| Select low | at least 257 us on `panel-update` (107 us of frame and the tree's 150 us hold) | its firmware's readings of the select, at most 144 us apart in the harness |
| Receive queue | 64 frames per device | about 200 ms at the stock rate before a stalled reader loses frames |
| Bus speed | 1.5 MHz (`erp`, `panel-update`), 2.5 MHz (`mixer`, jogs) | the stock board file |
| Transfer time | about 0.6 ms for 116 bytes at 1.5 MHz, about 0.5 ms for 148 at 2.5 MHz | arithmetic |
| Power-off wait | 3 s for the controller to take the last frame, then said; 3 s for the supply to go once the mixer and the jogs have answered or their wait has run out, then said | the controller takes it with the first good transfer and cuts the supply 318 ms later |
| Standby wait | at most 200 ms for the mixer's and the jogs' "standby prepared", all at once, woken by each answer | the mixer answers in about 11 ms, a jog two transfers after the frame; the supply goes 318 ms after the last frame whatever they answer, and the bound lets the log say who did not while there is still a supply |
| Mute wait | 20 s for `MCULINK_IOC_MUTE_WAIT` with 2 | a cold start's 12.68 s from the resets' release, and margin |

## How it is checked

| Check | Covers |
|---|---|
| zlktr-xz's `zig build test-deck` on the emulator, its runner the power controller's far end | the switch read on and off from replies with their check; a switch-off ends in the machine's own shutdown. A power-off asked with the switch on has no restart: the controller powers down into standby ([its protocol](power-controller.md#the-power-switch-the-second-key-the-power-down)), as the kernel's case `power.off-switch-on` below shows on xz-emu's model |
| `zig test drivers/misc/mculink/link.zig` (40 tests; run by `xz/build.sh` before any kernel is built) | a write refused while the frame before it waits and taken once it has gone; the frame last written given back as it was written; the check, against the power controller's reply at rest and stock's last frame as captured on the unit; every pacing rule, polled, written and gated; the record layout, exactly the read length, and per-device sequence numbers; zeros before the first write, the written frame on every transfer after with the driver's counter and check, the longer length clocked; the counter moving while held and standing without a producer, wrapping; a frame waiting for a line however long with no change of state; the power controller's frame composed from its fields, equal to stock's two frames byte for byte, accepted and without the request from the first transfer, the release taken back and every light kept when its writer closes, a written frame refused, asked and carried; the last frame said taken once, by the first transfer that carried it with a good reply, a slipped link realigned first; the mixer's and a jog's standby request and their answer, the jog's two transfers late; the mute's opening, cold with the request early and late, the reset's offset, a request taken back before and after it was taken, the taking said once, only a transfer whose reply passed counting, warm with and without the mark, bits 2 and 3 from binding, the waiting call's three values; a failed check counted and not queued, the first exchange not counted; a reply queued only on a change and once after an open; an open passing over what was queued before, none of it counted as dropped; the power switch read and its changes; the state record in every order; the full queue dropping the oldest |
| The kernel's emulator cases `link.*` and `power.*` (`xzemu`, [emu-cases](../../kernel/notes/emu-cases.md)), the five microcontrollers' firmware models as the far ends and the test root's `xzt` on the nodes; the run that note records | the five nodes bound from the tree; the polled one asked every 2 ms and never faster; the panel's port sent nothing until a write, then that frame once, and every one of 100 frames written taken by its model of the firmware's select readings (`link.panel-armed`); the gated three clocked as their lines ask (on key `c011bf6b00b6`, never closer than the 1 ms gap since removed); zeros of the longer length until the first write (refused at the far end), then the written frame on every transfer (accepted there); changes only, and once after an open; a record the header and exactly the read length, next in sequence, stamped; poll, the short buffer and wrong lengths; a frame for a polled or a gated device going out with its next transfer and staying; not writable while a frame waits, and a write then refused; 310 frames once each and in order with a reader beside; the state record at an open, then the present reply and none older (`link.open-fresh`); a gated line's interrupts one a transfer (`link.ready-edge`); the debugfs record of first transfers; spidev both ways with the shared bus kept apart, and one device event each when given back; the switch as a level and as one key press; the power controller's calls, frames and refusals; a power-off with the mute first (the last frame, the mute closed, the mixer's and the jogs' requests and their prepared) ending with the supply gone; the driver's counter moving on the mixer's frames while a writer holds the node and standing without one, its check good, the `counter` and `stats` attributes (`link.counter`). Not on the emulator, since no firmware model makes them (that note's Not built): a line that stays idle or never comes, not answering and its state records, a reply whose check fails; those are the host tests' above |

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
| Runs | built in, binds to the five microcontrollers and transfers in the emulator (zlktr-xz's `test-deck` on the key its `kernel.lock` names; the archived deck project's whole check before it) and on the unit ([the table of kinds](#the-table-of-kinds)) |

Not verified: behaviour under memory pressure or with the kernel's debugging options (lock
checking, KASAN) on.

## Decisions

| Decision | Because |
|---|---|
| One device node per microcontroller, not one multiplexed device | the five are different devices; a reader waits on the ones it cares about, and a frame needs no bus tag |
| The kernel moves frames and interprets only what it acts on (the check, the power controller's frame, switch and mute, the mixer's and the jogs' standby request at the power-off) | all five formats are read now (the links' files), but what each field does on the deck is still refined against the unit; that knowledge lands in one place, the program's input code, without a kernel rebuild for each discovery |
| What a device is comes from its compatible | the device tree is the board description; a module parameter or a per-board table is a second one |
| One driver with a compatible per kind, not a module per kind | the kinds differ in a row of data (`mculink_kind`) and in two fields for what some kinds alone do: the power controller's switch, composed frame, mute and last frame, and the mixer's and the jogs' standby request. Small enough to stay one driver; a kind gets its own when that stops being so |
| The logic is Zig, every kernel call is C | Linux 7.3 has no Rust bindings for SPI drivers, GPIO interrupts or timers, and its Rust device-node binding hands out the device only through reference counting; a Rust half ended up as shared pointers, locks and unsafe calls into C, without the ownership checking Rust is chosen for. Zig has no kernel bindings either, so the split is honest: C talks to the kernel, Zig holds the state machine as plain data that the host can test, and the program is Zig too |
| The C half takes a per-device mutex around every call into the Zig half | the logic is then single-threaded per device and needs no locking of its own. The mutex is not held across the SPI transfer, so a reader or writer never waits for the bus |
| The device states are static, a slot per possible device | nothing is allocated or freed as devices bind and unbind, and a file left open on a device that went can be told so (a generation number per slot) without holding memory alive |
| Payload-only writes, a 16-byte header on reads | a write has nothing to say but the frame; a read needs the time and the sequence |
| No mock in the driver | a fake device belongs to the emulator, where it exercises the real interrupt and transfer path |

### The frame last given

| Call | Number | Does |
|---|---|---|
| `MCULINK_IOC_GIVEN(len)` | `_IOC(_IOC_READ, 0xd8, 6, len)`: for the mixer `0x8060d806`, for a jog `0x8094d806` | on a node that takes written frames: the frame a program last wrote, as it was written (the counter's and the check's bytes are the program's), sent already or waiting to go. A power-off's standby request is never in it. `len` is the device's write length, another is `EINVAL`. `ENODEV`, whatever the length, if the file's device is gone; `ENODATA` if none was written since the device was bound, which a start of the kernel is, by kexec too. `ENOTTY` on `/dev/mcu-erp`, which has `MCULINK_IOC_ERP_GET`. Any open mode; it changes nothing of what the device is sent |

The driver goes on sending that frame when its writer ends, so the mixer's settings in it (the
equalisers, the limiter, the curves, the attenuators) stand through a program's restart. A program
started again reads them here, the one place that has them, and needs no copy of its own.

### The power controller's calls

On `/dev/mcu-erp` only (any other node: `ENOTTY`, before anything else is checked). The
controller's frame is the driver's: composed from the fields below ([its
protocol](power-controller.md)), never written whole; a `write` to this node is refused
(`EOPNOTSUPP`) whatever its length.

| Call | Number | Does |
|---|---|---|
| `MCULINK_IOC_MUTE` | `_IOW(0xd8, 1, int)` = `0x4004d801` | 1 (up) or 0 (down); on another node `ENOTTY` before the open mode is checked; the file must be open for writing (`EBADF`), another value is `EINVAL`. Sets the request to release the mute and returns at once; the frame goes out with the next poll. For a holder that has set no state of its own, up also lights stock's settled lights (the frame is then stock's settled frame byte for byte) and down darkens them |
| `MCULINK_IOC_MUTE_STATE` | `_IOR(0xd8, 2, int)` = `0x8004d802` | bit 0: what was asked (1 up); bit 1: a transfer has carried it to the controller; bit 2: the mute is open, by the controller's own timing ([the mute](#the-power-controllers-mute): a release 2 s after the request and not before 10 s from its start; a request taken back after the release closes nothing); bit 3: a warm start, this boot followed a warm reset and the controller kept its state (the mute as the last run left it). Bits 2 and 3 are right from the node's creation, before any call or frame. 0 to 15 |
| `MCULINK_IOC_ERP_SET` | `_IOW(0xd8, 3, struct mculink_erp_state)` = `0x406cd803` | every field at once: `u8 lights[2][52]` (sent bytes 0 to 51 and 52 to 103), `u8 mute_off` (byte 109 bit 0), `u8 standby_light` (byte 104 bit 0), `u8 reserved[2]` (zero); a value out of range is `EINVAL`. Returns at once |
| `MCULINK_IOC_ERP_GET` | `_IOR(0xd8, 4, struct mculink_erp_state)` = `0x806cd804` | the fields as they stand |
| `MCULINK_IOC_MUTE_WAIT` | `_IOW(0xd8, 5, int)` = `0x4004d805` | 0 or 1: as `MCULINK_IOC_MUTE`, returning only when a transfer has carried it: for a caller that is leaving; `ETIMEDOUT` if the link carried nothing for 500 ms. 2: as 1 (the release asked, the lights as for up), returning when the mute is open (bit 2), at once if it already is; `ETIMEDOUT` after 20 s. Another value is `EINVAL` (and 2 on `MCULINK_IOC_MUTE`). `EINTR` on a signal (the frame is set all the same) |

The node is writable (`EPOLLOUT`) again once the state last set has gone out on the wire,
as every node is once the frame last written has: that is how a writer knows a frame is out.
When the last file open for writing is closed `mute_off` goes back to 0 and every other field
stays; the next holder starts from there (`MCULINK_IOC_ERP_GET` reads it).

| Decision | Because |
|---|---|
| The mute is derived from the controller's timing, in the driver | no reply byte reports it (its firmware); the program would otherwise keep a timer of its own with the same numbers, and could not know a warm start from a cold one. The timing is the firmware's, run in a harness ([power-controller.md](power-controller.md#the-mute)) |
| The release of the resets placed no earlier than the truth | bit 2 may come later than the line, never sooner: a program that opens its streams on bit 2 never plays into a closed mute. The loader's mark brings it near the truth; the ROM's time before it is not known to anything |
| Cold or warm kept in SRC_GPR10 bits 0 and 1 | the i.MX 6Dual/6Quad reference manual (rev. 2): GPR10 bits 31 to 28 and 24 to 0 are "Read/write bits, for general purpose", "Reset only by POR" (60.7.16, p. 5085), so a restart, a kexec and the watchdog keep them and the controller's power-down (the SoC's only power-on reset) clears them, as the controller's own state goes. Bit 30 is the ROM's PERSIST_SECONDARY_BOOT (the trees' restart words, which also take bits 4:2: [the kernel spec](../../kernel/spec/README.md#the-restart-words); xz-uboot's secondary boot) and bit 29 its PERSIST_BLOCK_REWRITE (8.4.7, Table 8-7, p. 387); 27 to 25 the cores' error status; 28 U-Boot's boot-mode switch, with GPR9 ("Reserved for Internal Use", 60.7.15) its boot configuration; GPR1 to GPR8 the cores' entry points and arguments. So two of the free low bits, each read, modified and written alone through the SRC's regmap |

### The node's attributes

Under `/sys/class/misc/mcu-<label>/`, on every variant, each readable with a plain read (from
io_uring too):

| Attribute | On | Says |
|---|---|---|
| `stats` | every node | `transfers N errors N dropped N bad-check N realigned N stalled N`: the link's counts since binding |
| `counter` | the mixer, the jogs | the counter the driver put in the frame last sent, or `none` before any frame carried one |
| `switch` | `erp` | `on`, `off`, or `unknown` before the first good reply; a change notifies a reader waiting in `poll` on the file |

### The first transfers after binding

With debugfs (all three variants enable it today), the driver keeps every transfer of each link from binding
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

The power controller's 16,384, polled every 2 ms, are about 33 seconds; the panel's port's are its written frames; the
mixer's and the jogs' last as long as 16,384 assertions of their lines take.

## Changes proposed to the driver, and who agrees

Any session may make a change to the driver once it is specified here and every consumer of
what it changes has agreed (the owner's rule, 2026-12-25); the kernel worktree contract in the
umbrella's development guide is the same rule for the build. The principle the changes are
judged by is the owner's, first-hand on 2026-12-25: we use the capabilities of the hardware,
not stock's settings. So a row's ground is what the chips, the firmware and the unit's
measurements allow and the deck needs; stock's value is a comparison and never the reason.

The consumers of the driver's seams: zlktr-xz (the deck's program and supervisor: the nodes,
the record format, the calls, the switch's attribute), xz-emu (the far ends its cases drive and
the names in its machine), xz-uboot (the board tree it imports), the kernel's own cases
(`xz/tests/emu`), the surface spec in zlktr-core (it names the controller and asked for rows 4
and 5). Services has none of these names. The periphery's work executes the jog controller's own
routines and binds to none of the driver's seams: its agreement gates no row; it is to be told
of rows 2, 3 and 6 (no session of it could be reached on 2026-12-25). The kernel's cases are
the proposing session's own and change with each row.
For xz-emu the deck's session answers (its machine cases are the main user of the modelled
controllers); for xz-uboot and the power controller, the standby session.

Rows 1, 2 and 6 are built, on one key. Each lands with its host test and emulator case failing first, and all of
them that change the kernel's inputs are meant to share key changes: row 3's period file one, on which
the measurement is run; row 3's periods as the tree's property a second, after the measurement;
rows 4 and 5 with either of those or one of their own; rows 1, 2 and 6 one, with the consumers'
renames landed against it in one sitting.

| # | Change | What a consumer sees change | Who must agree | Agreed | Task |
|---|---|---|---|---|---|
| 1 | Built. The queue is emptied at an open for reading (an open for writing alone empties nothing, as it tells no state): a reader starts with the state record and then the present reply, whatever was queued while no reader held the node or an earlier reader left unread; the first reply's sequence number, less what an earlier reader had read, says how many went by (passed over, or dropped before) | zlktr-xz: no old replies after an open (before, up to 64, told only by their stamps). The record format and the counts of dropped frames do not change | zlktr-xz; the surface spec; the kernel's cases | the surface spec: yes (2026-12-25; its filter by stamps is then not needed). zlktr-xz: yes (2026-12-25; the passed-over count is what its counters need) | `mculink.open-queue` |
| 2 | Built. The ready line of a gated link interrupts on its assertion only (before, on both edges) | nothing in the interface; about half the line's interrupts on CPU 0. xz-emu: its far ends must not depend on the release edge being seen | xz-emu; the kernel's cases | xz-uboot and the power controller: yes (2026-12-25; the loader does not touch the links, and based on the firmware analysis the power controller's link is polled and no line of it moves at a frame's end). xz-emu: yes (2026-12-25, read from its main, not run: the modelled ready line is a level that follows the model, and no deck case asserts on the release edge) | `mculink.gated-pace` |
| 3 | A period for each gated link: the line's assertion still starts a transfer, but not before the link's next mark (a grid: marks at multiples of the period, a late start made up, so two starts may be under a period apart) or not before the period has passed since the last start (a least interval); which of the two is open, below. For the measurement the period is a debugfs file for each link (`<label>.period`, microseconds, 0 for none; what is written stands for that label through a binding, until the next boot: the driver is built in), and on the trial kernel alone a second, `<label>.grid` (1 a grid, 0 a least interval), so that one sitting tries both; after it, a property of the link's node in the board tree with the values the unit's readings choose, which is what a link starts with, the file staying where debugfs is and standing over it once written (candidates none, 0.75, 1, 1.5 and 2 ms for the jogs; the mixer's as measured). Open, the owner's: a grid (marks at multiples of the period) or a strict least interval | zlktr-xz: replies arrive at the period, not at every assertion (today about 2,231 a second on the mixer and 1,548 on each jog); a written frame waits up to a period; a wait the program counts in transfers moves with it, and the jogs' answer to the standby request, two transfers after it, comes two periods after it (the polled `erp` link is not touched: the power controller's own times are its firmware's and are time: the mute released 10 s and 2 s after the supply, at standby the mute closed 8 ms and the supply off 318 ms after the frame). xz-emu: cases that count transfers in a time. xz-uboot: the tree it imports gains the property. Still to specify with the periods, from [the mixer's rate](#the-gated-links-pacing-the-firmware-stocks-host-and-two-changes): what must stand for one transfer only in a written frame (a beat flag, a jog frame's paced piece), since the driver repeats a frame, moving its counter on each repeat while a file is open for writing and sending it exactly as it last went when none is. The deck needs one of two forms, to be sent to it before it is built: the driver clears a named bit on repeats, or repeats a frame the program names as its idle frame; and the jogs' standby bit (header byte 0 bit 7) is never in a repeated or default frame, except the kernel's own request at the power-off, which stands in every frame from then on. The loader's wish: the tree's property under the same key as the rename, so that its tree is imported once; if the measurement comes after that key it is a second import and a second loader build, to be said early. The power link is polled and this row does not pace it; its poll period stays stated in milliseconds in one place and is to be changeable at run time, which this row must not close off (standby's need: the link polled at 50 to 100 ms while suspended to idle, not asked for in this cut) | zlktr-xz (it has accepted both forms with a grid, 2026-12-24); xz-emu; xz-uboot (the tree's property); the kernel's cases; the owner for grid or interval | xz-uboot and the power controller: yes with the need stated (2026-12-25; the loader has no case that counts transfers). zlktr-xz: yes, both forms, the grid preferred (2026-12-25): the jogs at none, 0.75, 1, 1.5 or 2 ms and never past 2 ms (its look-back is 2 ms and holds to a period of about 1.25 ms), the mixer at none, 1, 2 or 4 ms with its bound the unit run's to give. xz-emu: yes (2026-12-25, read, not run): no machine case asserts a count of transfers in a time, and the deck's starts hold the lines 20 ms by `--link-hold-us`, far past any period; when the tree gains values the emulator's speed step needs a new baseline tag on that key. The owner: [the question](#grid-or-least-interval-the-owners-question) | `mculink.gated-pace` |
| 4 | A level for the decks' key lights in the power controller's state call: frame byte 105 bits 7 and 6, values 0 to 3, the default today's fixed 0x80. By the firmware (2027-01-01, [the frame](power-controller.md#the-frame-the-soc-sends)) it is the level of the sixteen key lights of bytes 49 and 101 only, and has two: 0 and 1 about half, 2 and 3 full. The pads and the pad mode keys have levels of their own, in the frame already. So the call needs two values, not four: the form below was agreed before this was known, and the owner reviews it before it is built. In the call the level is the first of the state's two reserved bytes, which must be zero today: 0 is today's light (as 3), and 1 to 4 are the levels 0 to 3; a read returns 1 to 4, never 0 (3 while none was set), so a state read and written back stands as it was. The state's size and the calls' numbers do not change | zlktr-xz: one more field in the state call, additive; a program that does not set it sees today's light; the call's read returns the level in force. When the last file open for writing is closed the state goes back to unheld, the level with it (3), as every field does today: a program started again reads 3 and sets its own | zlktr-xz; the surface spec (it asked, 2026-12-24) | the surface spec: yes (2026-12-25; it maps its brightness onto the level only after the values are looked at on the unit; the firmware has since said what they do, and nothing of it has been looked at on the unit). zlktr-xz: yes, additive (2026-12-25), the form of "not given" as in the row | `mculink.light-level` |
| 5 | A writer may ask, for its open file, that the last frame written stands: a write replaces a frame of that node not yet sent. The default stays as it is, each frame once and in order, a write refused or waiting while one waits. Proposed form: a call on the open file, since a mode of the node would change it for every writer. A replacing write replaces only a waiting frame written through its own open file; it never replaces, displaces or reorders a frame written in order through another file. A node may be opened more than once for writing (it may today: writers are counted, not refused), by one process or several. The order between them: at each transfer the in-order frame that waits goes first, and a standing frame goes when none waits; so an in-order writer that fills every period holds a standing frame back for as long, which suits a paced piece that carries the state as well (the jog node has both kinds of writer). If two opens of one node could not be had, a mark for each write would be the form instead; they can. A frame a transfer on the bus already carries is not replaced: the later write stands behind it. `poll` reports a replacing file writable whenever the node is live, except from the kernel's power-off on, when every write is refused as today (the standby request must not be taken away). Which frame the driver repeats once both kinds have gone out is specified with row 3's one-transfer flag. The power controller's node takes no written frame (its lights go by the state call, which already replaces what stood): this row is the mixer's and the jogs' | zlktr-xz: lights written at the display's rate never wait behind an older frame; a paced sender (artwork, a waveform) keeps the default. With row 3 a frame waits up to a period either way | zlktr-xz (it is to say that a call per open file suits both of its writers); the surface spec (it asked) | the surface spec: yes, with the rule for the two kinds of writer now in the row (2026-12-25). zlktr-xz: yes on the two-files rule and the order in the row: every paced piece is a whole jog frame, so the state is never older than the last piece sent (2026-12-25) | `mculink.write-replace` |
| 6 | Built in the kernel. The power controller is named erp, the schematic's name (the owner, first-hand, 2026-12-25: neutral, and it does not hide that the controller is also the two decks' keys and lights). One landing, one key, no second name kept: the tree's compatible and label (so `/dev/mcu-erp`, the worker, the debugfs record, the switch's attribute's path), the driver's kind, its SPI id and its calls' names; [the strings](#the-renames-strings) | every consumer, by name: zlktr-xz's `src/board/links.zig`, `src/supervisor/plan.zig`, `src/os/uevent.zig`, `src/deck/links/Link.zig` (the calls' names and numbers), `src/deck/machine/root.zig`, its tests (`tests/machine/supervisor/start_test.zig` and `turn_test.zig` among them) and specs (the links, supervisor and machine specs, `docs/components/deck/foundation-plan.md`); xz-emu's `machine/board.c`, `machine/mcu.c`, `src/zlktr_emu/launch.py`, `docs/interface.md`, `docs/architecture.md` and `docs/spec/README.md`, its far end's names with them (`launch.py`'s `MCUS` entry `power`, from which the socket and the character device `mcu-power` are made; the literal `mcu-power` and the model's kind string `power` in `machine/board.c` and `machine/mcu.c`: no second name is kept there either, so an emulator release comes before the deck's rename can be tested); in zlktr-xz also what a search for the name gives, to be sorted at the rename since some are the word in another sense (the links-chart probe, `src/recovery/recovery_reboot.zig`, `src/supervisor/turn.zig`, the deck's lifecycle, Controls, screen model, control map, record, machine root and control step, the links, far-end and emulator tests, `tools/emu_test.zig`, the screen and controls specs); xz-uboot's imported tree and `docs/device-tree.md` (nothing in the loader matches the compatible or the label by string; the tree is compiled in, so the import makes a new loader build); the surface spec; the kernel's cases (`xz/tests/emu/xzemu/machine.py`'s table of labels with them), probes and `notes/emu-cases.md`; the calls `MCULINK_IOC_POWER_SET` and `_GET` with the mute calls | zlktr-xz; xz-emu; xz-uboot; the surface spec; the kernel's cases | the surface spec: yes (2026-12-25; its documents already say erp). xz-uboot: yes, in this order (2026-12-25): the rename and the backlight's tree change on `xdj-xz/7.3` under one kernel key before the loader imports the tree, once; the emulator's rename released before that key is run in the loader's cases. zlktr-xz: yes, its rename landed against the new key in the same sitting (2026-12-25). xz-emu: yes (2026-12-25): the deck's session makes its rename once the strings are fixed, released as a tag before the key runs anywhere; nothing in the emulator matches the tree's compatible or label by string, and the deck's runner names the socket by the emulator's name, so the two move together | `mculink.node-names` |

Not in the table because nothing a consumer sees changes, and not yet proposed in a form to
agree: the transfer path on a real-time thread of its own (`mculink.rt-path`), which waits
for the jitter measured after rows 2 and 3.

### The rename's strings

The calls' numbers and the state's size stay as they are, so only names move in a program.
Agreed as below by zlktr-xz (for the emulator's too) and by xz-uboot for the tree's, 2026-12-25;
the kernel's and the emulator's are as in the second column.

| Before | Now |
|---|---|
| compatible `pioneerdj,xdj-xz-power-mcu`, SPI id `xdj-xz-power-mcu` | `pioneerdj,xdj-xz-erp-mcu`, `xdj-xz-erp-mcu` |
| label `power`: `/dev/mcu-power`, `/sys/class/misc/mcu-power/switch` and `stats`, the worker `mculink-power`, `power.first` | `erp` in each |
| `kind_power`, link.zig's kind | `kind_erp` |
| `MCULINK_IOC_POWER_SET`, `_GET`, `struct mculink_power_state` | `MCULINK_IOC_ERP_SET`, `_GET`, `struct mculink_erp_state` |
| `MCULINK_IOC_OUTPUTS`, `_OUTPUTS_STATE`, `_OUTPUTS_WAIT` | `MCULINK_IOC_MUTE`, `_MUTE_STATE`, `_MUTE_WAIT`: what they ask is the mute's release |
| the input device's name `xdj-xz power switch` | kept: it names the switch, which is the unit's power switch whichever controller reads it, and the supervisor finds it by this name |
| the input device's `phys`, `mculink/power` | `mculink/erp` |
| the emulator's far end `power` (the socket, the character device `mcu-power`, the model's kind string) | `erp`, `mcu-erp`, `erp` |

### Grid or least interval: the owner's question

Row 3 can take either form, and the choice is the owner's. Neither is argued from stock: its
host's figure is the comparison in [the pacing section](#the-gated-links-pacing-the-firmware-stocks-host-and-two-changes),
and the firmwares accept both.

| | A grid (marks at multiples of the period) | A strict least interval (from the last start) |
|---|---|---|
| What the deck gets | the count of transfers in a time holds: a start late by less than a period is made up at the next mark, so one late reply does not make the next late | the rate falls by the driver's lateness; every spacing is at least the period |
| What it costs the deck | one short spacing after each long one: a wider spread for a jog tracker that minds spread | no short spacing; the long ones stay, and replies in a time are fewer by the lateness |
| What the run measures to choose | at the period chosen, the spread of each link's spacing (the first-transfers record read by `xzemu.pace`) and how often the deck's tracker looks back past the newest reply | the same two readings |

The deck's project accepted both and prefers the grid (2026-12-24), as does this spec. What
would show the grid wrong is a spread the jog tracker cannot use at the period chosen. The
run script sets a period only (`LABEL=PERIOD_US`); the form is the trial kernel's. So that one
sitting can try both, the trial kernel is to carry both forms, chosen for each link by a second
debugfs file beside the period's (`<label>.grid`: 1 a grid, 0 a least interval; the trial
kernel's alone, gone once the form is chosen), and the script is to set and record it: that
is written with the trial kernel, not yet.

## Gaps

| Gap | Task |
|---|---|
| Nothing the SoC sends closes the analogue mute once it was released: the controller's firmware, read twice independently and executed in a harness (after the release neither the wound-down frame, the unheld frame, zeros, silence nor any one light field moved the line), and the schematic. What was heard on the unit as the wound-down frame muting is not the controller's doing and is unexplained by it. Left: the line itself measured on the unit (no probe has been on `ERP_xAMUTE`; [the audit](../notes/power-controller-audit.md#what-closes-the-mute)) | `mculink.power-fields` |
| The click 1.6 to 1.8 s into a boot and the pop at a reset (2026-12-05), and the history of what was heard since 2026-11-20 against the controller's own timing (a release not before 10 s from its start, then 2 s; none needed again after a warm reset): [the audit](../notes/power-controller-audit.md#the-click-at-a-boot). One cause was the audio links' ([audio spec](../../audio/spec/README.md#starting-and-stopping-against-stock)); what is open is `audio.outputs-transients`. With the composed frame, the unheld state and the power-off in stock's order, on key `d818480b65cd` (2026-12-05) a power-off and the power-on after it were heard clean, the owner listening | `mculink.power-fields` |
| What each frame holds: [panel.md](panel.md), [mixer.md](mixer.md), [jog.md](jog.md), [power-controller.md](power-controller.md). What is still unread or unnamed is listed at the end of each | `mculink.frame-layouts-rest` |
| On all five links the transfer on the wire is as the driver assumes ([what the microcontrollers require](#what-the-microcontrollers-require)). The clock and the wire itself have not been looked at with an instrument | `mculink.unit-rest` |
| The first exchange after boot: on the jog links 7 bits out of step, under stock and through `spidev`; on `erp` the reply all ones in the sittings before 2026-12-05, and on 2026-12-05 a first reply to the driver that passed its check; `mixer` and `panel` answered from the first. The cause is not established, and the driver does not count a first exchange that fails. Whether the jogs' is still lost under the driver is in their first-transfers records, not yet read | `mculink.unit-rest` |
| The power switch and the last frame are built and shown on the emulator, and the power-off on the unit (above). Not yet shown there: the `KEY_POWER` event read by a program on a press; a last frame sent with the switch on (by the firmware it powers down into standby: [power-controller.md](power-controller.md), whose fields say which bytes of the last frame matter and that the controller waits 100 s) | `mculink.unit-rest`; `kernel.power-controller-driver` |
| `CONT` on `erp` and `panel-update` is not driven. The panel's is read by its firmware only in a factory test mode and in its update, and its request line is held low as stock runs ([panel.md](panel.md)): nothing to drive. The power controller's: [power-controller.md](power-controller.md), sent byte 108 | `mculink.frame-layouts-rest` |
| The time on a gated reply can be wrong by the handler's lateness: an assertion whose handler has run before the transfer path takes the last one's time loses it, and the reply is stamped with its transfer's start (late by the driver's own latency); one whose handler runs across that taking leaves its time for the next reply (early by up to a period). Read from the code, not measured | `mculink.rt-path` |
| The transfer path shares a mutex with readers and runs on a work queue, not a real-time thread; jitter on the jog path is **to measure** | `mculink.rt-path` |
| The gated links at one transfer per assertion of the line run faster than stock: no bad check on the unit and a quarter of the four processors (2026-12-24) | `mculink.gated-pace` |
| The ready line interrupting on its assertion only is not yet shown on the unit (`stalled` 0 and the interrupts equal to the transfers are what to read). A period for each gated link is proposed and not built, each link's to measure on the unit. What the firmware and stock's host say of each, the checks and what stays open: [the gated links' pacing](#the-gated-links-pacing-the-firmware-stocks-host-and-two-changes) | `mculink.gated-pace` |
| The power-off's order (the mute first, then the mixer's and the jogs' standby requests) and the mute's state are shown by the host tests and the emulator's cases (`power.off`, `power.off-switch-on`, `power.mute-open`, `power.mute-warm`), not on the unit | `mculink.jog-standby`, `mculink.mute-state` |
