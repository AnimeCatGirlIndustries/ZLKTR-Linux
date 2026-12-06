# The jog microcontrollers' protocol

What a jog's microcontroller (the `jog-l` and `jog-r` nodes: one on each jog board, with the
wheel's encoder, its touch switch, the PLAY and CUE keys, four key lights, the ring light
and the round display) does with what the SoC sends it, and what it answers. This is the one
statement of it: the driver (`drivers/misc/mculink/`), the emulator's model and zlktr-xz's
program follow it and do not restate it.

**Which firmware.** The update holds two images for the jog board: one for the original
SH7269 board, one for an i.MX RT (Cortex-M7) board. The unit's saved stock environment
selects the RT one for both jogs, and its jogs report version 4.08, the RT image's (HOST;
TR; that the fitted chip is an RT is INF: no part has been looked at). Everything marked FW
below is the RT image's. The SH image has not been read: NK whether it behaves alike.

Where each statement comes from is marked:

| Mark | Evidence |
|---|---|
| FW | the RT jog firmware, read statically on 2026-12-05: [`../xz-vault/runs/xz-linux/20261205-jog-firmware-read/`](../../../../../xz-vault/runs/xz-linux/20261205-jog-firmware-read/) (its `README.md`; the routines' addresses are kept there). It builds on zlktr-xz's review of 2026-11-24 (branch `review/firmware-inventory-20261124`, `docs/components/deck/notes/controller-protocol-fields.md`; its evidence in `../xz-vault/runs/zlktr-jw/20261124-firmware-inventory/`) |
| HOST | the stock host program (1.26), read statically: the same run's `host/`; zlktr-xz's review; and `../xz-vault/vendor/pioneer-dj/xdj-xz/extracted/v1.26-review-20261124/jog-rx-analysis-20261125.md` for the reply |
| SM | the service manual, RRV4699, the jog boards' sheets (the SH board's: that the RT board keeps its nets is INF), in [`../xz-vault/manuals/pioneer-dj/xdj-xz/`](../../../../../xz-vault/manuals/pioneer-dj/xdj-xz/) |
| TR | a trace or a sitting, named where used. "the stock starts": xzii's `docs/components/bench/reference/stock-start-links.json` (two starts) and `../xz-vault/sittings/20261124-stock-cold-start/`; "the cue capture": `../xz-vault/sittings/20261118-jog-display-capture/` |
| INF | inferred; the reason is given |
| NK | not known |

Nothing was run on a jog: the readings are static. Offsets are this driver's wire order,
decimal, from 0; bit 0 is the least significant. A name in `code type` is the stock host
program's own symbol: the names to use for these fields. A "light" is one of the host's
`uif::LedDef` lights, by the host's name for it.

## The transfer

| | | |
|---|---|---|
| The far end | an SPI slave (mode 1) fed and drained by DMA, a 148-byte transfer armed each cycle | FW |
| Length | 148 bytes both ways; the reply is the first 24 | FW; TR |
| The check, both ways | CRC-16/X-25, high byte first; sent: over 0 to 143, at 144 and 145 (146 and 147 not looked at); reply: over 0 to 19, at 20 and 21. The stock host compares the reply's last four bytes as one word, so it needs 22 and 23 zero | FW; HOST |
| The ready line (low: ready) | driven low only once the transfer is armed; driven high by the transfer's end, at the 148th byte. No timer and no least period: it is high for the processing | FW |
| After its start | the link's task sleeps 6,000 of its ticks (INF: 1 ms each, 6 s) before it sets up the port: no ready and no reply until then. No time-out after that | FW; the tick INF |
| A frame whose check fails | nothing in it is used and no new reply is built: the old reply goes out again. A counter moves; the task sleeps 2 ticks and sets the port up afresh | FW |
| A transfer of fewer than 148 bytes | does not complete; the next transfer's bytes finish it out of step, the check fails, and the fresh set-up puts the link back in step | FW (INF from the DMA's length); TR (the cold start: after three 32-byte transfers) |
| No frames at all | nothing. Both tasks wait without limit, the line low. The lights and the display stay as the last frame left them. Whether the display's own code reacts to old data: NK | FW |
| The reply's lag | the link's task outranks the one that uses the frame, so it arms again with the old reply first: what frame N causes is answered in transfer N+2 | FW; TR (the stock starts) |
| The first exchanges | the first after the SoC starts clocking is out of step (the README: 7 bits). The first replies in step carry the version's two bytes reversed (`08 04`), then `04 08`: the reply buffer is filled once at the jog's start with the version low byte first, before any frame is used | TR (the stock starts: one reply out of step, two with `08 04`, then `04 08` for all the rest); FW |

