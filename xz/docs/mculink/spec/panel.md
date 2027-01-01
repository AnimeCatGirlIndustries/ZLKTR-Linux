# The panel microcontroller's protocol

What the panel microcontroller (the `panel-update` node: an M16C/64A on the UCOM board, PANELM in
the update, PNL on the schematic, the "Sub micon" in the stock host program) does with what
the SoC sends it, and what it answers. This is the one statement of it: the driver
(`drivers/misc/mculink/`), the emulator's model and zlktr-xz's program follow it and do not
restate it.

The short of it: this link carries nothing of the panel. The SoC sends three constant
blocks; the microcontroller sends them back with a constant word and one pin's level. The
mixer section's keys, knobs, encoders and lights, which this microcontroller scans and
drives, travel on its other link, to the mixer's microcontroller, which the SoC does not
see ([mixer.md](mixer.md)). The decks' keys and lights are the power controller's
([power-controller.md](power-controller.md)).

What this link is for is the microcontroller's firmware update: the schematic says of its
select "PNL_xCS1: For Update from i.MX" and of the other "PNL_xCS2: For Normal operation from
MIXER UCOM" (MAIN 1/15), and the block diagram labels the SoC's path to it "SPI/CS For only
update" (RRV4698, p. 18). Its firmware agrees: running, it echoes the SoC's frame and does
nothing else with it; its updater speaks on this port. So nothing on the deck needs a
transfer on it: the driver transfers once for each frame written to the node and never
otherwise, and the node is named for what the port is. Stock's driver polled it every 2 ms;
under that pacing it fails its check now and then, by its firmware's framing (the transfer,
below).

Where each statement comes from is marked:

