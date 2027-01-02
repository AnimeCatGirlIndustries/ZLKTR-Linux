# The mixer microcontroller's protocol

What the mixer's microcontroller (the `mixer` node: an SH7269 on the main board, which runs
the DSP, the converters, the master attenuator and the level meters) does with what the SoC
sends it, and what it answers. This is the one statement of it: the driver
(`drivers/misc/mculink/`), the emulator's model and zlktr-xz's program follow it and do not
restate it. The power controller's is [power-controller.md](power-controller.md).

Where each statement comes from is marked:

| Mark | Evidence |
|---|---|
| FW-F | the microcontroller's firmware and the stock host program, read statically by zlktr-xz's controls and power line on 2026-12-05 |
| FW-M | the microcontroller's firmware, read statically a second time for this file on 2026-12-05, with a fuller decompilation, by the kernel position |
| FW-K | the keys, the switches, the lights, the effects' state, the settings and the player and beat records, in this firmware, the panel's and the host program, read statically on 2027-01-01 by zlktr-xz's control-surface position |
| DSP | the program the microcontroller loads into the DSP, and its own task that changes the DSP's sources, read statically on 2027-01-01 by the power and standby position |
| HOST | the stock host program (1.26) read statically on 2026-11-24 by zlktr-xz's firmware review (in the private evidence); with the program's symbols; the settings', effects' and play states' names, 2027-01-01 |
| SM | the service manual: RRV4699 MAIN 13/15 (PDF p. 19), RRV4698 p. 20 |
| TR | a trace or a sitting on the unit, named where used |
| INF | inferred; the reason is given |
| NK | not known |

Nothing in the firmware readings was run: all are static. Where the first two agree the mark is
FW; where only one has it, its own mark. Offsets are this driver's wire order, decimal, from
0; bit 0 is the least significant. A name in `code type` is the stock host program's own
symbol: the names to use for these fields.

## The transfer

