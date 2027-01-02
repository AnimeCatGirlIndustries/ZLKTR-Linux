# The power controller's protocol

What the power controller (the `erp` node: an M16C/64A on the standby rail) does with what
the SoC sends it, and what it answers. This is the one statement of it: the driver
(`drivers/misc/mculink/`), the emulator's model and zlktr-xz's program follow it and do not
restate it.

Where each statement comes from is marked:

| Mark | Evidence |
|---|---|
| FW | the controller's firmware, read statically on 2026-12-05, by the kernel position |
| FW-L | the same firmware's lights, keys and converter readings, read statically a second time on 2027-01-01 by zlktr-xz's control-surface position. Not run and not seen on the unit; its times are the timers' counts, within about 5 % |
| SM | the service manual: RRV4698 p. 20 (the start and fault charts), RRV4699 (schematics) |
| FW, executed | the firmware run in a harness, its own code against a model of the chip's peripherals, by the kernel position from 2026-12-05; its scenarios named where used. Times in its model are within about 5 % |
| TR | a trace or a sitting on the unit, named where used |
| HOST | zlktr-xz's static reviews of the stock host program (2026-11-24; the lights and keys, 2027-01-01) |
| INF | inferred; the reason is given |
| NK | not known |

Offsets are this driver's wire order, decimal, from 0.

## The transfer

| | | |
|---|---|---|
| The far end | a clock-synchronous serial port with the SoC's clock, most significant bit first; the chip select frames a transfer: after it has been high for about 0.4 ms the controller arms the next one. A transfer cut short is thrown away at the next arming. The first frame after the link arms is not taken | FW; the first frame FW, executed (in every scenario that sends, its first frame "found the receiver not armed") |
| Length | 116 bytes in; the reply's bytes go out as they are clocked, the first 36 written by the controller | FW, TR |
| The check, both ways | CRC-16/X-25; sent: over 0 to 111, at 112 and 113, high byte first, 114 and 115 not read; reply: over 0 to 31 at 32 and 33 | FW, TR |
| A frame whose check fails | dropped whole: nothing in it is used, nothing is counted, the state before it stands. A frame of zeros is such a frame | FW |
| No frames at all | nothing: there is no time-out on the link. The controller neither mutes, nor resets the SoC, nor powers down because the SoC is quiet | FW; TR (`kernel.stock-stop`) |
| The SoC's reset | not seen by the controller: a warm reset, a watchdog reset and a kexec change none of its state. It holds the SoC's reset line only at its own start and power-down | FW |

## The frame the SoC sends