| Mark | Evidence |
|---|---|
| FW | the microcontroller's firmware, read statically on 2026-12-05, by the kernel position |
| HOST | the stock host program (1.26), read statically in the same run (its `host/` extracts) |
| EX | executed: the firmware run in a harness on 2026-12-06, by the kernel position ([the run](#the-firmware-executed-2026-12-06)) |
| SM | the service manual: RRV4699 UCOM 1/3 (PDF p. 38), MAIN (p. 13, 19), and RRV4698's block diagram (p. 18) |
| TR | a trace or a sitting on the unit, named where used |
| INF | inferred; the reason is given |
| NK | not known |

The reading is static but where marked EX. Offsets are this driver's wire order, decimal, from
0. A name in `code type` is the stock host program's own symbol.

## The transfer

| | | |
|---|---|---|
| The far end | a clock-synchronous serial port with the SoC's clock, most significant bit first, fed and drained by DMA; its lines reach it through a buffer the chip select (`PNL_xCS1`) enables | FW; SM |
| Length | 20 bytes both ways | FW; HOST; TR |
| The check, both ways | CRC-16/X-25 over 0 to 15, at 16 and 17, high byte first; 18 and 19 are sent as zero and not looked at when received | FW; HOST |
| Framing | by the chip select, which the firmware reads once in each pass of its scan tick, in the pass's third step. The tick is a timer whose count each step loads at its handler's entry (10, 100 and 10 us), so readings are at least 120 us apart, and later whenever the tick's work runs past its step (its keys, encoder and light chains): 123 to 144 us apart in the harness, 125.5 to 131 us nearly always, the long ones with the lights changing. The tick's interrupt is above the frames' (of this link and of the mixer's), so neither delays a reading. Read low: the flags of armed and enabled cleared, the port itself left as it is. Read high, the third time after a low one: the port armed again from the frame's start (turned off, its transfers set for 20 bytes each way, the reply's first byte loaded); the fourth: enabled, unless the last frame is still being handled. The frame's end checks the frame and builds the reply, and neither arms nor turns off the port: only a reading that sees the select low, and three high after it, do. So a transfer cut short is thrown away at the next arming, and a byte count cannot slip into the next frame | FW; EX |
| What the select must do | (a) be low across at least one reading. A low that no reading sees leaves the port enabled from the frame before with nothing loaded: the next transfer is answered with zeros and its frame is not taken, and only its own low, seen, brings the port back. A 20-byte frame at 1.5 MHz is 107 us, shorter than any interval: in the harness, with 2 ms between frames, a low of 117 us was missed by 5 to 9 % of them, 127 us by 0 to 0.9 %, 132 us and more by none (137 us and more with the lights changing). (b) be high for four readings before the next frame: in the harness none failed with 0.7 ms or more from the select's going high, half at 0.45 ms; stock's trace has the same edge 100 to 200 us later, with failures up to 1 ms (its inputs, which the harness does not model, stretch the tick further). The driver holds the select low 150 us after the frame (at least 257 us in all: the tree's `spi-cs-hold-delay-ns`) and begins the next transfer no sooner than 2 ms after the last one ended. The power controller frames the same way, but its 116-byte frame (620 us) always spans a reading, so only (b) touches it | FW; EX; TR |
| What stock saw | its cold-start trace: 134 replies of zeros in 45,035 transfers to this port. Against the gap since the transfer before: under 0.4 ms 86 %, 0.4 to 0.5 ms 63 %, 0.5 to 0.6 ms 32 %, 0.6 to 0.8 ms 0.8 %, 0.8 to 1.0 ms 1 in 7,949, 1 to 2 ms none, over 2 ms 4 in 10,696 (each after a stretch in which stock itself ran late: (a)). On the unit under our 2 ms poll (the select's low a little over 107 us, as the kernel's path makes it): 36 in 1.56 million transfers, 2026-12-06, the release from its flash with the program's lights running, none in the first 16,384 after binding (before the program) | TR; EX |
| A frame whose check fails | nothing: not used, not counted, no flag. The reply keeps what it had. A frame of zeros is such a frame | FW |
| No frames at all | nothing: no time-out, no counter, no state tied to the SoC's frames | FW |
| The reply's lag | a reply is built after an accepted frame and goes out in the next transfer | FW |
| Whether a bit slip can last | the README's realignment rule was written for this link and the power controller's from slips seen on the unit (the panel: 3 bits). The firmware re-arms the port at each select-high, which should clear one; whether disabling the port clears a byte part shifted is the chip's behaviour | TR; FW; NK |

## The frame the SoC sends

Built by the host's `ui::panel_protocol::SubMiconTx`: `clearDataFormat` zeroes the frame,
`formatDeck` writes a block for each deck and `formatCommon` one more. All three ignore the
lights' state they are handed. Nothing else in the host writes this frame: no special mode,
no test mode, no mute, no standby changes it. HOST.

| Bytes | Field (host name) | Values | What the microcontroller does with it | |
|---|---|---|---|---|
| 0 to 3 | the deck block, deck 1 (`formatDeck`) | `a5 a5 a5 a5`, always | copied to reply 0 to 3 | HOST; FW |
| 4 to 7 | the deck block, deck 2 (`formatDeck`) | `a5 a5 a5 a5`, always | copied to reply 4 to 7 | HOST; FW |
| 8 to 11 | the common block (`formatCommon`) | `a5 a5 a5 a5`, always | copied to reply 8 to 11 | HOST; FW |
| 12 to 15 | none | zero, never written | under the check; not read | HOST; FW |
| 16 to 17 | the check (`getCrcAdress`, `calulateCheckCrc`) | `b0 4a` for the frame above | | HOST; FW; TR |
| 18 to 19 | none | zero | not read | HOST; FW |

The microcontroller does not look for `a5`, and has no mode byte, no light data and no
entry to its update in this frame: bytes 0 to 11 are copied and that is all. FW.

The stock host builds the frame every 20 units of its timer (INF: milliseconds) with the
power controller's, and hands it to its driver, which polls by itself. HOST. On the unit its
writes are about 97 ms apart and the frame is the same from the first to the last (TR:
the archived deck project's bench, 245 writes; stock's cold start, 2026-11-24).

## The reply

| Bytes | Field (host name) | Filled from | |
|---|---|---|---|
| 0 to 3 | deck data, deck 1 (`checkDeckData`) | bytes 0 to 3 of the last accepted frame; zero until the first one | FW; HOST |
| 4 to 7 | deck data, deck 2 (`checkDeckData`) | bytes 4 to 7 of it | FW; HOST |
| 8 to 11 | other data (`checkOtherData`) | bytes 8 to 11 of it | FW; HOST |
| 12 to 13 | none. The host keeps it once, from the first good reply, in its static panel information | a constant: `01 00` | FW; HOST. INF: the microcontroller's version, 1.00: the mixer's reply reports the panel's version as 1.00 too ([mixer.md](mixer.md), 44 to 45) |
| 14 bit 0 | none. Read only by the host's factory port test | the level of the net `ERP_PNL_WRITE`, the power controller's line into this microcontroller; taken when an accepted frame arrives. 0 as stock runs | FW; SM; HOST |
| 14 bits 7 to 1, 15 | none | zero | FW |
| 16 to 17 | the check | | FW |
| 18 to 19 | | zero | FW |

So the three replies there are, whole, with their checks. The first two are both in the
two traced stock starts (TR: the archived deck project's `docs/components/bench/reference/stock-start-links.json`:
the first for the first 20 transfers, the second for all the rest, no other); the third has
not been seen:

| When | Reply |
|---|---|
| after its reset, before an accepted frame | twelve `00`, `01 00 00 00`, `b3 12`, `00 00` |
| as stock runs | twelve `a5`, `01 00 00 00`, `ac f1`, `00 00` |
| with `ERP_PNL_WRITE` high | twelve `a5`, `01 00 01 00`, `b5 29`, `00 00` |

What the host does with a reply (HOST): one that equals the one before is dropped before it
is looked at. A bad check: nothing, no count, no event. A good one: each block that reads
`a5 a5 a5 a5` sets a bit that only the factory port test reads (`portTestPnlSpi`: all three
within a second). The host's start mode (test mode and the like) comes from the power
controller's first reply, never from this one: `SubRxDataCheck::detectStartMode` answers
nothing. No key, encoder or knob is made from this link.

## Its states

As far as the SoC's link goes.

| State | Is | Leaves on | |
|---|---|---|---|
| its loader | at reset the loader looks at four bytes of its data flash; all zero, it stays in the loader, which answers on the same port with 20 bytes whose check covers only the first four: a reply this driver drops. The update's image leaves those bytes erased | the bytes not all zero: the application | FW, read lightly |
| update | at the application's start, `ERP_PNL_WRITE` high: straight to the updater. The port then carries another protocol (a first byte `f1` to `fa` names a command, with a hand-shake on the lines `PNL_CONT` and `PNL_REQ`). Entered by that line only, never by a frame | a reset | FW; the update's protocol not read |
| running | the reply as above; the port armed whenever the select is high. Nothing has to be sent first | a reset | FW |

There is no standby state on this link and no counter or sequence field. The microcontroller
has a standby and test modes of its own, set by the mixer microcontroller's frames. FW.

The lines beside the port (SM; FW): `PNL_REQ`, an output to the SoC, is held low as stock
runs; it is not a "data ready" line. In a test mode set through the mixer's link it follows
`PNL_CONT` or is driven high: the factory port test's. `PNL_CONT`, an input from the SoC,
is read in that test mode and in the update. So the README's "the driver does not use them;
neither moves on the unit" stands, and `CONT` needs no driving.

The microcontroller's reset is the power controller's
([power-controller.md](power-controller.md)): it starts with the main supply.

## What it controls

None of it through the SoC's link. FW; SM.

| | |
|---|---|
| The mixer section's keys | a scanned grid and four single keys |
| The mixer section's knobs | analogue inputs through selectors: the channels' knobs, the SOUND COLOR FX knobs, the AUX level |
| An encoder | on a timer's two inputs (the nets `TIME_A`, `TIME_B`) |
| The mixer section's lights | two shifted chains and single lines: the channels' CUE, the master CUE, the microphones', the meters' segments as the mixer's microcontroller sends them |
| The XPAD | a link of its own, 4 bytes each way, this microcontroller the master |
| The link to the mixer's microcontroller | 96-byte frames, the mixer's the master (`PNL_xCS2`): where all of the above travels |

## The firmware, executed (2026-12-06)

Run by the xz-linux session investigating the links' errors for the kernel position, on the
PANELM image of the stock update 1.26. Each instruction's p-code came from Ghidra 12.2's
M16C/60 module, run by the interpreter written for the power controller's firmware on
2026-12-05, with its corrections to the module (PUSHM and POPM done natively; the carry of
CMP, SUB and NEG unsigned; SBB's borrow; DEC leaving C and O). Each run starts at the boot
block's reset code, with RAM zero and the data flash erased (so the boot block goes to the
application), and runs 20 s of firmware time with about 10,000 transfers from the SoC.

| What the model has | |
|---|---|
| Interrupts | timer A0 (the scan tick), the A/D, DMA1 (this link's frame), DMA3 (the mixer link's frame), each at the level its control register holds |
| The SoC's link | the select (P5_7) low at a transfer's start, the first clock 5 us later, 20 bytes over 106.7 us, the select high some hold after the last; the frame taken if DMA1 and the UART's transmit and receive are on at the first clock, else counted by cause from the firmware's own flags. Paced as the driver was: every 2 ms from a start, at least 1 ms after the select went high; stock's frame |
| The mixer's link | when a run has it: a frame every 4 ms (or 1 ms), 24 random light bytes and their check, taken as the firmware arms it |
| The light chains | a byte written to SI/O3 or SI/O4 sets its request bit 8 us later (1 MHz) |
| Shortcuts | the XPAD's UART answers ready and zeros, and its ready line is low; the key grid's, the encoder's and the watchdog's inputs are static |
| Time per instruction | 125 to 300 ns inside a handler, bracketed (the M16C at 24 MHz takes about 4 to 6 cycles an instruction on this code); 2 us outside, the main loop's fast-forward |

| Conditions | Interval between two readings of the select: least, mean, most (us) |
|---|---|
| lights still, at 125, 167, 200, 250 ns | 123.0, 127.0, 129.1; 124.0, 127.3, 130.9; 124.4, 128.8, 132.8; 125.5, 129.7, 136.8 |
| the mixer's random lights every 4 ms, at 167, 200, 250 ns | 123.7, 127.1, 135.4; 124.4, 128.5, 138.8; 125.5, 129.6, 144.0 |
| every 1 ms with the knobs moving, at 200, 250 ns | 124.6, 128.6, 133.6; 125.5, 130.0, 137.5 |
| the same at 300 ns, the processor saturated and handlers piling up | 86.1, 130.9, 149.3 |

At 250 ns with the lights changing, readings in 1 us steps (count of 154,329): 125: 1,546;
126: 6,831; 127: 16,960; 128: 42,245; 129: 31,213; 130: 26,376; 131: 12,963; 132: 1,540;
133: 5,049; 134: 4,368; 135: 3,382; 136: 1,308; 137: 186; 138: 70; 139: 38; 142: 198; 143: 55;
144: 1. xz-emu's model draws its intervals from this table.

| The select low for | Transfers answered with zeros, of about 10,000 every 2 ms |
|---|---|
| 116.7 us (a 5 us hold) | 4.9 to 9.3 % in every model, all of them (a): the low not read |
| 126.7 us | none at 125 and 167 ns; 0.23 % at 200 ns, 0.91 % at 250 ns |
| 131.7 us and more | none, the lights still |
| 136.7 us | none with the lights changing, at 167 to 300 ns |

With the select low 136.7 us and the lights changing (200 ns), against the gap from the select
going high to the next transfer, all (b), the port not yet enabled: 350 us 100 %; 400 us
89 %; 450 us 51 %; 500 us 14 %; 550 us 0.02 %; 600 us 0.01 %; 700 us to 1 ms none.

The stock cold-start trace (2026-11-24, every transfer of 112 s) read for this link: 45,035
transfers, 20 bytes but the first 16 (32 bytes); 134 replies of zeros, none otherwise failing
its check. The gap curve is the "What stock saw" row above. The four over 2 ms came at gaps of 2.9 to
7.9 ms, where stock's own 2 ms timer had run late, each transfer itself slow (223 to 491 us).

The unit, 2026-12-06, the release from its flash (image 56c02eb51be9, the program running,
3,193 s up): 36 replies failing their check in 1,564,734 transfers to this port, none on the
power controller's 1,564,726. After the written kind (key 5def0f99, its flash, the program
running): no transfer to this port while the program ran, 2 for 2 frames written, no failed
check on any link (read by the kernel position).

