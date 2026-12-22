# The SSIs, the audio mux and SDMA as the kernel uses them: a model's contract

For the emulator project (xz-emu), which built the model from it (its machine has the model
since its `3f6dbb1`). With it the deck's real sound card runs in the emulator: the card's
refusals, capture, and a link whose clock stops ([clock-stopped.md](clock-stopped.md)) are
checked there ([spec](../spec/README.md#how-it-is-checked)). Task: `audio.ssi-model`, done.
This note is what the three drivers of this tree read, write and wait for, as the
deck's tree configures them; nothing a driver does not use is asked for.

Each statement is one of: **source** (read in this tree, the file and line given; lines are of
`xdj-xz/7.3` at the kernel of key `a897c633fe69`, whose sound and DMA code later keys have not
changed), **unit** (read on the unit on that key, 2026-11-20), **inferred** (follows from the
source but is not written there), **not known** (neither; listed at the end).

## The blocks

| Block | Address | Interrupt | Driver | Clocks it names |
|---|---|---|---|---|
| SSI1 | `0x02028000` | SPI 46, level high | `sound/soc/fsl/fsl_ssi.c` (`fsl,imx51-ssi` data) | `ipg`, `baud`: one gate, CCGR5 bit 18 |
| SSI2 | `0x0202c000` | SPI 47, level high | the same | CCGR5 bit 20 |
| Audio mux | `0x021d8000` | none | `sound/soc/fsl/imx-audmux.c` (`fsl,imx31-audmux` data) | none named in the SoC's include |
| SDMA | `0x020ec000` | SPI 2, level high | `drivers/dma/imx-sdma.c` (`fsl,imx6q-sdma` data) | `ipg`, `ahb` |

DMA requests (SDMA events), from the SoC's include (`imx6qdl.dtsi:446-448, 462-464`): SSI1
receive 37, SSI1 transmit 38, SSI2 receive 41, SSI2 transmit 42; peripheral type 1, which is
the shared-bus SSI (`IMX_DMATYPE_SSI_SP`, `include/linux/dma/imx-dma.h:17-18`); priority 0.

The deck's use: `S24_LE`, two channels, 44,100 Hz; playback on both SSIs, capture on SSI2,
possibly both directions of SSI2 at once. The SSI is clock consumer on bit and frame clock;
no rate is written to any register (source: `fsl_ssi.c:817-830` skipped).

## The audio mux

All of it (source: `imx-audmux.c:196-216, 220-276`).

| Register | Offset | The driver |
|---|---|---|
| `PTCR(n)`, port n from 0 | `8n` | written once at probe from the tree's `fsl,port-config`, never read except by its debugfs files (`imx-audmux.c:64-71`) |
| `PDCR(n)` | `8n + 4` | the same |

Writes at probe, a `PTCR` then a `PDCR` for each of the tree's four ports, in the tree's order:

| Port | `PTCR` | `PDCR` | Says |
|---|---|---|---|
| 0 (SSI1) | `0x94800800` | `0x4000` | frame and bit clock taken from port 2 (AUD3), data received from port 2, synchronous |
| 2 (AUD3) | `0x00000800` | `0x0000` | clocks are inputs at the pads; data received from port 0 |
| 1 (SSI2) | `0xa5000800` | `0x8000` | clocks and data from port 4 (AUD5) |
| 4 (AUD5) | `0x00000800` | `0x2000` | clocks are inputs; data received from port 1 |

Unit: those eight read back as written; the ports the tree does not name read `PTCR`
`0x00000800` with `PDCR` `0x4000` (port 3), `0x0000` (port 5) and `0xc000` (port 6).

What the model does with them: plain storage, and the route. SSI1 is clocked and fed by the far
end's deck 1 link only while port 0 points at port 2 as above; SSI2 by the deck 2 link only
while port 1 points at port 4. A port pointed elsewhere gives that SSI no clock and no data
(inferred; it is how a stopped clock is to be produced on the unit, by one register write).

## The SSI

### The register cache

`fsl_ssi` reaches its registers through a regmap with a flat cache
(`fsl_ssi.c:185-197`). That decides what a model is ever asked:

| Kind | Registers | The model sees |
|---|---|---|
| Cached | `SCR` 0x10, `SIER` 0x18, `STCR` 0x1c, `SRCR` 0x20, `STCCR` 0x24, `SRCCR` 0x28, `STR` 0x30, `STMSK` 0x48, `SRMSK` 0x4c | **one read each at probe**, in that order (source: the regmap's cache fill, `drivers/base/regmap/regcache.c:86-113`), and never again. Every later write is the value read then, with the driver's bits changed; a write that would not change the cached value is not made |
| Volatile | `STX0` 0x00, `SRX0` 0x08, `SISR` 0x14, `SFCSR` 0x2c, `SOR` 0x34 (and the AC97 ones, unused) | every access reaches hardware (`fsl_ssi.c:137-156`) |
| Never touched here | `STX1`, `SRX1`, `SACNT` and the AC97 registers | nothing (single FIFO: the SoC's `dmas` type is 1, not the two-FIFO type, `fsl_ssi.c:1470-1475`) |

Each access is wrapped in the `ipg` clock's enable and disable, and outside an open stream
the gate is off between accesses (source: `drivers/base/regmap/regmap-mmio.c:151-168`): the
model keeps its registers whatever the gate does.

So the values at probe matter: they are carried for ever in the bits the driver does not own.

| Register | At probe on the unit (inferred from the values read with streams running, below) | Source's reset value |
|---|---|---|
| `SCR` | no bit set that the driver does not set | not stated |
| `SIER` | `0x3002` at least (transmit data-register-empty enables and the second FIFO's empty enable, which no code sets); bit 0 not known | not stated |
| `STCR`, `SRCR` | nothing outside the driver's bits | not stated |
| `STCCR`, `SRCCR` | `0x00040000` (the divide-by-two bit, never written by a clock consumer) | not stated |
| `STMSK`, `SRMSK` | 0 | not stated |

A model that answers the probe's nine reads with `SCR` 0, `SIER` `0x3003`, `STCR` and `SRCR`
`0x200`, `STCCR` and `SRCCR` `0x40000`, `STR` 0, `STMSK` and `SRMSK` 0 gives the unit's values
in every state below. Whether those are the part's reset values or what a loader left is not
known; the driver works the same with zeros.

### Registers

| Register | Written | Read from hardware | Bits the hardware changes by itself |
|---|---|---|---|
| `STX0` 0x00 | by SDMA only: the transmit channel's peripheral address (`fsl_ssi.c:1375`) | never | each 32-bit write puts one word in transmit FIFO 0 |
| `SRX0` 0x08 | never | by SDMA only (`fsl_ssi.c:1376`) | each 32-bit read takes one word from receive FIFO 0. Unit: the sample is in bits 23 to 0 and bits 31 to 24 read zero (704,512 captured words) |
| `SCR` 0x10 | set_fmt, hw_params, start, stop (sequences below) | once at probe | none: it must stay as written, also while `SSIEN` is 0 |
| `SISR` 0x14 | by the interrupt handler only: the overrun and underrun bits it read (`& 0xf00`), written back as ones (`fsl_ssi.c:381-386`) | by the interrupt handler only | status flags. The driver needs none of them |
| `SIER` 0x18 | start and stop | once at probe | none |
| `STCR` 0x1c, `SRCR` 0x20 | set_fmt, start, stop | once at probe | none |
| `STCCR` 0x24, `SRCCR` 0x28 | set_fmt, hw_params | once at probe | none |
| `SFCSR` 0x2c | once at probe: `0x00880088`, the four watermarks at 8 (`fsl_ssi.c:1292-1294`) | at every playback start, up to 100 times with no pause (`fsl_ssi.c:449-467`) | **bits 11 to 8, the count of words in transmit FIFO 0, and bits 15 to 12, receive FIFO 0's: live.** The watermarks stay as written across everything |
| `SOR` 0x34 | at every start, first of all, and at every stop, last of all: read, then written with bit 4 (transmit) or bit 5 (receive) set, unless the read already had it (`fsl_ssi.c:411-412, 564-565`) | the same | **the clear bits read back 0**: unit, `SOR` reads `0x00000000` on both SSIs with playback running. Writing one empties that direction's FIFO (the driver's comments; inferred as the effect). It is written while the other direction runs, and with `SSIEN` 0 |

### Sequences

Values are for the probe-time state above; "W" is a write that reaches the model.

| Step | Writes, in order | Source |
|---|---|---|
| Probe | the nine reads; later, `SFCSR` = `0x00880088`. No reset, no other write. The card may bind (and set_fmt run) before or after the `SFCSR` write: the model must not care | `fsl_ssi.c:1545-1547, 1284-1308` |
| set_fmt, once a link at card bind (I2S, normal polarity, the SSI consumer of both clocks) | W `STCCR` = `0x00040100`; W `SRCCR` = `0x00040100`; W `STCR` = `0x20d`; W `SRCR` = `0x20d`; W `SCR` = `0x1050` | `fsl_ssi.c:940-944, 1020-1028` |
| startup, shutdown, hw_free | no register; the gate held on from startup to shutdown | `fsl_ssi.c:634-665` |
| hw_params, the first direction of an SSI | W `SCR` = `0x1058`; W `STCCR` = `0x00056100` (24-bit words, two a frame; capture uses `STCCR` too). Afterwards, and for the second direction while the first runs: nothing | `fsl_ssi.c:838-839, 857-863` |
| Start, playback | SDMA first (below); then: `SOR` read and W with bit 4; W `STCR` = `0x28d` (FIFO 0 on); W `SIER` = `0x009031a3` (the DMA request on, with flag enables); W `SCR` = `0x1059` (`SSIEN` alone); `SFCSR` read up to 100 times until the transmit count is not 0; W `SCR` = `0x105b` (`TE`) | `fsl_ssi.c:404-474`; the order of SDMA and the SSI: `sound/soc/soc-pcm.c:1312-1317` |
| Start, capture | SDMA first; `SOR` read and W with bit 5; W `SRCR` = `0x28d`; W `SIER` = cached with `0x01400454` added; W `SCR` = `0x105d` (`SSIEN` and `RE` together) | the same |
| Capture starting beside playback | `SOR`; W `SRCR` = `0x28d`; W `SIER` = `0x01d035f7`; W `SCR` = `0x105f` | the same |
| Playback starting beside capture | `SOR`; W `STCR` = `0x28d`; W `SIER` = `0x01d035f7`; **no `SCR` write before the `SFCSR` reads** (`SSIEN` is set already); W `SCR` = `0x105f` | the same |
| Stop of one direction beside the other | W `SCR` with only that direction's `TE` or `RE` cleared; W its `STCR` or `SRCR` = `0x20d`; W `SIER` with its bits cleared; `SOR` read and W with its clear bit. Then SDMA's channel is stopped | `fsl_ssi.c:507-566` |
| Stop of the last direction | W `SCR` = `0x1058` (`SSIEN` cleared with it); W `STCR` or `SRCR` = `0x20d`; W `SIER` with its bits cleared (`0x3002` after a playback: bit 0 goes with the transmit set); `SOR`: this clear is written with `SSIEN` 0 | the same |

### What the SSI must do

| # | Requirement | Known by |
|---|---|---|
| S1 | Hold every cached register and the watermarks as written, across `SSIEN` 0 and the gate | source (the cache) |
| S2 | Transmit request to SDMA (event 38 or 42) while the DMA enable (`SIER` bit 20), FIFO 0 (`STCR` bit 7) and `SSIEN` are set and FIFO 0 has room for a burst: with **`TE` still 0**. Evaluated on writes to `SIER` and `STCR` as well as `SCR` (the playback-beside-capture case has no `SCR` write) | source |
| S3 | After S2 the transmit count in `SFCSR` is not 0 within 100 reads made back to back with the processor's interrupts off: SDMA's first burst must land without the guest servicing anything. Missing it costs one warning line, `Timeout waiting TX FIFO filling`, and the driver goes on | source |
| S4 | Receive request (event 37 or 41) while the DMA enable (`SIER` bit 22) and FIFO 0 (`SRCR` bit 7) are set and FIFO 0 holds a burst | source |
| S5 | A burst is 8 words; the FIFOs are 15 deep; the watermark is 8. The transmit request stands while 8 or more places are free, that is while 7 or fewer words are held: on the unit the count read 300 times on each SSI with playback running is 7 to 15, each of 8 to 15 about equally often and 7 seldom (1 and 9 of 300: the moment between a word leaving and the burst landing) | source for the numbers; unit for the comparison |
| S6 | Words leave transmit FIFO 0 and enter receive FIFO 0 at the far end's frame clock, two a frame, left then right, receive on the transmit clocks. With `TE` clear nothing is sent; with `RE` clear nothing is taken. No clock, no movement | inferred (clock consumer; `SYN`; two words a frame from `STCCR`) |
| S7 | The interrupt line stays low. The handler is installed, but the global interrupt enables (`SIER` bits 19 and 21) are never set with DMA, and the flag enables that are set (`0x009031a3`) are level conditions of the FIFOs the handler cannot clear: a line that followed them would never go down | inferred; the unit counts 0 interrupts on both SSIs' lines at 29,164 s of uptime, after a day of streams (SDMA's line: 6.9 million) |
| S8 | Unit values with both playback streams running and capture closed, both SSIs: `SCR` `0x0000105b`, `SIER` `0x009031a3`, `STCR` `0x0000028d`, `SRCR` `0x0000020d`, `STCCR` `0x00056100`, `SRCCR` `0x00040100`, `STMSK` 0, `SRMSK` 0, `SOR` 0, `SFCSR` `0x00880a88` to `0x00880f88` (the transmit count between 10 and 15 at each of six looks) | unit |

## SDMA

The model does not run SDMA's processor. It keeps the registers below, takes the two things
the driver puts in memory (a channel's context, through channel 0; a channel's buffer
descriptors), and acts the two ROM scripts' effect: transmit, script address 960
(`mcu_2_shp`); receive, 891 (`shp_2_mcu`) (source: `imx-sdma.c:629-631, 1049-1057`). No
firmware is loaded: the tree names no RAM script, and the probe says so and returns
(`imx-sdma.c:2378-2390`).

### Registers

Every register the driver touches (source: `imx-sdma.c`, the lines given).

| Register | Offset | Written | Read | The hardware changes it |
|---|---|---|---|---|
| `H_C0PTR` | 0x000 | 0, then the address of the channel control blocks (2133, 2177) | never | no |
| `H_INTR` | 0x004 | the value just read, once an interrupt (951): a written 1 clears the bit | once an interrupt (950) | **sets bit n when channel n finishes a descriptor** |
| `H_STATSTOP` | 0x008 | bit n to stop channel n (1181) | bit 0 polled after a channel 0 command (755-756); bit n in every interrupt of a running channel (914) | **clears bit 0 when a channel 0 command is done; clears bit n when channel n finds no descriptor it owns** |
| `H_START` | 0x00c | bit n to run channel n (742) | never | a written bit must read as 1 in `H_STATSTOP` |
| `H_EVTOVR`, `H_DSPOVR`, `H_HOSTOVR` | 0x010, 0x014, 0x018 | one bit at a time, read then written (709-730) | the same | no: storage |
| `H_CONFIG` | 0x038 | 0 at probe; 3 after the first channel 0 command (2175, 761-765) | after every channel 0 command | no: storage |
| `CHN0ADDR` | 0x05c | `0x4050`, once (2169) | never | no |
| `CHNPRI(n)` | 0x100 + 4n | all 0; channel 0 then 7; an SSI's channel 3 (2159-2180, 1502) | never | no |
| `CHNENBL(e)`, event e | 0x200 + 4e | 0 for events 0 to 47 at probe; bit n set when channel n is given event e, at hw_params (2155-2156, 807-811) | read then written | no: storage |

Unit, both playback streams running: `H_C0PTR` `0x4c040000`, `H_INTR` 0 at two looks,
`H_STATSTOP` `0x0000000a` (channels 1 and 3), `H_EVTOVR` `0x00000001`, `H_DSPOVR`
`0xffffffff`, `H_HOSTOVR` 0, `H_CONFIG` 3, `CHN0ADDR` `0x00004050`, `CHNPRI` 0 to 5: 7, 3, 3,
3, 3, 0; `CHNENBL` 37: 0 (SSI1 has no capture and was never given it), 38: `0x02`, 41: `0x10`,
42: `0x08`. So `H_DSPOVR` is all ones before the driver touches it, and the channels are:
1 SSI1 transmit, 2 SSI1 receive, 3 SSI2 transmit, 4 SSI2 receive (the order the SSIs' channels
are asked for; the model takes a channel's number from the registers, never from this).

### Probe

In order (source: `imx-sdma.c:2115-2193`): the interrupt handler installed before any register
is touched (`H_INTR` must be 0); W `H_C0PTR` 0; W `CHNENBL` 0 to 47 = 0; W `CHNPRI` 0 to 31 =
0; W `CHNPRI(0)` = 1; the three override registers read and written for bit 0 (`H_EVTOVR` set,
`H_HOSTOVR` clear, `H_DSPOVR` set); W `CHN0ADDR` = `0x4050`; W `H_CONFIG` = 0; W `H_C0PTR` =
the blocks' address; W `CHNPRI(0)` = 7. **No `H_START`, no channel 0 command at probe.**

### Memory the driver shares with it

| Thing | Where | Layout | Source |
|---|---|---|---|
| Channel control block n | `H_C0PTR` + 16n | two words used: the current descriptor's address, the first descriptor's address. The driver writes both to the descriptor array's address at each start, and never reads them | 289-293, 854-855 |
| A buffer descriptor | 12 bytes | word 0: count in bits 15 to 0, status in 23 to 16 (`DONE` 0x01, `WRAP` 0x02, `CONT` 0x04, `INTR` 0x08, `RROR` 0x10, `EXTD` 0x80), command in 31 to 24; word 1 the buffer's address; word 2 an address in SDMA's own space | 82-88, 265-279 |
| Channel 0's one descriptor, for a context load | at control block 0's address | word 0 = `0x01830020` (command 1, set-data-memory; `DONE`, `WRAP`, `EXTD`; 32 words); word 1 = the context image's address (`H_C0PTR` + 512); word 2 = 2048 + 32n for channel n | 1158-1162, 2151-2152 |
| The context image, 32 words | at `H_C0PTR` + 512 | word 0 bits 13 to 0: the script address, 960 or 891. Word 2 (`gReg[0]`): the event's bit among events 32 to 47 (37: `0x020`, 38: `0x040`, 41: `0x200`, 42: `0x400`). Word 8 (`gReg[6]`): the SSI's FIFO register (`0x02028000` or `0x02028008`, `0x0202c000` or `0x0202c008`). Word 9 (`gReg[7]`): the burst in **bytes**, `0x20`. All else 0 | 310-377, 1142-1155 |

### Starting a stream

At each start, before the SSI's own writes (source: 1315-1366, 1110-1168, 1725-1800, 839-857):

1. W `H_STATSTOP` bit n; the override registers for bit n (`H_EVTOVR` clear, `H_HOSTOVR`
   clear, `H_DSPOVR` set).
2. The context image and channel 0's descriptor written; W `H_START` = 1. **The driver then
   reads `H_STATSTOP` about 500 times, a microsecond apart, for bit 0 to clear**, with
   interrupts off. The model takes the 32 words as channel n's context (word 2 of the
   descriptor says which n) and clears the bit before the next read: do it in the write.
   Missing it fails the start. Then `H_CONFIG` read, and written 3 the first time.
3. A new descriptor array, one a period (2, 4 or 8), each: count = the period in bytes
   (`0x0400` for 128 frames, `0x2000` for 1,024), command 0 (32-bit words), status `0x8d`
   (`DONE`, `CONT`, `INTR`, `EXTD`), the last `0x8f` (`WRAP` too); buffer address = that
   period's place in the audio buffer.
4. Control block n's two words = the array's address; W `H_START` bit n.

### What SDMA must do while a channel runs

| # | Requirement | Known by |
|---|---|---|
| D1 | `H_STATSTOP` bit n reads 1 from the `H_START` write until a stop | source (737, 914) |
| D2 | On the SSI's request, move a burst of 32 bytes as 32-bit words between the current descriptor's buffer and the context's FIFO register: buffer to FIFO for 960, FIFO to buffer for 891 | source for the number and the addresses; that one request moves exactly one burst is inferred |
| D3 | When a descriptor's bytes are done, **in this order**: write its word 0 with `DONE` cleared and the count left at the bytes moved (the whole period); set `H_INTR` bit n and raise the interrupt; go on to the next descriptor, the first again after the one with `WRAP`. The handler acknowledges `H_INTR` and only then looks for `DONE` clear: the other order loses the period. A count left at 0 puts the stream's pointer a period behind | inferred from the handler (950-951, 874-891) and the residue (1897-1899) |
| D4 | Never use a descriptor whose `DONE` is clear. A request that finds the current one not owned stops the channel: `H_STATSTOP` bit n reads 0. The driver sees it in its next interrupt, logs `restart cyclic channel n` and writes `H_START` bit n again, with no new context and no new control block: the channel goes on from the descriptor it stopped at | source (910-917) |
| D5 | The handler, once an interrupt: `H_INTR` read and written back; for each descriptor from its tail with `DONE` clear: the count read, the count restored to the period, the client told (the PCM's pointer moves a period), `DONE` set again, after the client; then `H_STATSTOP` read. Several finished descriptors are taken in one interrupt | source (859-918) |
| D6 | With two periods a buffer the driver has one period to set `DONE` again before the channel stops itself: a model that keeps the far end's pace against a guest that is late will see D4. That is the driver as written, and the deck asks for two periods | inferred |
| D7 | Never set `RROR` | source (877-881) |

### Stopping

The SSI first (its request goes off and its FIFO is cleared), then W `H_STATSTOP` bit n; a
millisecond or two later the descriptor array is freed (source: 1196-1226). The model stops
touching the descriptors and the audio buffer at the write, makes bit n read 0, and does not
use control block n again before the next `H_START`. The event's enable, the priority and the
override bits stay; a late `H_INTR` bit is acknowledged and ignored.

## The far end and its clock

| # | Requirement |
|---|---|
| F1 | A frame clock of 44,100 a second of **guest time**, the same for both links (the unit: 44,100.4 by the SoC's clock, both links moving the same count, [spec](../spec/README.md#the-links-on-the-wire)). At each frame, each SSI whose audio mux port points at its link sends two words if transmitting and takes two if receiving |
| F2 | Periods must be counted from the guest's clock at every look at the SSI or SDMA, not only in a timer: the driver's start polls registers with interrupts off |
| F3 | What the SoC sent on each link, readable by a test word for word; what the far end sends back on the deck 2 link, set by a test or made from what was sent |
| F4 | The clock held and released by a test, each link's or both. Held: no word moves, so no request, no burst, no finished descriptor, no interrupt; every register reads as it did; the stream's pointer stands. That is all the driver can see of a stopped clock (inferred; not seen on the unit, where the DSP's clock cannot be stopped from the SoC: it is to be shown there by pointing an audio mux port away) |
| F5 | On the unit the wake from a period interrupt is 55 us at the median and under 1 ms at worst ([spec](../spec/README.md#the-wake-from-the-device)); the deck asks for 128-frame periods, 2.9 ms, four or two a buffer. What lateness the emulator's host adds is the emulator's to state |

## What follows in this tree when the model exists

Agreed with the kernel position as the shape of the change, to be proposed with the emulator's
side and landed as one key with the archived deck project's: the emulator's trees enable `sound`, the SSIs and the
audio mux only in the key in which the machine answers them; `SND_ALOOP` and what goes with it
leave `xz-utility.config` in the same change, with the archived deck project's capture helper moved off the loopback
card; the display-on emulator tree follows the emulator's tree.

## Not known

| Question | Would be answered by |
|---|---|
| The SSI's reset values, and so whether the unit's probe-time `SIER` `0x3002` or `0x3003` and `STCCR` `0x40000` are the part's or a loader's | the reference manual; a read on the unit before the driver probes |
| What `SSIEN` going to 0 resets inside the SSI (FIFO contents, counts, flags) | the manual; a read of `SFCSR` on the unit just after a stop |
| Which `SISR` flags clear when read, and how the interrupt's causes are gated | the manual; not needed while the line stays low |
| Whether one request moves exactly one burst, what a period that is not a multiple of 32 bytes does, and whether a request that arrives while the channel is stopped is kept | the manual's script appendix; the deck's periods are multiples |
| What the scripts leave in the control block's words | nothing reads them |