## The frame the SoC sends

Built by the host's `ui::JogCpuCom::assemble()`: a header of 8 bytes, two records of 68, the
check.

### The header (0 to 7)

| Bytes | Field (host name) | Values | What the jog does with it | |
|---|---|---|---|---|
| 0 bit 7 | the standby request (`goStandbyMode()`); the host clears it when the reply shows bit 7 | | looked at first: backlight off, ring off, the four lights off, and the display's task deleted. Nothing makes it again: the display stays dark until the jog's reset. Reply 0 bit 7 = 1 for that frame | HOST; FW; the dark display INF from nothing recreating the task |
| 0 bit 6 | none: the host never sets it | | on a change from 0 to 1 in an accepted frame: the frame is used, then 2 ticks and the port set up afresh. Not a reset. Echoed in reply 0 bit 6 | FW |
| 0 bit 4 | test pattern on (`setTestPattern(bool, int)`) | | only without bit 7: a test pattern by byte 1's number. 4 is the calibration; 2 lights the ring and all four lights; 1, 3, 5 put them out. Reply 0 bit 4 = 1 | HOST; FW |
| 0 bit 2 | the screen saver (`setScreenSaver(bool)`) | | only without bits 7 and 4: the backlight at its saver level. Echoed in reply 0 bit 2 | HOST; FW |
| 0 bit 1 | the Jog light has a value: 1 when its value is not negative, or the light is not yet known to the host | 1 in stock's first five or six frames, then 0 | kept for the display; what it draws NK | HOST; FW; TR |
| 0 bit 0 | none: the host clears it | 0 | a display mode: 0 the normal one; what 1 draws NK. Echoed in reply 0 bit 0 | HOST; FW |
| 0 bits 5, 3 | none | 0 | not read | HOST; FW |
| 1 bit 7 | PC control is on for this deck (the host's `PcChController`) | 0 as stock runs alone | the display takes its records from the second record's place; a change clears all the display holds | HOST; FW |
| 1 bit 6 | the PC's application is certified (`PcController::isCertified()`) | | a flag for the display; its fall clears all the display holds | HOST; FW |
| 1 bit 5 | USB-B is connected (`PcChController::isUsbBConnected()`) | the `20` of some captures | a flag for the display; its fall resets what the second record set | HOST; FW; TR |
| 1 bit 4 | PC control's deck 3 or 4 | | the jog's deck number plus 2 | HOST (the meaning INF from the firmware); FW |
| 1 bit 3 | the calibration's save request (`setCalibration(bool, int, int)`) | | in the calibration test, on a rise: erases and writes the pair in the jog's flash. Echoed in reply 1 bit 3 | HOST; FW |
| 1 bits 2 to 0 | the test pattern's number (`setTestPattern`) | | as above; echoed in reply 1 | HOST; FW |
| 2 | the two calibration values, a nibble each (`setCalibration`) | 0 to 8 each | used only in the calibration test | HOST; FW |
| 3 | the Jog light's value, low 8 bits, never below 0 | 0 at rest | kept for the display with byte 0 bit 1; what it draws NK | HOST; FW |
| 4 bits 3 to 0 | the pads' and buttons' brightness less one (`getCurrentPadButtonBrightness_`) | 2 as captured | the four key lights' brightness: 2 or 3 full on, any other value half | HOST; FW |
| 4 bits 5, 4 | the display mode (`setJogDispMode()`, from `getJogDisplayMode_`) | 0 INFO, 1 SIMPLE, 2 ARTWORK | given to the display | HOST; FW; TR |
| 4 bits 7, 6 | none | 0 | not read | FW |
| 5 bits 7 to 4 | the display's brightness less one (`getCurrentJogLcdBrightness_`) | 2 as captured | the backlight's level, the nibble plus one, of five; set at every accepted frame while the display runs and the saver is off | HOST; FW |
| 5 bits 3 to 0 | the ring's brightness (`getCurrentJogRingBrightness_`) | 2, or 1, as captured | 0 off, 1 dim, 2 or more bright | HOST; FW |
| 6 bit 0 | the Play/Pause light | the half-second blink of a paused deck is the host's, toggling this bit | the PLAY light (the net `PLAY_L`) | HOST; FW; SM; TR |
| 6 bit 1 | the Cue light | | the CUE light (`CUE_L`) | HOST; FW; SM |
| 6 bit 2 | the LoopIn light | | the LOOP IN light (`LOOPIN_L`) | HOST; FW; SM |
| 6 bit 3 | the LoopOut light | | the LOOP OUT light (`LOOPOUT_L`) | HOST; FW; SM |
| 6 bits 7 to 4 | 1 with PC control on and a certified vendor of one kind, else 0 | 0 | kept for the display | HOST; FW |
| 7 bit 0 | the JogRing light | 1 once started | the ring is lit only with this 1 and byte 5's low nibble not 0 | HOST; FW |
| 7 bit 1 | the Vinyl light | | not read | HOST; FW |
| 7 bit 2 | slip mode is on (the engine's `isSlipModeOn`) | | not read | HOST; FW; TR (SLIP adds `04`) |
| 7 bit 7 | the host's "the jog display is an RT" flag (`joglcd_flg_rt_`, from the program's `-r` switch) | 1 for the whole run on this unit | the backlight's gate: 0 forces the backlight off. Before any frame the jog takes it as 1 | HOST; FW |
| 7 bits 6 to 3 | none | 0 | not read | HOST; FW |

The four lights of byte 6 are not applied in standby or in test patterns 1, 2, 3 and 5. FW.

The header at a stock start (TR, the stock starts): `02`, then `00` or `20`, `00 00 12 22
00 80` for the first five or six frames; then byte 0 = `00`, bytes 6 and 7 = `0c 83`. So at
rest with no track the LOOP IN and LOOP OUT lights are on, PLAY and CUE off, the ring on.

### The first record (8 to 75)

The host's `ui::JogLcdInfo`, filled by `selLocalInfo`.

| Bytes | Field | Values | What the jog does with it | |
|---|---|---|---|---|
| 8 bit 0 | the record is there | 1 in every frame | without it the record is passed over | HOST; FW |
| 9 bits 6 to 0 | its length | 64 | | HOST; FW |
| 9 bit 7 | the second path | 0 here | 1 would send it to the second record's reader | HOST; FW |
| 10 to 11 | the sequence, high byte first | one more each time a packet is taken from a queue; a frame with nothing new repeats the record whole, sequence and all | compared with the last for this place (the first always passes): equal, the record is not used again | HOST; FW; TR (nine frames in ten repeat) |
| 12 bits 7 to 4 | the deck | 1 left, 2 right | less one, it must be this board's number or its PC-control partner's (1 with 3, 2 with 4), else the record is dropped | HOST; FW |
| 13 | the kind | below | six kinds are known; any other is dropped | HOST; FW |
| 14 to 75 | the body | by kind | | |

The kinds, with the host's queue each comes from (`ui::JogCpuCom::JogGuiType`). Each frame
takes one packet from the first queue that has one, in this order, so the status goes before
everything and the waveform before the artwork. A new call for a kind empties its queue
first. HOST.

| Kind | Queue (host name) | Carries | Sent | |
|---|---|---|---|---|
| `21` | 0, `UiSetJogControllerDisplay` | the status ([below](#the-status-record-21)); no fragment fields | every pass of the host's UI task, about every 10 ms | HOST; FW; TR |
| `2d` | 1, `UiSetJogCuePoint` | the cue points' list: a reference time (4 bytes), a count, then entries of 5 bytes (a flag or index, a time) | only when its 58 bytes change | HOST; FW |
| `3f` | 2, `UiSetJogHotCuePoint` | the current hot cues: the track's whole time (4 bytes), then eight entries of 6 bytes (state 0, 1 or 2; a colour's index; a time) | only on a change | HOST; FW |
| `30` | 3, `UiSetJogMemoryHotCuePoint` | the memory's hot cues, in the same layout | only on a change | HOST; FW |
| `2c` | 4, `UiSetJogSummeryWave` | the waveform strip, in fragments | when the host has a new one | HOST; TR (xzii's bench) |
| `33` | 5, `UiSetJogArtwork` | the artwork, in fragments | when the host has a new one | HOST; TR |

For every kind but the status, 14 to 15 is the fragment's number from 1 and 16 to 17 the
count, both low byte first, and 18 to 75 are 58 bytes of data (HOST; FW; TR). The single
kinds (`2d`, `30`, `3f`) are refused with a number or a count above 1. A time of four bytes
is minutes, seconds, then milliseconds low byte first (FW). The host's clearing call
(`clrJogGuiData`) sends one fragment of zeros of a kind; for the strip, with a first data
byte of `80` (HOST). The strip's columns and the artwork's JPEG are as xzii's panel
protocol reference has them from captures; their builders in the host were not read again.

A `2d` whose count is above ten overruns the jog's own storage: the firmware reads on by the
count sent though ten fit. Never send one. FW.

### The second record (76 to 143)

Built in `assemble()` itself from lights, when no certified PC application is there.

| Bytes | Field (host name) | Values at rest | Read by the jog | |
|---|---|---|---|---|
| 76 bit 0 | the record is there | 1 | yes | HOST; FW |
| 77 | `c0`: the second path (bit 7), length 64 | `c0` | yes | HOST; FW |
| 78 to 79 | a counter, high byte first, one more at every frame built | | as the sequence: a frame with the same counter is not used again | HOST; FW; TR |
| 80 bits 7 to 4 | the deck (1 or 2; plus 2 for PC control's decks 3 and 4) | `10`, `20` | yes | HOST; FW |
| 82 bit 5 | the logo is on (`PcChController::isLogoOn()`) | 1 | yes | HOST; FW |
| 82 bit 0 | the Slip light | 0 | yes | HOST; FW; TR |
| 83 bit 0 | the Vinyl light | 1 | yes | HOST; FW |
| 84 bit 0 | the JogRing light | 1 | no | HOST; FW |
| 85 bit 7 | the Master light | 0 | yes | HOST; FW; TR (the cue capture: `80` on the sync master) |
| 85 bit 4 | the Sync light | 0 | yes | HOST; FW |
| 93, 94 | the Jog light's value, 7 bits a byte, low first | `7f 7f`: none | as an angle, used when under 360 | HOST; FW |
| 135, 136 | the CueMarker light's value, the same way | | the same | HOST; FW |
| the rest | none | zero | no | HOST; FW |

The jog draws these only in its PC-control view (header byte 1 bits 7 and 5 set): as stock
runs alone the record is sent, kept and not drawn (FW; the last INF). With a certified PC
application the host instead puts the PC's own display records in this place (byte 77 =
`40`) and sets header byte 1 bit 7, which makes the jog read them from here. HOST; FW.

The driver's `mculink.tx-fields` task has the counter at 78 to 79 for the driver to stamp.
By the firmware a frame whose counter stands still loses only the second record, which is
not drawn outside PC control; the first record goes by its own sequence. So the driver's
resending of an unchanged frame is harmless here too: it answers the README's gap for the
jogs.

### The status record (`21`)

Built by the host's `setControllerDisplayData`. "Read" says whether the RT firmware uses
the field at all.

| Bytes | Field (host source) | Values | Read | |
|---|---|---|---|---|
| 14 bit 0 | slip is on (`UiGetPlaySlipOn`), or a beat loop in one state | | yes; it opens 46 to 49 | HOST; FW |
| 14 bit 1 | paused (play state 3) | | yes | HOST; FW; TR |
| 14 bit 2 | standing at the cue (play state 2) | | yes | HOST; FW; TR |
| 14 bit 3 | always 1 | so `08` playing, `0a` paused, `0c` at the cue | yes | HOST; FW; TR |
| 15 bit 1 | on air: the mixer's on-air flag as a 500 ms blink when the utility's on-air display is on (`UiGetMixerOnAir`) | | yes | HOST; FW |
| 15 bit 2 | auto cue (`UiGetPlayAutoCue`) | set at rest | no | HOST; FW |
| 15 bit 3 | the time mode (`UiGetKeyTimeMode`): remaining | | yes | HOST; FW |
| 15 bit 4 | the jog is touched (`UiGetPlayJogTouched`) | | yes | HOST; FW |
| 16 bit 2 | master tempo (`UiGetPlayMasterTempo`) | | no | HOST; FW |
| 16 bits 6 to 4 | the tempo range (`UiGetPlayTempoRange`): 6, 10, 16, 100 become 1, 2, 3, 4 | | yes | HOST; FW |
| 17 bits 1, 0 | vinyl mode (`UiGetPlayModeVinyl`) | 1 | yes | HOST; FW |
| 17 bit 3 | slip is on | | yes | HOST; FW; TR |
| 17 bits 5, 4 | synced (`UiGetPlaySyncSlave`): 1, or 2 when by pitch bend | | yes, as not zero | HOST; FW |
| 17 bits 7, 6 | the master's colour mode: `01` not the master, `10`, `11` | | yes | HOST; FW; the rule for bit 6 NK |
| 18 | bits 1, 0: the cue countdown is running; bit 3: quantize on; bits 7 to 4: the quantize's beat value | | no | HOST; FW |
| 21 | bits 1, 2, 3, 6 always set (2: the cue is valid; 3: the loop is valid); bit 4: no tempo BPM; bit 5: the BPM is valid; bit 7: a track's device is chosen: the times are valid | `5e` with no track, `fe` with one | yes | HOST; FW; TR |
| 22 bits 6 to 0 | the beat loop's index, 1 to 22, 0 none; bit 7 set when none | `80` | bits 6 to 0 | HOST; FW; the order of the indexes NK |
| 23 to 26 | the time shown (`ComputeDispTime`): minutes in 7 bits, seconds, milliseconds low byte first | | yes | HOST; FW; TR |
| 27 to 30 | the track's whole time, the same form; `ff ff ff ff` none | | yes | HOST; FW; TR |
| 31 to 32 | the track's number (`Pub_Total_GetDispTrackNo`), low byte first | 1 | no | HOST; FW |
| 33, 34 bits 3 to 0 | the BPM's whole part, 12 bits, low byte first (`UiGetPlayBpm`) | | yes | HOST; FW; TR (`78 30`: 120.3) |
| 34 bits 7 to 4 | the BPM's tenths digit | | yes | HOST; FW; TR |
| 35 to 36 | the tempo's rate (`UiGetPlayTempoRate`), signed, low byte first | hundredths of a percent; the jog holds it to +/-10,000 | yes | HOST; FW; the unit INF from the limit |
| 37 to 39 | the loop's in time (`UiGetCurrentHotLoopINtime`), 23 bits of milliseconds, low byte first; 39 bit 7 set when no loop plays | | yes | HOST; FW; TR |
| 40 to 42 | the loop's out time, 24 bits | `ff ff ff` none | yes | HOST; FW; TR |
| 43 to 45 | the cue's time (`UiGetCurrentCueINtime`), 24 bits | `ff ff ff` none | yes | HOST; FW; TR |
| 46 to 49 | the slip time (`UiGetPlaySlipTime`): the place the track would be at, in the time form; zero when none | | only with 14 bit 0 | HOST; FW |
| 50, 51 | the BPM again in another form | `99 95` with no BPM: the form applied to "none" | no | HOST; FW |
| 55 to 56 | the cue countdown's value; `ff ff` none | | no | HOST; FW |
| 59, 60 | the track's original BPM in tenths, 12 bits, and its hundredths digit (`UiGetPlayOrgnalBpm`) | `99 59` with no BPM | no | HOST; FW; TR |
| 61, 63 to 66 | none: the host does not write them | zero | the firmware would read 61's high nibble and a second time at 63 to 66 | FW |
| 67 to 69 | the cue marker's place, 24 bits; `ff ff ff` none | | yes | HOST; FW |
| 70 | the cue marker's kind: 1 the current cue, 3 a hot cue; 2 NK | | yes | HOST; FW; TR |
| 71 | the cue marker's colour index | | yes | HOST; FW |
| 72 | the key's index (bits 5 to 0) and two bits of its table | | yes | HOST; FW; which table sets bit 7 NK |
| 73 | 13, always | `0d` | yes, as a value of 1 to 25 less 13 | HOST; FW |
| 19, 20, 52 to 54, 57, 58, 62, 74, 75 | none | zero | | HOST |

## The reply

Built once for each accepted frame, from the inputs as they then stand. The host reads it in
`ui::JogCpuCom::disassemble()` and acts on a field only when it changed.

| Bytes | Field (host name) | Filled from | |
|---|---|---|---|
| 0 bit 7 | standby prepared (the host then calls `notifyPreparedToStandby`) | set in the reply built from a frame with the standby request; clear in the next without it | FW; HOST |
| 0 bit 6 | none | the last accepted frame's byte 0 bit 6 | FW |
| 0 bit 4 | test pattern on (`getTestPattern(bool&, int&)`) | a test is running | FW; HOST |
| 0 bits 2, 0 | none: the host does not read them | echoes of the sent bits | FW; HOST |
| 1 bits 2 to 0 | the test pattern's number | the sent number | FW; HOST |
| 1 bit 3 | the calibration's flag (`getCalibration(bool&, int&, int&)`) | the save request as latched: not proof the flash was written | FW; HOST |
| 2 | the calibration's two values, a nibble each | the saved pair, from the jog's flash; 4 and 4 when what is saved is out of range. `54` left and `74` right on the unit | FW; HOST; TR |
| 3 | | never written: zero | FW |
| 4 | PLAY: the host takes the whole byte, not zero as down (its key `0x4101`) | bit 0 only: the key, down after 1.7 ms, up after 19.8 ms | FW; HOST; TR |
| 5 | CUE (key `0x4102`) | bit 0 only, the same way | FW; HOST |
| 6 | the direction: not zero is counting down, the sign of the speed | bit 0 only: 1 while the count falls | FW; HOST; TR (it agreed with the count's way at every step of one sitting) |
| 7 | JOG TOUCH (key `0x4306`) | bit 0 only: the sheet switch under the jog's top (the net `JOG_SW`), on after 7.6 ms, off after 2.3 ms | FW; HOST; SM |
| 8 to 9 | the wheel's place (the host's event `0x4305`): a count, high byte first, wrapping at 16 bits; 6,480 a turn by the host's `JOG_MAX_COUNT_` | the encoder's counter, halved | FW; HOST. The counts a turn are not in the firmware and not measured: ten marked turns should read 64,800 |
| 10 to 11 | the period, high byte first (`ui::JogSpeedGuesser`): ticks of 1.92 us that the last two counts took; `ffff` and 0 mean none | a timer capture, one period for each edge of one phase. A period of 27.8 ms or more, or 55.6 ms with no edge, gives `ffff`; the first edge after that only arms | FW; HOST; TR (2.0 counts a period, both decks) |
| 12 to 15 | the port state (`getPortState(int&)`), read only by the factory port test | 12 bit 0: a pin's level, its wiring NK; the rest never written | FW; HOST |
| 16 to 17 | the version, high byte first: `04 08` | a constant | FW; HOST; TR |
| 18 to 19 | | never written: zero | FW |
| 20 to 21 | the check | | FW |
| 22 to 23 | | zero | FW |

How the host turns the period into a speed (HOST): speed = 289.35 / period, negative when
byte 6 is not zero, where 1.0 is the record's own speed (a turn in 1.8 s); after 10 ms with
nothing new it lets the speed fall by the time gone, every 3 ms. The jog puts no time on a
reply.

One 190 us interrupt samples the encoder, scans the keys and drives the lights. The encoder
is plain quadrature with no filter. FW.

## Its states

| State | Is | Leaves on | |
|---|---|---|---|
| starting | the port not set up, the line high, no reply. A start-up helper holds the backlight at its fifth level for a time (its time base NK) | 6,000 ticks (INF: 6 s) | FW |
| running | each cycle: the newest reply taken, its check made, the transfer armed, the line low, a wait without limit. Lights and backlight follow each accepted frame; records are taken by their sequence | a frame with the standby request; a test pattern | FW |
| standby | the lights off, the display's task gone; reply 0 bit 7 = 1 while the request stands | the request taken away: the ring and the lights follow frames again, the display stays dark. Only the jog's reset brings the display back | FW; the dark display INF |
| test pattern | by its number; the calibration can write the jog's flash | the request taken away | FW |

So the standby request is for a power-off only, as the mixer's is ([mixer.md](mixer.md)).
The jog's reset is the power controller's ([power-controller.md](power-controller.md)): it
starts with the main supply. A warm reset or a kexec of the SoC does not reset it.

## What it controls

| | | |
|---|---|---|
| The display | its backlight (five levels and off, by header 5 and 7), what is drawn (the mode of header 4, the records) | FW |
| The ring light | off, dim or bright, by header 5 and 7 bit 0 | FW |
| Four key lights | PLAY, CUE, LOOP IN, LOOP OUT, by header 6; their brightness by header 4 | FW; SM |
| The wheel | the count, the direction and the period in the reply | FW |
| The touch, PLAY and CUE | in the reply | FW; SM |
| Its own flash | the calibration pair, written only by the calibration test's save request | FW |

## For the emulator's model

State × input → next state, reply. `t` is the model's time since its reset; `reply` is what
it holds to send.

| State | Input | Next, and the reply |
|---|---|---|
| any | reset | starting; `reply`: zero but byte 2 (the calibration pair) and 16 to 17 = `08 04`, with its check; the line high |
| starting | `t` reaches 6 s | running; the line low |
| starting | a transfer | not answered: the line is high, so the driver sends none |
| running | a transfer of 148 bytes, the check good | the line high for the processing, then low. This transfer and the next are answered with replies built before it; the one after with the reply built from it: 0 and 1 the echoes, 2 the pair, 4 PLAY, 5 CUE, 6 the direction, 7 the touch (each 0 or 1), 8 to 9 the count, 10 to 11 the period (`ffff` at rest), 16 to 17 = `04 08` |
| running | a transfer whose check fails (zeros included) | nothing used; the line high for 2 ms, then low; the same reply again |
| running | an accepted frame whose byte 0 bit 6 rose | used; then the line high 2 ms; reply 0 bit 6 = 1 while the last accepted frame had it |
| running | a record whose sequence equals the last of its place, or whose deck is not this jog's, or whose kind is not one of the six | the record is not used; the header still is |
| running | header 6 bits 0 to 3 | the PLAY, CUE, LOOP IN, LOOP OUT lights |
| running | header 5 low nibble and 7 bit 0 | the ring: lit when the nibble is not 0 and the bit is 1 |
| running | header 5 high nibble, 7 bit 7, 0 bit 2 | the backlight: off with 7 bit 7 clear; the saver's level with 0 bit 2; else the nibble plus one |
| running | header 0 bit 7 | standby: lights and backlight off; the display gone; reply 0 bit 7 = 1 |
| standby | a frame without bit 7 | the lights and ring follow again; the display stays dark; reply 0 bit 7 = 0 |
| running | header 0 bit 4 | the test pattern; reply 0 bit 4 = 1, reply 1 the number |
| any | no transfers | no change, for any length of time; the line stays low |
| any | the main supply going and coming | reset |

For the wheel a model gives: a 16-bit count that wraps, 6,480 a turn; the direction bit; and
a period in 1.92 us ticks for two counts, `ffff` when the last edge is 55.6 ms old.

## What follows for the driver and the program

| | Because |
|---|---|
| Header 6 is four lights, PLAY, CUE, LOOP IN and LOOP OUT, each the program's to light; header 7 bit 0 is the ring. zlktr-xz's `0c`, `0e` and `83` are those lights copied | the header |
| Header 7 bit 7 must be 1 for the backlight to be on | the header |
| Never send header 0 bit 7 but on the way to a power-off, nor bit 4, nor a calibration. The driver sends bit 7 at the kernel's power-off only, as the mixer's request: on the frame last written with its check stamped again, or `80` on zeros with its check; it waits for reply 0 bit 7, two transfers after the frame, at most 500 ms, before the power controller's last frame ([the README](README.md#behaviour), the kernel's power-off) | the states |
| Records of kinds `2d`, `30` and `3f` are lists with a layout, to be sent on a change; zeros of them clear the lists. `3f` is the current hot cues, not the track's length: its first four bytes are the whole time, which is why a length written there looked right | the kinds |
| The status's BPM is 12 bits and a tenths digit (33 to 34); 46 to 49 is the slip time; 31 the track's number; bytes the firmware never reads need not be sent | the status record |
| The reply's speed is the period with the direction, and the count is the place | the reply |
| After the jog's start nothing comes for about 6 s: a jog not ready then is not a fault. The driver's 500 ms "not answering" applies only to a frame that waits | the states |
| The driver's resending of an unchanged frame is harmless | the sequences |

## Where the sources disagree

| | One says | Another says |
|---|---|---|
| Header 6 bits 2, 3 | zlktr-xz's links spec: bit 2 "the jog's light", bit 3 "always 1" | HOST, FW, SM: the LOOP IN and LOOP OUT lights. The "blink while a track loads" of bit 2 is then the LOOP IN light's; which state of the player blinks it was not traced |
| Header 7 bit 7 | zlktr-xz's review: "gates the backlight" | both: the host sends its "RT display" flag there; the RT firmware uses it as the gate |
| Kind `3f` | zlktr-xz's jog display spec: the track's length; its review: a mismatch in the sender, do not take `3f` as sent with content | HOST: the current hot cues' builder sends `3f` with content, the memory's sends `30`; the two are crossed against their queues' names |
| Kinds `2d`, `30`, `3f` every round | zlktr-xz's program: rounds of four records | HOST, TR: on a change only; none in 45 s and 112 s of two captures |
| Kinds `2d`, `30`, `3f` after a track is loaded | the host reading above: on a change only | TR, the left jog's load capture (`../xz-vault/sittings/20261117-jog-display-capture/`, `jog-left-heat-01`; zlktr-xz's links line, 2026-12-05): from the load on, stock sends `2d`, `30`, `3f`, `21` in a repeating cycle, each with a new sequence number, all zeros, and still does 20 s later. The two captures with none are a deck with nothing loaded or at rest. Not reconciled: whether the host's "change" is raised every round while a track is loaded, or the reading missed a path. zlktr-xz's sender keeps its rounds until it is |
| Status byte 21 bit 4, "no tempo BPM" | the host reading: set when there is no tempo BPM | TR: set in every capture (`5e`, `de`, `fe`), a loaded track at 83 BPM included. The bit means something else or is set for another reason: not known. zlktr-xz keeps it set as captured |
| Status 34 | zlktr-xz's spec: the BPM's hundredths as two digits | HOST, FW, TR: the whole part's high bits and a tenths digit |
| Status 46 to 49 | xzii's reference, zlktr-xz's spec: a second playhead | HOST, FW: the slip time, used only with slip on |
| Status 15 bit 1 | zlktr-xz's spec: toggles about every quarter second | HOST: the on-air blink, 500 ms. The capture's rate was not measured again |
| Header 4's low nibble | HOST: the brightness less one, 0 to 15 | FW: only 2 and 3 are full, all else half |
| The jog's chip | xzii's hardware note: SH7269 (this spec's README now says the RT variant on this unit) | the unit is set for the RT image and reports its version |
| The wheel's counts a turn | zlktr-xz's first value, 7,000, from quarter turns by hand | HOST: 6,480; zlktr-xz's controls spec now has 6,480. Not measured |

## Not known

| | Next step |
|---|---|
| What the display draws for header 0 bits 0 and 1 with byte 3, header 6's high nibble, and each status flag | the display's generated code in the firmware's image, not traced |
| Which player state blinks the LoopIn light, and each light's blink period | the host's `Player::checkLedStat` |
| The cue marker's kind 2, status 17 bit 6, the key's tables, the loop indexes' order; the `2d` entries' flags | the rest of the host's builders |
| The firmware's tick (taken as 1 ms: the 6 s, the 2 ms); the start-up helper's time | a cold start's first-transfers record (`jog-l.first`): when the line first goes low |
| The counts a turn | ten marked turns at the unit |
| The RT board's wiring (the four lights' nets are the SH board's sheets'); reply 12 bit 0's pin | a look at the board |
| Whether anything in the host gives up when a jog never answers standby; what the stock driver's flag before each read means | the host's power manager; the vendor's driver source |
| The SH image | not read; only matters for a unit with SH boards |
| Standby and the display's return on the unit | not to be tried without the owner's word |