## For the emulator's model

State × input → next state, reply. `echo` is twelve bytes, zero at reset; `write` is the
level of `ERP_PNL_WRITE`, 0 unless a test sets it.

| State | Input | Next, and the reply |
|---|---|---|
| any | reset | running; `echo` zero; the reply: `echo`, `01 00`, `00`, `00`, its check, `00 00` |
| running | a 20-byte transfer whose check (0 to 15) passes | `echo` = its bytes 0 to 11; byte 14 = `write`; this transfer is answered with the reply as it stood before; the next with the new one |
| running | a transfer whose check fails (zeros included) | no change; answered with the reply as it stands |
| running | a transfer of fewer than 20 bytes | no change; the next transfer starts a frame afresh |
| running | no transfers | no change, for any length of time |
| any | the main supply going and coming | reset |

Whether a transfer is a frame at all is the port's, by the framing above: a select whose low
no reading saw leaves the next transfer answered with zeros and not taken; a transfer begun
before the fourth high reading likewise. xz-emu models it from `v20261205-17` (`-18` with the 1 us table) (the readings at
the intervals the harness measured, its counters `unseen` and `missed` on `/machine/mcu-panel`),
and the kernel's case `link.panel-armed` asks both for 0 over 100 written frames.

## What follows for the driver and the program