| | | |
|---|---|---|
| The far end | a clock-synchronous serial channel with the SoC's clock, two DMA channels of 96 bytes. The firmware reverses the bits of each byte, so the wire is most significant bit first | FW-M |
| Length | 96 bytes both ways. The reply is the first 54 bytes (56 with the two zero bytes); bytes 54 to 95 go out as zeros | FW-M; TR |
| The check, both ways | CRC-16/X-25, high byte first; sent: over 0 to 91, at 92 and 93; reply: over 0 to 51, at 52 and 53. | FW; HOST |
| The ready line (`MIXER_xRDY`, low: ready) | driven low when the reply is built and both DMA channels are armed; driven high by the interrupt at the 96th received byte. No timer and no least period: it is high for as long as the check, the frame's use and the next reply take. On the unit, 13 to 81 us | FW-M; SM (the net); TR (the time) |
| A frame whose check fails | dropped whole: nothing in it is used. A counter moves, which nothing reads. The microcontroller sleeps 2 ms with the line high, arms the link again and goes on. A frame of zeros is such a frame | FW |
| A receive error | the same: counted, 2 ms, armed again | FW |
| A transfer of fewer than 96 bytes | the DMA does not finish and the line stays low; the next transfer's bytes complete the frame, which fails its check; the 2 ms re-arming puts the link back in step | FW-M; INF (from the DMA's length) |
| No frames at all | nothing. The link's task waits without limit with the line low; every setting keeps its last value. There is no watch on the host anywhere: no mute, no reset of the DSP, no bit cleared | FW |
| The first exchange after its reset | the link is set up sixth of 24 start-up steps, before the DSP is started: the line goes low within the first milliseconds. The first reply has byte 0 = `00`, the DSP's, the panel's and the XPAD's versions zero, its own version set | FW-M; the time INF |
| Nothing has to be sent first | no hand-shake. What the SoC must send for the mixer to mix is the start-up flag ([its states](#its-states)) | FW |

## The frame the SoC sends

Built by the host's `ui::MixerCpuCom::assemble()`; used by one routine of the firmware. The
settings' names are the getters of the host's `uif::IMixerSetting`; which getter feeds which
bits is HOST's reading of the calls, and the pairing of a symbol to a row here is by its
meaning.

| Bytes | Field (host name) | Values | What the mixer does with it | |
|---|---|---|---|---|
| 0 bit 7 | the standby request (`goStandbyMode()`) | 1: asked | starts the standby sequence, which ends with the DSP held in reset ([its states](#its-states)); passed on to the panel microcontroller | FW; HOST |
| 0 bit 6 | none: the stock host never sets it | | on a change from 0 to 1 in an accepted frame: the frame is used, then the link sleeps 2 ms and is armed again, as after a bad check. Echoed in reply byte 0 bit 6 | FW |
| 0 bit 5 | the start-up flag (`startupMixerFunction()`) | 1 once the host's audio engine is up; never cleared by the host | lets the mixer's tasks start, no sooner than 7 s after the microcontroller's own start. Read for nothing else, and not again once they run | FW; HOST |
| 0 bit 4 | test pattern on (`setTestPattern(bool, int)`) | | on a change from 0 to 1: test mode, left only by a reset | FW; HOST |
| 0 bits 3 to 0 | none | the host clears bit 3 and never sets the rest | not read | FW |
| 1 bits 7, 6 | PC control on channel 2, channel 1 (flags of the host's `PcChController`) | | each chooses that channel's source in the DSP: 1, the computer, when set; 4, the SoC's link, when clear. A change is a fade each way, by the DSP's program, and takes the channel off its source for a time ([the source change](#the-source-change)); both set also turns on a group of USB-MIDI outputs | FW-M; FW-K; DSP; the name FW-F, HOST |
| 1 bits 4, 3 | the two arguments of `setPortState(int, int)` | | used only in test mode: the test code sent to the panel becomes 3 (bit 4) or 4 (bit 3). The factory port test's | FW-M; HOST |
| 1 bits 2 to 0 | the test pattern's number (`setTestPattern`) | | in test mode, sent to the panel as its test code when under 3; echoed in reply byte 1 | FW; HOST |
| 2 bits 7, 6 | SHIFT (the host's key `0x4103`) held on deck 2, deck 1 | | bit 7 with byte 1 bit 7, or bit 6 with byte 1 bit 6: the four channel CUE keys are locked (presses dropped, their lights held on; MASTER CUE is not) | FW-M; FW-K; HOST |
| 4 bit 0 | equalizer curve (`getCurrentEqualizerCurve_`) | 0 EQUALIZER, 1 ISOLATOR | a DSP parameter; also, set, makes "all three EQ knobs down" turn a channel's on-air flag off | FW-M; HOST; TR (the archived deck project's bench, 2026-11-16) |
| 4 bit 1 | master equalizer (`getCurrentMasterEq_`) | 0 MASTER OUT, 1 MASTER OUT and BOOTH | a DSP parameter | FW-M; HOST; TR |
| 4 bit 2 | peak limiter (`isCurrentPeakLimterOn_`) | 1 on | a DSP parameter | FW-M; HOST; TR |
| 4 bit 3 | microphone out to booth (`isCurrentMicOutToBoothOn_`) | 1 on; set in stock's frame at rest | a DSP parameter | FW-M; HOST |
| 4 bit 4 | talkover mode (`getCurrentTalkOverMode_`) | 0 ADVANCED, 1 NORMAL (INF, from the menu's order) | a DSP parameter | FW-M; HOST |
| 4 bit 5 | headphones stereo (`isCurrentHeadphonesStereo_`) | 1 stereo; set at rest | a DSP parameter | FW-M; HOST |
| 4 bits 6, 7 | the control tone of channel 3, of channel 4 (the host's settings 141, 142) | 0 PHONO, 1 LINE | used while that channel's input selector is at the computer: drives its `CHx_SEL` pin, high for PHONO | FW-K; HOST |
| 5 bits 1, 0 | the mixer's MIDI messages (the host's setting 143) | 0 off, 1 send, 2 send with the time parameter | a mode three of the mixer's tasks read; at 1 the browse selector's steps to USB are held to a range. What it changes in the messages: NK | FW-M; FW-K; HOST |
| 6 bits 1, 0 | channel fader curve (`getCurrentChFaderCurve_`) | 0, 1, 2 = CURVE 1, 2, 3 | a DSP parameter; also the on-air flag's fader threshold | FW; HOST; TR |
| 6 bits 3, 2 | crossfader curve (`getCurrentCrossFaderCurve_`) | 0, 1, 2 = CURVE 1, 2, 3 | a DSP parameter | FW; HOST; TR |
| 6 bits 5, 4 | master attenuator (`getCurrentMasterAtt_`) | 0: 0 dB; 1: -6 dB; 2: -12 dB; 3: the pins left as they are | two port pins, the nets `MAS_ATT_6dB` and `MAS_ATT_12dB` (high: attenuate): an analogue attenuator, not the DSP and not a converter's register. There is no mute value | FW; SM; TR |
| 6 bits 7, 6 | booth monitor attenuator (`getCurrentBoothMonitorAtt_`) | 0, 1, 2 = 0, -6, -12 dB | a DSP parameter: done in the DSP | FW-M (FW-F: what it drives not determined); HOST; TR |
| 7 bits 1, 0 | talkover level (`getCurrentTalkOverLevel_`) | 0 to 3 = -24, -18, -12, -6 dB | a DSP parameter | FW; HOST |
| 7 bits 3, 2 | the USB output level (the host's setting 140) | 0 to 3 = -19, -15, -10, -5 dB | a word of the DSP's block | FW-M; FW-K; HOST |
| 7 bits 5, 4 | the pads' and buttons' brightness less one (`getCurrentPadButtonBrightness_`) | 2 at rest | passed to the panel microcontroller, which uses two levels: 0 and 1 light in 11 counts of 21, about half; 2 and 3 in every count. Every light and meter of the mixer section but the microphones' ON, CLIP and input lights (half of the scan's slots read, the others INF) | FW; FW-K; HOST |
| 7 bits 7, 6 | FX quantize mode (`getFxQuantizeMode_`) | the host's 0 becomes 2, 1 becomes 3, any other 0 | read by the effects code | FW; HOST |
| 8 to 9 | the counter | 16 bits, high byte first; the host adds one at every frame it builds | compared with the last accepted frame's. Equal: bytes 10 to 91 of this frame are ignored, bytes 0 to 7 still used. Any other value is taken: no order is checked, nothing counts repeats | FW; HOST |
| 10 bits 3 to 0 | the link flag of players 4 to 1 | the host sets bits 0 and 1 always, 2 and 3 by the link's state | a change tells the mixer's quantize task that player's link came or went | FW-M; HOST |
| 11 bits 7 to 4 | player 4 to 1's record is in this frame | `30` at rest: players 1 and 2 | | FW-M; HOST |
| 11 bits 3 to 0 | player 4 to 1's beat record is in this frame | set for one frame at a new beat | | FW-M; HOST |
| 12 to 59 | four player records, 12 bytes each, players 1 to 4: three 32-bit words, high byte first: [the play state](#the-play-states), the track's BPM times 100 before the slider (`7f ff ff ff`: none), the slider's tempo with 1,048,576 as the track's own speed | at rest in stock's frame: all zero but the BPM words of players 1 and 2, `7f ff ff ff` | when its flag is set and it differs from the last: sent to the quantize task. They serve the beat effects' quantize and tempo only. It takes the BPM times the tempo as the tempo heard, and holds it at 40 BPM when it is lower | FW-M; FW-K; HOST |
| 60 to 91 | four beat records, 8 bytes each: the two words of `setBeatInfo(int, unsigned long, unsigned long)`: the BPM times 100, and the time to the next beat at the track's own speed in milliseconds (the unit INF; `ff ff ff ff`: none) | zeros but at a new beat | when its flag is set: sent to the quantize task | FW-M; FW-K; HOST |
| 92 to 93 | the check | | | FW |
| 94 to 95 | zero | | not looked at | FW-M |

No field of the frame mutes a converter, and none is a soft mute. FW-F.

### The play states

The names are the stock host's own (HOST); what the mixer does is FW-K.

| Value | Name | Value | Name | Value | Name |
|---|---|---|---|---|---|
| 0 | NO_DISC | 6 | CUE_STANDBY | 14 | ERROR |
| 2 | TRACK_SEARCH | 7 | CUE_SAMPLER | 16 | PC |
| 3 | PLAY | 8 | JOG_SAMPLER | 17 | END |
| 4 | LOOP | 9 | SCAN | 18 | EMERGENCY_LOOP |
| 5 | PAUSE | 10 | STOP | any other | UNKNOWN |

The mixer takes 3, 4 and 7 as running, and 5 as well in one of its tempo modes. It tells no other
value apart. Which of them the stock player sends is NK. This
is the numbering of the players' link records; the play states [jog.md](jog.md) names are another (INF: 3 is paused there).

**Byte 33 in stock's first frames.** At a stock cold start byte 33 is `10` in the first 49
frames and `00` after (TR: stock's cold start, 2026-11-24). It is the
second byte of player 2's tempo word (bytes 32 to 35): the host's getter gives 1,048,576 for
a player that is not there yet. It is a value, not a control; the mixer has no rule about
first frames, and reads the word only when byte 11 bit 5 is set. FW.

The frame stock settles on, as zlktr-xz's program keeps it (`src/devices/links/mixer_frame.zig`,
from two traced starts): byte 0 = `20`, 4 = `2c`, 5 = `01`, 6 = `05`, 7 = `a1`,
10 = `03`, 11 = `30`, bytes 16 to 19 and 28 to 31 `7f ff ff ff`, the rest zero but the
counter and the check (TR). By the host's code byte 0 is `00` until its engine is up and
`a0` while it asks for standby (FW-F); the traced cold start had `20` from its first frame
(TR, by zlktr-xz's reading of it).

## The reply

Built once a cycle from the mixer's state, before the line goes low. The host's names are
its getters on `ui::MixerCpuCom`.

| Bytes | Field (host name) | Filled from | |
|---|---|---|---|
| 0 bit 7 | standby prepared (the host then calls `notifyPreparedToStandby`) | set by the standby sequence, about 11 ms after the request; never cleared | FW; HOST |
| 0 bit 6 | none | the last accepted frame's byte 0 bit 6 | FW-M |
| 0 bit 4 | test pattern on (`getTestPattern(bool&, int&)`) | set at test mode's start; never cleared | FW; HOST |
| 0 bit 3 | the host's leave for its auto-standby and screen saver (`isAutoStandbyPermitted()`, `isScreenSaverPermitted(bool&)`): the mixer is idle | 1: normal mode, no meter segment or clip light lit and no control moved in the last millisecond or so. 0 in the first reply after its reset, 1 from the second, whatever the SoC sends. Nothing in the SoC's frame feeds it | FW-M; FW-F (0 then 1 after the first reply); HOST (each change moves the permission) |
| 0 bits 2 to 0; 1 bits 7 to 5; 8 bits 7, 6; 10 bits 7 to 4; 19 bit 7 | none | not written by the builder. Because the buffer's bits are reversed in place each cycle, they show the last cycle's bits 7 to 5 of byte 0, the test number, and so on, mirrored: with standby prepared byte 0 reads `81` from the next cycle | FW-M, by reading; not seen on the unit. TR: byte 19 bit 7 moving for a moment at a press of the selector fits it |
| 1 bits 2 to 0 | the test pattern's number (`getTestPattern`) | the sent number | FW; HOST |
| 2 to 3 | | never written: zero | FW-M |
| 4 to 7 | the last key (`getLastKey()`) | no writer found in the firmware: zero in this version | FW-M; HOST |
| 8 to 11 | the switch state (`getSwState()`) | 8: three 2-bit positions from the panel microcontroller: the CH3 (bits 1, 0) and CH4 (bits 3, 2) input selectors, 0 LINE, 1 the computer, 2 PHONO, and the AUX one (bits 5, 4), 0 LINE, 1 OFF, 2 PORTABLE; 3 is not made (INF: two contacts, three positions); there is no selector field for channels 1 and 2; 9: four 2-bit crossfader assigns, channels 1 to 4 (0 through, 1 side A, 2 side B); 10 bits 1, 0: 1 with MIC1 on; 10 bits 3, 2: 1 with MIC2 on; 11 bit 0: the feedback eliminator's switch | FW-M; FW-K; HOST |
| 11 bit 7 | the port state (`getPortState(int&)`) | the level of the net `ERP_WRITE` at the microcontroller's pin | FW-M; SM; HOST |
| 12 to 15 | the XPAD's state (`getXpadState()`) | 12 bits 7, 6: two touch flags; 12 bits 5 to 0 and 13: the chosen touch's value; 14, 15: the two touches' positions | FW-M; HOST |
| 16, 17 | keys, a bit each: the host turns a change into a key event | 16 from bit 7 to bit 0: USB2, USB1, LINK, rekordbox, MENU, INFO, TAG LIST, BROWSE; 17 from bit 7 to bit 0: DECK QUANTIZE, TIME MODE/AUTO CUE, LOAD 2, LOAD 1, SHORTCUT, TRACK FILTER, TAG TRACK, BACK. Three resistor ladders on this microcontroller's own converter (AN7, AN6, AN5), not the panel's: one key of a ladder at a time, a new key after 10 scans, a release after 39 | FW-K; HOST; TR (16 bits 0 and 3, 17 bits 4, 5 and 7) |
| 19 bit 0 | the selector pushed | a key flag, on the ladder of LOAD 2, SHORTCUT, TRACK FILTER, BACK and TAG TRACK: never together with one of them | FW-M; FW-K; HOST; TR |
| 20 to 21 | the selector's count, high byte first, around `8000`, one a detent | a counter of the microcontroller's own timer: the selector is wired to it, not to the panel's | FW-M; HOST; TR |
| 24 to 27 | the on-air state (`getOnairState()`): a byte a channel, 1 to 4, 0 or 1 | the rule below | FW-M; HOST; TR (24 validated, 25 a candidate) |
| 28 to 39 | the beat effects' state (`getBfxState()`) | 28: the beat effect on; 29: its type, 0 to 13: DELAY, ECHO, PING PONG, SPIRAL, REVERB, TRANS, FILTER, FLANGER, PHASER, PITCH, SLIP ROLL, ROLL, VINYL BRAKE, HELIX (HOST, the last step from its screen's pictures INF); 30: its channel, 0 to 10, `ff` for none: channels 1 to 4, the microphones, crossfader side A, side B, MASTER, AUX, MIC1, MIC2 (INF, by what the host tests for each); 31: quantize, 1 or 3 on, 3 available, by the host; 2 also occurs, neither on nor available; 32: the beats' index plus one; 33: tap on; 34: out of range; 35: a DSP word not at zero in each nibble, the high one the master level's, the low one the AUX level's (INF); 36 to 37: the BPM times ten; 38 to 39: the effect's parameter, signed | FW-K; FW-M; HOST |
| 40 to 41 | the DSP's version | read back from the DSP | FW-M; HOST |
| 42 to 43, 50 to 51 | | never written: zero | FW-M |
| 44 to 45, 46 to 47 | the panel microcontroller's version, the XPAD's | from the panel's frames | FW-M; HOST |
| 48 to 49 | the mixer microcontroller's own version | a constant | FW-M; HOST |
| 52 to 53 | the check | | FW |

The versions are 16 bits, high byte first; the host shows the two bytes as hexadecimal major
and minor. HOST.

**A channel's on-air flag** is 1 when all of these hold (FW-M): its first knob at the panel
(INF: trim) is above 2 of 255; the master level knob is above 22; its fader, read by the
microcontroller's own converter as 0 to 1,023, is 6 or more (5 with the fader curve's third
value); with byte 4 bit 0 set, not all three of its EQ knobs are below 3; and its crossfader
side passes (through: always; side A: unless the crossfader is above 1,019; side B: unless
below 4). Only the crossfader's term waits: a change must stand 250 ms. The flags are made
only while the mixer's tasks run. So bytes 24 and 25 are not "the fader off its bottom
stop" alone, as zlktr-xz's links spec has them.

## The traced stock starts against this

Two stock starts with nothing touched (TR: the archived deck project's
`docs/components/bench/reference/stock-start-links.json`, 2026-11-16 and 2026-11-17; about
110,000 replies each, every check passing, five distinct replies, the same five in both):

| Transfer | The reply | Against the firmware's reading |
|---|---|---|
| the first | zero but 31 = `02` and 48 to 49 = `01 16` | as read: byte 0 = `00`, only its own version set. Byte 31 is of the effects' state |
| the second on | 0 = `08`, 20 = `80`, 40 to 41 = `01 10`, 44 to 45 = `01 00`, 46 to 47 = `07 10` | as read: the idle flag from the second reply, the selector's count at `8000`, the DSP's, the panel's and the XPAD's versions |
| the fourth and fifth | the effects' state fills (29 to 39) | the effects' task runs: stock's frames carry the start-up flag from the first, more than 7 s after the supply came on |
| about the 254th | 25 and 26 become `01` | on-air flags appear a quarter of a second into running; INF: the crossfader term's 250 ms |
| all after | no change; byte 0 = `08` throughout | the idle flag never falls with nothing touched and no sound |

## Its states

| State | Is | Leaves on | |
|---|---|---|---|
| starting | 24 start-up steps in order, the SoC's link sixth. The DSP's: its reset (`DSP_xRST`) low 4 ms, high 4 ms, its image sent over a serial channel of its own, the whole step again from the reset until the load is good. A step that fails stops everything | all steps done | FW; SM |
| waiting | the link, the panel's link and the DSP's parameter exchange run. The mixer's, the effects' and the controls' tasks do not; the meter lights are held off | 7,000 ms of its own clock since its start | FW |
| armed | the same | an accepted frame with byte 0 bit 5 set | FW |
| running | the mixer's cycle (1 ms), the controls' and the effects' tasks; the meters shown. Bit 5 is not looked at again: clearing it does nothing | the standby request; test mode | FW |
| standby, asked | at once: six DSP parameters zeroed, the inputs no longer followed, the USB function shut down | 11 passes of the system task (about 11 ms) | FW |
| standby, prepared | a word of the DSP's block set; reply byte 0 bit 7 set | 71 more passes (about 71 ms) | FW |
| standby, done | the DSP held in reset (`DSP_xRST` low), its parameter exchange stopped; the panel told through its own frame | only a reset of the microcontroller. Nothing found releases the DSP's reset again | FW |
| test | the mixer's tasks stopped, the lights' table cleared, a test task running; reply bit 4 set, bit 3 held 0 | only a reset | FW-M |

Taking the standby request away before "done" stops the count and undoes nothing:
"prepared" stays set, and there is no way back to running. FW. So the standby request is
for a power-off only: the main supply's going and return is what resets the microcontroller
(the power controller holds its reset, [power-controller.md](power-controller.md)).

The converters: when the DSP answers alive, the microcontroller waits 10 ms and writes two
fixed tables over I2C, to two devices, each read back; again whenever the DSP's answer is
lost and comes back. Nothing else writes them: no frame field reaches a converter. It drives
no mute line and no converter's reset, in standby or ever. FW. The converters' reset
(`ADDA_xRST`) is an output of the DSP (SM, MAIN 15/15 and the audio board 6/12). One of the two
addresses, `9a`, with four registers written, is a PCM1690's by its data sheet, an alternative to the
AK4458 that the parts list does not have (DS; SM). That nothing answers there, that the other is the
AK4458, and that nothing here writes the AK4384, is INF.

The tick is 1 ms by FW-M's reading of the timer's divider; FW-F leaves it not determined.
It has not been measured on the unit, so every time above is the firmware's count of ticks.

Its timers (FW): 7,000 ms before running; 2 ms after a link error; 4 + 4 ms the DSP's reset;
10 ms before the converters' tables; standby 11 then 71 passes; 250 ms the crossfader's term
of on-air; the meters' peak held 2,000 ms, falling a segment every 40 ms; a clip light's
blink 1,000 ms (the last three FW-M).

### The source change

The mixer's task writes "no source" for the channel to the DSP, waits for the DSP to answer that the channel
is there, with no limit on the wait, waits 50 ms, and writes the new source. In the DSP each of the two is an even
fade of 440 samples, 10 ms, to zero, the switch, about 16 ms held silent, and the same fade up. DSP.
From the frame having gone out to the microcontroller, at the longest:

| | |
|---|---|
| the channel is silent | 20 ms |
| the whole change is done | 120 ms |
| one asked for the same channel while another is under way | 240 ms, worked out: it waits for the first |

Each channel has its own state and its own count, and the task goes round them all: two channels asked in one
frame change side by side. The effects do not lengthen it. No reply byte shows it. In the microcontroller's first 7 s a change is kept and
made when its tasks start. These are counts of the two programs' own ticks and samples, not measured. With source 1 a
computer on USB that plays is heard from that channel.

## What it controls

| | | |
|---|---|---|
| The DSP's reset | its pin `DSP_xRST` | FW; SM |
| The DSP's start and its parameters | the image over a serial channel; then a block of words to the DSP and words back (levels, its version, an alive word) over the 16-bit host port every cycle | FW; SM |
| The converters | I2C only, the two tables above | FW |
| The master attenuator | two pins, from byte 6 bits 5 and 4 | FW; SM |
| The booth attenuator | in the DSP, from byte 6 bits 7 and 6 | FW-M |
| The input selectors | pins `CH3_SEL`, `CH4_SEL`, `AUX_GAIN_SEL`, from the panel's switches. With a channel's selector at the computer its `CHx_SEL` follows the SoC's control tone (byte 4 bit 6 or 7); `AUX_GAIN_SEL` is the switch's alone | FW-M; FW-K; SM |
| The level meters | made here: the DSP returns levels, the mixer's task makes six 11-segment bars with a held peak, and the clip lights, and sends them to the panel microcontroller, which lights them | FW-M |
| The mixer section's lights and keys | the panel microcontroller's, over a link of 96-byte frames the mixer's microcontroller masters: lights, brightness, the test code and the standby request out; knobs, switches, keys, touches and versions in. The SoC does not see this link ([panel.md](panel.md)) | FW-M; SM |
| The faders | its own converter: the crossfader and the four channel faders. They reach the SoC only as the on-air flags | FW-M; SM |
| A mute | none | FW |

## For the emulator's model

State × input → next state, reply. `seen` is the last accepted frame's counter, none at
reset; `t` is the model's own time since its reset.

| State | Input | Next, and what the reply shows |
|---|---|---|
| any | reset | waiting; `seen` none; reply all zero but its own version (48 to 49); the line low |
| any | a transfer of 96 bytes whose check fails (zeros included) | no change of state; the line high for 2 ms, then low; the next reply is built anew, as on every pass |
| any but the first cycle | every reply | byte 0 bit 3 = 1 when not in test mode and nothing is on the meters or moved; the first reply after reset has it 0 |
| any | an accepted frame | bytes 0 to 7 taken. Counter equal to `seen`: bytes 10 to 91 ignored. Else: `seen` = counter, bytes 10 to 91 taken. The line high for the time of the work (tens of microseconds), then low |
| any | an accepted frame whose byte 0 bit 6 rose | as above, then the line high 2 ms; reply byte 0 bit 6 = 1 while the last accepted frame had it |
| waiting | `t` reaches 7,000 ms | armed |
| waiting | a frame with byte 0 bit 5 | waiting: the flag is kept, not acted on |
| armed | the last accepted frame has byte 0 bit 5 | running: on-air flags (24 to 27), effects' state, meters live |
| running | byte 0 bit 5 cleared | running |
| running | byte 6 bits 5, 4 = 0, 1, 2 | the master attenuator 0, -6, -12 dB; 3: as it was |
| waiting, armed, running | byte 0 bit 7 set | standby, asked |
| standby, asked | 11 ms with bit 7 still set | standby, prepared: reply byte 0 bit 7 = 1 (and bit 0 = 1 a cycle later), for good |
| standby, prepared | 71 ms more with bit 7 still set | standby, done: the DSP in reset: no sound |
| standby, asked or prepared | bit 7 cleared | the count starts again at the next request; nothing is undone |
| standby, done | anything but reset | standby, done; frames still answered |
| any but standby, done | byte 0 bit 4 rises | test: reply byte 0 bit 4 = 1, bit 3 = 0, byte 1 bits 2 to 0 the sent number; left by reset only |
| any | no frames | no change, for any length of time; the line stays low |
| any | the power controller's reset of the board (the main supply) | reset |

A model need not hold: the DSP's parameters' effect on sound, the player and beat records'
use, the XPAD's bytes.

## What follows for the driver and the program

| | Because |
|---|---|
| The program sets byte 0 bit 5 and keeps it set. Without it the mixer's tasks never start: no on-air flags, no meters, and the DSP's parameters stay as the start-up left them | the armed state. Whether zlktr-xz's recorded frame carries `20` in byte 0 is theirs to check against this |
| A frame's counter must move for its bytes 10 to 91 to count. The driver resends the last written frame unchanged, which the mixer takes as bytes 0 to 7 again: harmless | the counter. It answers the README's gap "whether those microcontrollers mind" for the mixer: it does not |
| Zeros before the first write are dropped and change nothing | the check |
| Never send byte 0 bit 7 but on the way to a power-off: the DSP is then in reset until the supply goes | standby, done |
| Never send byte 0 bit 4 | test mode is left by a reset only |
| The outputs' silence is not the mixer's to give: it has no mute | [power-controller.md](power-controller.md), the mute |
| To have a deck's link out of the sound, over a restart or while its line may move, set that channel's bit of byte 1 and wait 20 ms; clear it and wait 120 ms before counting on the sound, 240 ms if the first change may still be under way. It covers the data line, not the clocks the links share with the converters, and holds once the mixer's tasks run | [the source change](#the-source-change) |

## Where the sources disagree

| | One says | Another says |
|---|---|---|
| Reply byte 0 bit 3 | this spec until 2026-12-05: `08` "while it takes the host for present", dropped by one transfer of zeros, back about a second after the program's frames began (TR) | FW-M: an idle flag fed by the meters and the controls, with no path from the SoC's frames. On the unit, 2027-01-01: a meter's light holds the flag down for 2.000 s after a pulse at the DSP's input; it misses most single pulses (seen once for about eight made on purpose; no record was kept). So, no control moved, the end of a fall less 2.000 s is when a pulse was. Three warm starts of that day put one at 0.16 to 0.17 s, where the audio mux's probe is and the kernel made such a pulse ([audio spec](../../audio/spec/README.md#starting-and-stopping-against-stock)); the start of 2026-11-21 puts one there too. The two starts of 2026-12-05 put one at about 0.315 s, which is not explained; nor are three more of 2027-01-01 with the flag down in their second reply alone |
| Sent byte 1 bits 4, 3 | HOST, FW-F: port state | FW-M: read only in test mode, as a test code for the panel |
| Sent byte 10 bits 1, 0 | HOST: set by the host always | FW-M: the link flags of players 2 and 1, like bits 3 and 2 |
| Reply 4 to 7 | HOST: the last key | FW-M: no writer found |
| Reply 24, 25 | zlktr-xz's links spec: the fader off its bottom stop | FW-M: the on-air rule above, of which the fader is one term |
| The tick | FW-M: 1 ms, from the divider | FW-F: not determined |
| What the booth attenuator drives | FW-M: a DSP parameter | FW-F: not determined |

## Not known

| | Next step |
|---|---|
| What the DSP's parameter words each do; what the MIDI message setting (sent byte 5) changes | the effects code in the firmware; more of the mixer's tasks |
| Which play states the stock player sends, and whether its player records carry the unit's own decks | the host's sender of the players' status |
| The panel's legend for the beat effect's channel positions (reply 30), named here by what the host tests | a look at the unit's panel |
| That the I2C device beside the PCM1690's address is the AK4458, and how the AK4384 is set | the service manual's audio sheets |
| What the two calls and the DSP word of the standby sequence do | FW-F's list |
| The times in real time (the tick; the 11 and 71 passes); the mirrored bits; standby on the unit | a sitting. Standby is not to be tried without the owner's word: it ends in the DSP's reset |
| From a cold power-on on the unit: when the line first goes low, and the replies before the DSP is up | the first-transfers record (`mixer.first`) of a cold start |
