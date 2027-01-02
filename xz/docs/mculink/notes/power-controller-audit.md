# The power controller: an audit, 2026-12-05

Asked after a click through the master and headphone outputs at a restart: is the power
section right? The protocol itself is in [the spec](../spec/power-controller.md); this note
is what was wrong, what was changed, what is still open, and how each open point is decided.
It is the record of the audit as made that day; where something was decided later, the row
says so and where. Since then: the firmware was run in a harness
(the kernel position, after the
firmware read), which bears out finding 2's reading of the firmware (the spec's rows marked
executed); the 310 ms hold before a reset was removed (finding 3); and on key `d818480b65cd` a
power-off and the power-on after it were heard clean with the owner listening.

Evidence: the controller's firmware, read by the kernel position on 2026-12-05,
the service manual, stock's cold start (captured 2026-11-24),
and today's sitting (2026-12-05:
`power.first`, `mixer.first`, `panel.first`, the stop and restart logs, the test builds' logs).

## Findings, by weight

| # | Finding | State |
|---|---|---|
| 1 | Zeros are not "muted". The controller drops a frame whose check fails, and zeros are one: from binding to the program's call the driver was saying nothing at all. After a warm reset the controller simply kept the state it had | fixed: an accepted frame from the first transfer (unheld) |
| 2 | The release of the mute is one bit (byte 109 bit 0), timed by the controller itself (not before 10 s after it released the resets, then 2 s), and once released nothing the SoC sends closes it: only a power-down does. Both recorded frames carry that bit, and their other differences are lights, by the firmware and the schematic together. So "the wound-down frame mutes" is not something the controller does, though the unit was heard quiet with it | open, and to measure on the line: [below](#what-closes-the-mute). Later: executed in the harness, nothing the SoC sends closes it after the release; the line on the unit is still unmeasured (`mculink.power-fields`) |
| 3 | A program that died left the outputs asked up; a restart reset the SoC 90 ms after the program's "down", and popped | the request taken back when the node's last writer closes (the lights too, until 2027-01-01). For the reset: nothing the SoC can do closes a released mute, so the driver does nothing at a restart, a kexec or a halt (a 310 ms hold was built on key `09b4d2fb3f24` and removed) |
| 4 | A frame written to the node could carry byte 110 = `55` (the controller's firmware update) or a byte 111 other than `53` (which blocks every later power-down from the SoC) | fixed: the node takes no written frame; the driver composes |
| 5 | A power-off asked with the switch on is obeyed by the controller: the machine goes to standby (the standby light lit; back on the second key or the switch). The spec said the controller keeps the supply, and the driver's answer was to wait 3 s and restart; the emulator's model ignores the last frame with the switch on | fixed: the power-off is stock's order (the mixer's standby request and its answer, then the last frame until the supply goes; later, on 2027-01-01, the last frame first), with no restart; xz-emu's model obeys the last frame with the switch on |
| 6 | The second key is reply byte 24 bit 0; the standby light is sent byte 104 bit 0; neither had been read on the unit | the light is a field of the state call; the key reaches the program in the node's records. Both to see on the unit |
| 7 | One transfer of zeros makes the mixer's reply drop byte 0 from `08` to `00`; it comes back about 0.74 s after the program's first frame (2.317 s today; 694 transfers on 2026-11-21). Silence does not drop it: the first reply after the loader's seconds still had `08`. Stock never clocks the mixer zeros | open: [below](#the-click-at-a-boot). Later: by the mixer's firmware bit 3 is an idle flag with no path from the SoC's frames, so "the mixer drops its host" is not what it shows; read on 2027-01-01 as a pulse at the DSP's input 2.000 s before its end, which here is at about 0.317 s and not explained ([mixer.md](../spec/mixer.md#where-the-sources-disagree)) |
| 8 | The reply carries no acknowledgement of the mute, the supply or a fault: "in effect" can only be time since the frame went out | the mute call's state read says asked and in effect, by that time |

## What the driver did at each moment, and does now

| Moment | Before | The controller, by the evidence | Now |
|---|---|---|---|
| Binding to the program's call | zeros every 2.8 ms | every frame dropped; its state as before the reset. Today's `power.first`: 3,363 transfers of zeros to 10.004 s, the reply the same 36 bytes throughout 45 s | the unheld frame from the first transfer |
| The mute call, up | stock's settled frame, whole | the release requested (if not yet released: the controller's own 10 s and 2 s); the lights lit | the same frame, composed; returns at once, `MCULINK_IOC_MUTE_STATE` says when it is on the wire |
| The mute call, down | stock's wound-down frame | the lights dark; byte 109 still set, so by the firmware no change to the mute | the unheld frame (the lights dark and the request cleared); by the firmware it closes nothing once the mute was released |
| A frame written to the node | sent as written | whatever it held, bytes 110 and 111 included | refused |
| The program dies | the last frame stays | as it was | the unheld frame; later (2027-01-01) the last frame with the request taken back |
| A restart, a kexec, a halt | the link stops at a frame's end, whatever stood on it | unchanged across the reset | the same: the controller cannot know |
| The kernel's power-off | the last frame; 3 s; restart if the supply stays | mute closed, the supply off 310 ms later, with the switch on too (executed later: the mute 8 ms after the frame, the supply 318 ms after it) | the mixer's standby request and "standby prepared" first, then the last frame until the supply goes; no restart. Later (2027-01-01) the last frame first |

Across today's restart (`stop-lines.log`, `dmesg-after-restart.log`): the program's "down"
at 286.4039 s, the restart asked at 286.5051 s, the watchdog's shutdown line at 286.5174 s:
the wound-down frame stood about 115 ms. The new kernel bound the link at 0.677 s, in step
(the first reply passed its check), and the reply did not change.

## What closes the mute

Read from the documents, nothing the SoC sends does, short of the power-down:

- The firmware: the release is byte 109 bit 0, read in one state only; after the release no
  field closes the mute.
- The schematic: `ERP_xAMUTE` is the pin the firmware drives so (the controller's pin 100).
  Every bit in which the settled and the wound-down frames differ (the levels, the flags of
  bytes 49 and 101, byte 51 bit 0) goes to a light: the decks' scanned light lines, the
  pads, the grid. The mute circuit's other input, `MAS_VR_MUTE`, is a comparator on the
  master level knob, driven by no microcontroller. The controller has no other output on
  the audio path.

So the controller does not explain what was heard: the wound-down frame standing as silence
(2026-11-20), and today a program start that was silent with that frame standing and popped
with the settled frame put out at once. By the documents the mute had been open since about
12 s after the machine was switched on at about 02:10 (the program's first request at 10 s,
the controller's 2 s), through every kexec and restart after. What could make the two
starts differ, none of it shown: the settled frame lighting the decks' lights at the moment
the mixer and the streams start (a load step on the light rails); something else that
differs between the two programs; or a mute that was in fact closed, by a power-down
nobody counted.

What decides it is a measurement of the line, not a hearing: a meter or a probe on
`ERP_xAMUTE` (the test point by the controller, or pin 8 of the connector to the audio
board; the schematic pages are rendered in the firmware read's folder) while the outputs
call goes up and down on a machine minutes up. If it does not move at "down", the
controller is as read, and the machine's quiet at a stop and at a reset has to come from
the audio path (the DSP's output through the mixer's frame, the streams) or from the
controller's power-down; a hold before a reset then buys nothing by the mute and only
orders the stop (the hold was removed for that reason: finding 3). If it moves, the firmware read is wrong about the release state
and is read again there. Until then the driver's unheld frame clears the request and
darkens the lights: what the hearing calls muted, and harmless by the documents.

## The click at a boot

Later (2027-01-01): cause 3 is found in the audio links, not in the pins as inputs. Through a warm
restart the SoC drove the DSP's clocks and deck 1's data, from the reset to 0.16 s into the
kernel; not after a shutdown by a kernel whose audio mux has the `init` pin state
([audio spec](../../audio/spec/README.md#starting-and-stopping-against-stock)). That accounts for
a pulse at 0.17 s. It does not account for cause 2's trace, which by the mixer's 2.000 s hold
puts a pulse at about 0.317 s, nor for a click at 1.6 to 1.8 s, and pops were still heard during
restarts with the fix (`audio.outputs-transients`).

Heard about 1.6 to 1.8 s after the kernel starts, at every restart through the loader, 8 s
before the program could ask the outputs up. Causes, most likely first:

| # | Cause | For | Against | Decided by |
|---|---|---|---|---|
| 1 | The mute was open through the reset (the controller does not see a warm reset; by the firmware it cannot be closed once released), and what is heard is the audio path starting: the program's first mixer frame and its streams at 1.58 to 1.80 s | the timing; the same start is silent with the wound-down frame standing after a stop (build b3) and pops with the settled frame put out at once; the loader drives no audio pin and no link | by the unit's reading the stop's wound-down frame should still have held the mute through the reset, since zeros change nothing | the key with the unheld frame and the 310 ms hold: if the click at 1.7 s goes, the 90 ms before the reset was too short for the mute; if it stays, the mute was open and only the controller's power-down closes it. Later: the hold was removed before that test (finding 3); the harness bears out that only a power-down closes the mute |
| 2 | The mixer's reply byte 0 bit 3 falling on our first zeros (0.69 s) and back at 2.317 s (read then as the mixer dropping its host; later, by its firmware, an idle flag: finding 7) | measured at every boot; stock never does it | the click is heard before 2.3 s, by the owner's account | with the kernel long up and the program held, write the mixer 96 bytes of zeros, then its idle frame, and listen 0.7 s later; read `/dev/mcu-mixer` for byte 0 |
| 3 | The SoC's reset itself: every pin an input for seconds, the codec's clocks gone | the pop heard "as the screen goes off" at a plain reboot | that pop is at the reset, not at 1.7 s | the hold before the reset (built that day, then removed: finding 3) |
| 4 | Our zeros releasing the mute | | the controller drops them; the reply does not change in `power.first` | settled |

## Assumptions the driver and its spec made

| Assumption | |
|---|---|
| Clocked zeros, the outputs are muted | contradicted: zeros are dropped |
| The wound-down frame mutes | heard on the unit; contradicted by the firmware; open |
| The settled frame opens the outputs | established: it carries the release request |
| Which bytes of either frame matter is unknown | established now, field by field (the spec) |
| A release in the first seconds clips, at ten seconds it is clean; the wait is the program's | the controller itself refuses a release before 10 s from its own start and adds 2 s. After a warm reset it is already released, and the program's wait decides nothing |
| The controller keeps the supply while its switch is on | contradicted: it powers down to standby |
| A last frame needs the switch off | contradicted likewise |
| The power switch is reply byte 27 | established |
| 116 bytes clocked, the reply in the first 36, the checks | established |
| Polling every 2 ms is stock's period, not a deadline | established: no time-out exists |
| The first exchange after binding is lost on this link | not seen today (the first reply passed); the earlier ones came with the slip, which the realignment answers. What causes a slip is not established (the firmware frames by chip select: the spec's README, the realignment) |
| `request-gpios` unused | the firmware drives its request line only under the mode byte (108), which stock leaves 0: established for running |

## The interface

On `/dev/mcu-erp`; the frame is the driver's.

| Call | |
|---|---|
| `MCULINK_IOC_MUTE` `_IOW(0xd8, 1, int)` | 1 up, 0 down; returns at once |
| `MCULINK_IOC_MUTE_STATE` `_IOR(0xd8, 2, int)` | bit 0: what was asked; bit 1: a transfer has carried it |
| `MCULINK_IOC_ERP_SET` `_IOW(0xd8, 3, struct)` | every field at once: `u8 lights[2][52]; u8 mute_off; u8 standby_light; u8 reserved[2]` (`mute_off` was `unmute`, the layout the same) |
| `MCULINK_IOC_ERP_GET` `_IOR(0xd8, 4, struct)` | the fields as they stand |
| `MCULINK_IOC_MUTE_WAIT` `_IOW(0xd8, 5, int)` | as the first, returning when a transfer has carried it; for a caller that is leaving. `ETIMEDOUT` if the link carried nothing for 500 ms, `EINTR` |
| `poll` | writable again once the state last set has gone out on the wire; on every node, once the frame last written has |
| `write` | refused, `EOPNOTSUPP` |

The driver sends its holder's fields; at the kernel's power-off the last frame, and then, the
mute closed, the mixer's and the jogs' standby requests (since 2027-01-01; before, the last
frame came after them). The machine's states (starting, running,
standby, stopping) are the program's, built from these fields.

What a node is sent after it is closed: the frame last written, the power controller's with
the mute's release no longer requested (since 2027-01-01; before, its lights went dark). Zeros are no frame to any of them (each drops
a frame whose check fails); a program that stops in order writes its own
off frames first, and one that died leaves its lights until it is started again.

### What zlktr-xz changes

- The mute call returns at once: wait on the state read (bit 1) or use the waiting call
  at a stop. The state read is 0 to 15, never -1.
- Nothing is written to the erp node (it wrote nothing).
- The lights of its own, when it has them, by the state call; until then "up" lights stock's
  settled lights.
- A restart of the program is a start: the outputs are down when it opens the node.
- Its wait before "up": after a cold start the controller's own timing covers the first
  seconds; after a warm restart or a program restart only the program's settle does.
- A power-off asked with the switch on ends in standby on the unit, not in a restart.
- The mixer's standby request (its frame's byte 0 bit 7) is the driver's, at the kernel's
  power-off only; the program never sends it at a stop or a restart, since the mixer then
  holds the DSP in reset until a power cycle.

## To do on the unit

| What | How | Decides |
|---|---|---|
| The boot click and the reset pop with this key | a `reboot` with the owner listening | cause 1 against 3 |
| Whether the mute line moves at "down" | a meter on `ERP_xAMUTE` while the mute call goes up and down, the machine minutes up; failing that, by ear with the state call, one field at a time, a tone playing | finding 2 |
| The mixer's host-present | zeros then the idle frame to `/dev/mcu-mixer`, kernel long up | cause 2 |
| The standby light and the second key | the state call with `standby_light` 1; press the key while reading `/dev/mcu-erp` (reply byte 24) | finding 6 |
| A power-off with the switch on | needs the owner's word: the machine goes to standby | finding 5 |