| Bytes | Field | Values | |
|---|---|---|---|
| 0 to 51 | deck 1's lights | 0 to 47: twelve lights of four bytes; 49: eight key lights, a bit each; 51 bit 0: the USB1 STOP light ([the lights](#the-lights)); 48, 50: not read. Every one drives a light and nothing else | FW; FW-L; SM (the nets); HOST (the two blocks) |
| 52 to 103 | deck 2's lights | the same; 103 bit 0: the USB2 STOP light | FW; FW-L |
| 104 bit 0 | the standby light (the light of the second key, shared with REC) | the pin is driven to the bit's inverse; 1 lights it. Taken only when the byte differs from the last one applied, and the controller leaves that at 1 with the light off when its own first 7 s end and when it leaves mode 1 or 2 (byte 108): a 1 sent then lights nothing until a 0 has been sent | FW; FW-L; SM (the light's transistor) |
| 105 bits 7 and 6 | the key lights' level (`light_level` in the driver): the eight of byte 49 and the eight of byte 101, and nothing else | two levels: 0 and 1 light them in 11 scans of 21, about half; 2 and 3 in every scan. The stock host sends its user's brightness setting, 1 to 4, less one: `80` in the traced starts. The controller's own first value is 3 | FW-L; HOST; TR |
| 106, 107 | not read | | FW |
| 108 | a mode for the controller's request and write lines (`ERP_REQ`, `ERP_WRITE`, `ERP_PNL_WRITE`) | 0 as stock runs: the request line low. 3: the request line copies `ERP_CONT`. 4: the request line high. 5: the two write lines copy `ERP_CONT`, the request line low. 1: every light off; 2: every light on (the stock host's display test sends them, HOST); the controller writes them again at every tick while the value holds, over whatever the frame says, and when it is left shows its own idle lights until the next frame; the request line low. Any other value acts as 0. The stock host's factory port tests of these lines fit it (INF) | FW; 1 and 2 FW-L |
| 109 bit 0 | `bMuteOff` (the stock host's name; `mute_off` in the driver): the request to release the analogue mute | 1: requested. Read only when the byte changes | FW; HOST |
| 110 | `55`: the controller blanks its lights and enters its firmware update | never sent by this driver | FW |
| 111 | the standby request (the stock host's name; its `goStandby` path; `power_down` in the driver): `53`: power down. Any other value but 0 is latched and makes the controller deaf to a later `53` from the SoC until its next power-down by the switch or a fault | never sent but in the last frame | FW; TR (the last frame) |

Light data (0 to 105) is ignored for the first 7 s after the controller starts the machine,
during which it lights everything itself. It is ignored too while a switch-off is waiting,
except the two USB STOP lights (51 and 103 bit 0), which are taken in that wait. FW; FW-L.

The frames stock sends, against these fields (TR: stock's cold start of
2026-11-24, read again on 2026-12-05): its first transfer, 10.89 s after its kernel starts, is 36 bytes
of zeros; from 11.00 s every frame passes its check and already carries byte 109 = `01`,
the settled lights, 105 = `80`; the one thing that moves afterwards is byte 51 bit 0, on and
off every quarter second until 17.08 s, then on. So stock asks for the release in its first
frame and the controller times it. Stock's frame after the switch goes off has the lights
dark (each of the twelve at colour 0 with its dim flag 1, no key light) and 109 still `01`; its
last frame is zeros but 109 = `01` and 111 = `53`.

### The lights

FW-L, with SM for the nets. Deck 2's are at the same places from byte 52.

Bytes 0 to 47, four to a light: red, green, blue, and a dim flag (any value but 0).

| Bytes | Light | Full |
|---|---|---|
| 0, 4, 8, 12 | the pad mode keys: HOT CUE, BEAT LOOP, SLIP LOOP, BEAT JUMP | 30, 30, 30 |
| 16, 20, … 44 | pads 1 to 8 | 30, 30, 90: a pad's blue has a pin of its own and is not multiplexed |

A level above full is full. Levels are copied from every accepted frame and shown from the next
turn of the controller's own cycle, about 11 ms, so one that stands for less can go unseen.
The dim flag lowers red and green, and the blue of the pad mode keys; that it leaves a pad's blue
as it is, is INF. Which line is red, green or blue was traced on the sheet for one group of
eight, and the rest follow by their resistors (INF); the stock host orders them the same (HOST).

| Bit of byte 49 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| Key light | RELOOP | SLIP | REV | VINYL | MASTER | SYNC | MASTER TEMPO | TEMPO RESET |

These are applied only when the byte changes; the controller's own idle lights leave VINYL's bit as
the last one applied, so a first 0 is a change and puts VINYL out (FW-L).

In normal running the controller itself lights
REV, VINYL, SYNC and MASTER in one scan of 21, whatever the frame says: a faint glow when off.

The controller has no fade, blink or pattern for the SoC to ask for.

Holding CALL NEXT and REV of the right deck as the controller starts puts it in a test of its
panel: it then takes nothing from any frame, byte 111 included.

## The reply

| Bytes | Field | |
|---|---|---|
| 0 to 1, 12 to 13 | VINYL SPEED ADJUST (the TOUCH/RELEASE knob), high byte first: 0 to 1,023, its first and last 10 steps held at the ends, not inverted | FW-L; SM |
| 2 to 3, 14 to 15 | the TEMPO slider, high byte first: 0 to 16,368, the sum of the last 16 samples, inverted | FW-L; SM |
| 4 to 5, 16 to 17 | the slider's centre trimmer, set at the factory, in the same scale: not a control | FW-L; SM; its purpose INF |
| 6 bits 0 to 3, 18 bits 0 to 3 | the pad mode keys HOT CUE, BEAT LOOP, SLIP LOOP, BEAT JUMP, from a resistor ladder: one at a time, the first of them when several are held | FW-L; SM; HOST |
| 7, 19 | pads 1 to 8, bit 0 first: down above 838 of 1,023, up below 155. No velocity is sent | FW-L; HOST |
| 8 to 11, 20 to 23 | the other keys ([the keys](#the-keys)) | FW-L; SM; HOST |
| 24 bit 0 | the second key (REC, standby and wake), pressed: told after two ticks, about 0.25 ms; its release after about 20 ms | FW-L; HOST (a key event) |
| 25 bit 0 | TRACK MARK | FW-L; SM; HOST |
| 26 | 0 | FW |
| 27 bit 0 | the power switch: 1 on | FW; TR |
| 28 to 29 | `01 00` | FW |
| 30 to 31 | 0 | FW |
| 32 to 33 | the check | FW; TR |

No byte reports the mute, the main supply, a fault or the controller's state. FW.

### The keys

FW-L, SM and HOST agree on each (for SEARCH, TRACK and SHIFT the sheet of their own board: the deck
board's notes on them differ). Deck 2's are 12 bytes on. 1 is pressed: told after two scans,
1 to 2 ms; a release after 21, about 20 ms.

| Byte | Bit 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| 8 | LOOP IN | LOOP OUT | 4 BEAT | TEMPO RANGE | CALL NEXT | CALL PREV | CUE MEMORY | CUE DELETE |
| 9 | RELOOP | SLIP | REV | VINYL | MASTER | SYNC | MASTER TEMPO | TEMPO RESET |
| 10 | SEARCH forward | SEARCH reverse | TRACK forward | TRACK reverse | USB1 STOP (byte 22: USB2 STOP) | 0 | 0 | 0 |
| 11 | SHIFT | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Its states

| State | Is | Leaves on |
|---|---|---|
| standby | the main supply off, the mute closed, the link off: of the machine's rails only the three always-on ones stay (SM, the voltage table: 12 V, 5 V and 3.3 V "E"; every light, display, converter and processor rail off). After a power-down asked with the switch on, or a fault: the standby light lit (a fault: blinking every 125 ms) | the switch off then on; with the switch on, the second key |
| starting | the supply on, the resets held about 0.34 s (FW, executed: `c7_back`, the supply back at 1326.9 ms and the resets released at 1667.5 ms after the switch), then released; the link armed | the resets released |
| running, muted | the link answered; the mute closed. A 10 s timer runs, started 0.44 s after the resets' release | the timer out and the release requested (109 bit 0 in an accepted frame) |
| running, release pending | a 2 s timer runs; byte 109 is no longer read | the timer: the mute opens |
| running, released | the mute open | only a power-down |
| ending | the link off, the lights blanked; on an accepted `53` the mute closes 8 ms after the frame and the supply goes 310 ms after that, 318 ms after the frame, and the resets are held | standby |

FW throughout; the timer's start and the ending's times FW, executed (scenarios `val_early`,
`c5_on`, `c5_off`); the two-second wait after the request is also the service manual's start
chart (SM).

## The mute

The line is `ERP_xAMUTE`: high, the mute is off; low, on (SM, the audio board's mute
circuit). It is the controller's pin 100 (SM, RRV4699 UCOM 1/3), the pin the firmware
drives as below. The audio board's circuit takes a second net, `MAS_VR_MUTE` (high: the
master mute on): no microcontroller drives it; it is a comparator on the master level
knob, which mutes with the knob at its least (SM). The controller has no other output on
the audio path: no amplifier enable, relay, converter reset or rail enable (SM); what else
it can do to the sound is the main supply and the resets.

| When | The line | |
|---|---|---|
| The controller's own start; the main supply coming on | low | FW |
| Running, muted: any frame, accepted or not, or none | low | FW |
| The release | high 2 s after the first accepted frame with 109 bit 0 set that arrives once the 10 s timer, started 0.44 s after the resets' release, has run out; so: the later of (release of the resets + 0.44 s + 10 s) and the request, plus 2 s; a request already standing when the 10 s runs out is taken at the controller's next main-loop step, so its 2 s starts about 0.24 s after the 10 s ends (`c6_wait`: 10 s out at 11486.9 ms, the 2 s loaded at 11728.7 ms, released at 13775.8 ms; `c5_on` the same) | FW, executed (`val_early`, `val_late`); SM |
| Released: an accepted frame with 109 bit 0 clear, or with the lights dark; zeros; no frame | no change: nothing the SoC sends closes it again | FW, executed (`c1_hi`, `c2_hi`, `c3_hi`, `c4_fields`: the wound-down frame, the unheld frame, zeros, silence, and each light field alone, after the release); SM (the light fields reach lights only). What was heard on the unit as the dark-lights frame muting (TR, 2026-11-20; 2026-12-05) is not the controller's doing: [the audit](../notes/power-controller-audit.md#what-closes-the-mute) |
| A supply fault | low after 4 ms of the fault input; back as it was if the input recovers; after 50 ms the power-down | FW; SM |
| A power-down: byte 111 = `53` accepted, or the switch off for 100 s with no `53`, or the switch off with no frame ever received | on `53`: low 8 ms after the frame, the supply off 310 ms after that (318 ms after the frame), the switch on or off; the other two: low, then the supply off about 310 ms later | `53` FW, executed (`c5_on`, `c5_off`); the 100 s FW, executed (`c6_wait`: the line low 102 s after the switch went off, the supply 310 ms after that); no frame ever received FW |
| The mains goes | the audio board's mute circuit closes by itself, from capacitors of its own, whatever the line says | SM |
| In standby | low; 12.7 s after entering standby the firmware raises the pin with the supply off | FW; why NK |

## The power switch, the second key, the power-down

| | | |
|---|---|---|
| The switch goes off while running | reply byte 27 goes to 0, the lights are blanked but for the two USB STOP lights, which stay as the SoC has them (FW-L), and the controller waits 100 s for `53`; then powers down by itself. With no frame ever received it powers down at once | FW; TR: the unit stayed up 81 s and went down on the last frame at 93 s |
| The switch goes back on during that wait | the controller gives itself the power-down 3 to 4 ms after the switch goes on, whatever the SoC is doing: the mute low at 8 ms, the supply off and the SoC's and the panel's resets held at 318 ms, the supply back at 1.33 s, the resets released at 1.67 s; the machine runs again muted, from a hard reset with nothing unmounted. An off of 11 ms is enough: there is no debounce beyond the input scan | FW, executed (scenarios `c7_back` and `c7_flick`). Not tried on the unit |
| `53` with the switch on | obeyed all the same: the machine powers down into standby with the standby light lit, and starts again on the second key, pressed alone (the controller reads no other key in standby), or the switch off and on. This is the machine's standby: zlktr-xz's program asks it through the kernel's power-off | FW; FW, executed (`c5_on`: the supply off 318 ms after the frame, on again 10 ms after the key, the resets released 335 ms after that); TR (2026-12-20: the kernel's power-off with the switch on, the unit silent on the network after the last frame, and a cold start on the second key, the loader's mark 8.25 s before the kernel's clock) |
| The second key while running | reported in reply byte 24; the controller does nothing of its own | FW |

## What the driver does with this

| The driver | Because |
|---|---|
| Composes the frame from fields (`ErpState` in `link.zig`): the two light blocks, the standby light, the release request (`mute_off`); `light_level` (105) = `80`; 108, 110, 111 zero | the fields above; 105 full, as in stock's traced starts; stock's values for what it never varies |
| Takes no written frame on this node (`EOPNOTSUPP`, whatever its length) | bytes 110 and 111 |
| From binding until a program sets a state: an accepted frame, the release not requested, the lights dark as stock sends them | zeros are dropped, so they said nothing; a controller still muted stays muted |
| Held: its holder's fields. Once no file is open for writing: the same, the release no longer requested | the end of a program switches no light while the outputs are open, unless it asked for dark lights itself ([the interface](README.md#behaviour)); a program that died before the controller took the request leaves nothing asked |
| Derives the mute from this timing (`Mute` in `link.zig`): open 2 s after the first transfer, with a reply that passed its check, to carry `mute_off` once the 10 s timer has ended, or 2.24 s after the timer's end for a request standing then; a request taken back before it was taken counts for nothing; the timer's end placed 10.44 s after the resets' release, the release put at the loader's mark before the kernel's clock (else at its zero), no earlier than the truth. Gives it as the mute state's bit 2 and waits on it with the waiting call's 2 ([the interface](README.md#the-power-controllers-calls)) | "The mute" above: no reply byte reports it, and an estimate that can only be late never opens the streams into a closed mute |
| Keeps in SRC_GPR10, which only a power-on reset clears, whether this boot followed a supply-on (bit 0) and whether the controller has taken the mute's release (bit 1, set at the taking: it opens 2 s later whatever follows): a warm start after a run in which it was taken starts with bit 2 set, and says so in bit 3 | the controller does not see a warm reset (the transfer table, "The SoC's reset"); its supply-on is the SoC's only power-on reset ([the decision](README.md#the-power-controllers-calls)) |
| A restart, a kexec, a halt: nothing | the controller cannot know of them and closes a released mute at nothing the SoC sends; the outputs stay as the last release left them |
| The kernel's power-off: first the last frame (`mute_off` 109 = `01`, `power_down` 111 = `53`) on every transfer until the supply goes; 10 ms after the controller took one, the mixer's and both jogs' standby requests (the mixer then holds the DSP in reset: the mixer's firmware, [mixer.md](mixer.md); a jog darkens its display, ring and lights: [jog.md](jog.md)) | the controller closes the mute itself, 8 ms after the frame and 310 ms before the supply goes, with its switch on too: what the DSP, the converters and the displays do when they stop is then not heard. Stock sends the last frame after the others have answered ([the interface](README.md#interfaces)) |
| Reads the switch from reply byte 27 bit 0; the switch read on again after it was read off: a warning, `emergency_sync()` and `emergency_remount()` | the controller then powers down by itself, the supply off 318 ms after (the switch back on, above) |