| | Because |
|---|---|
| The deck's program has no reason to open this node: nothing on the deck needs a transfer on it. zlktr-xz agreed (2026-12-06, its integration session and its links line): its program stops opening it and drops the panel step of its start | what the link is for |
| The driver transfers once for each frame written and never otherwise (the README's written kind), with the select held long enough for a reading and the next transfer four readings' worth after; the node is `panel-update` | the transfer |
| Stock's frame (`a5` twelve times) is right and complete for a tool that writes one: the three blocks have no fields (`deck[0]`, `deck[1]`, `common`) | the frame |
| Nothing is to be read from this link's replies: no control is on it | the reply |
| The reply can serve as a check that a write was taken and the link is in step: bytes 0 to 11 are the bytes last taken, in the reply after | the echo |
| The lights and keys of the mixer section cannot be reached from the SoC through this link. What the SoC can do to them goes through the mixer's frame: the brightness, standby and test mode | [mixer.md](mixer.md) |
| The first replies after a cold start differ from the rest (zeros, then `a5`): two changes a reader sees, not a fault | the reply's lag |

## Where the sources disagree

| | One says | Another says |
|---|---|---|
| "Every reply seen at rest is the same" (zlktr-xz's links spec; the archived deck project's bench: one distinct reply) | true at rest | FW, and TR (the two traced stock starts): the replies before the first accepted frame after a reset carry zeros in 0 to 11 |
| The inventory (zlktr-xz's firmware review of 2026-11-24, in the private evidence): PANELM, "mixer controls and LEDs" | so it is | but none of them on the SoC's link, which that note leaves open ("the exact division of work") |

## Not known

| | Next step |
|---|---|
| Whether the reply's word at 12 to 13 is shown anywhere as the panel's version | the reader of the host's static panel information |
| The tick's longest interval on the chip itself: the harness does not model the key grid's, the encoder's or the XPAD's inputs, and stock's trace says the chip stretches further at times. The driver's margins (a select low of 257 us, 2 ms before the next transfer) are set above both | the unit's `bad-check` on this node under the written pacing; a scope on `PNL_xCS1` |
| The chip's behaviour when its port is disabled part way through a byte (whether a slip can outlast a frame) | the M16C/64A manual; the unit's `realigned` counter on this link |
| The update's protocol on this port, and the loader's | the firmware, if an update is ever wanted |
| The link to the mixer's microcontroller frame by frame, and the XPAD's bytes | not the SoC's; the two firmwares |
