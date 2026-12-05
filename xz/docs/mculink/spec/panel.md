# The panel microcontroller's protocol

What the panel microcontroller (the `panel` node: an M16C/64A on the UCOM board, PANELM in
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

Where each statement comes from is marked:

| Mark | Evidence |
|---|---|
| FW | the microcontroller's firmware, read statically on 2026-12-05: [`../xz-vault/runs/xz-linux/20261205-panel-firmware-read/`](../../../../../xz-vault/runs/xz-linux/20261205-panel-firmware-read/) (its `README.md`; the routines' addresses are kept there, with the listing) |
| HOST | the stock host program (1.26), read statically in the same run (its `host/` extracts) |
| SM | the service manual: RRV4699 UCOM 1/3 (PDF p. 38), MAIN (p. 13, 19), in [`../xz-vault/manuals/pioneer-dj/xdj-xz/`](../../../../../xz-vault/manuals/pioneer-dj/xdj-xz/) |
| TR | a trace or a sitting on the unit, named where used |
| INF | inferred; the reason is given |
| NK | not known |

Nothing was run: the reading is static. Offsets are this driver's wire order, decimal, from
0. A name in `code type` is the stock host program's own symbol.

## The transfer

| | | |
|---|---|---|
| The far end | a clock-synchronous serial port with the SoC's clock, most significant bit first, fed and drained by DMA; its lines reach it through a buffer the chip select (`PNL_xCS1`) enables | FW; SM |
| Length | 20 bytes both ways | FW; HOST; TR |
| The check, both ways | CRC-16/X-25 over 0 to 15, at 16 and 17, high byte first; 18 and 19 are sent as zero and not looked at when received | FW; HOST |
| Framing | by the chip select, which the firmware samples once in its scan cycle (about 120 us; INF from its clock registers, not measured). Seen low: the port is disarmed. Seen high three times: the port is armed again from the frame's start, with the reply's first byte loaded; a fourth: enabled. So a transfer cut short is thrown away at the next arming, and a byte count cannot slip into the next frame | FW |
| Two consequences of the sampling | the select must be low at a sample for the frame to be seen and the port re-armed after it; and the microcontroller needs about four cycles (about 0.5 ms) with the select high before it can take the next frame. The driver's 2 ms poll leaves that | INF |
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
xzii's bench, 245 writes; `../xz-vault/sittings/20261124-stock-cold-start/`).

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
two traced stock starts (TR: xzii's `docs/components/bench/reference/stock-start-links.json`:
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

A model that answers every transfer with one constant reply, as the emulator's polled model
does today with the test setting the reply, is right for a running system once the reply is
the stock one above; it is wrong for the transfers before the first accepted frame (zeros in
0 to 11) and for a host that sends other bytes in 0 to 11 (they come back).

## What follows for the driver and the program

| | Because |
|---|---|
| The program's one frame for this link (`a5` twelve times) is right and complete: the three blocks have no fields. They can be named `deck[0]`, `deck[1]`, `common` | the frame |
| Nothing is to be read from this link's replies: no control is on it. zlktr-xz's links spec's open question ("whether any control or state reaches it") is answered: none | the reply |
| The reply can serve as a check that the link is in step: bytes 0 to 11 are the bytes last sent | the echo |
| The lights and keys of the mixer section cannot be reached from the SoC through this link. What the SoC can do to them goes through the mixer's frame: the brightness, standby and test mode | [mixer.md](mixer.md) |
| The first replies after a cold start differ from the rest (zeros, then `a5`): two changes a reader sees, not a fault | the reply's lag |

## Where the sources disagree

| | One says | Another says |
|---|---|---|
| "Every reply seen at rest is the same" (zlktr-xz's links spec; xzii's bench: one distinct reply) | true at rest | FW, and TR (the two traced stock starts): the replies before the first accepted frame after a reset carry zeros in 0 to 11 |
| The inventory (zlktr-xz's `firmware-inventory.md`): PANELM, "mixer controls and LEDs" | so it is | but none of them on the SoC's link, which that note leaves open ("the exact division of work") |

## Not known

| | Next step |
|---|---|
| Whether the reply's word at 12 to 13 is shown anywhere as the panel's version | the reader of the host's static panel information |
| The stock driver's poll period and its select's timing against the 120 us sampling; the scan cycle's real length | the vendor's driver source in the vault; a scope |
| The chip's behaviour when its port is disabled part way through a byte (whether a slip can outlast a frame) | the M16C/64A manual; the unit's `realigned` counter on this link |
| The update's protocol on this port, and the loader's | the firmware, if an update is ever wanted |
| The link to the mixer's microcontroller frame by frame, and the XPAD's bytes | not the SoC's; the two firmwares |
