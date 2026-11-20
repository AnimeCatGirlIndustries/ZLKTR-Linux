# audio: spec

## Purpose

The sound card the deck's program plays into and records from. The D810 mixer DSP owns the
whole audio path of the machine: the SoC plays one stereo deck into it on each of two links and
takes its stereo record output back on the second
([hardware](../../../../../xzii/docs/boards/xdj-xz/hardware.md#audio)). The DSP is started and
configured by the mixer microcontroller and gives both links their clocks; the SoC has no
register, line or interrupt of the DSP's. So the kernel's part is to carry frames at the DSP's
clock and to say exactly what the links are.

The user is the deck's program, which uses the PCM character devices directly with no ALSA
library ([audio.md](../../../../../xzii/docs/components/deck/spec/audio.md)). A change to
anything under [The card](#the-card) is agreed with its Audio/Deck position first and lands on
both sides together.

Each row below says how it is known: **source** (read in this tree), **unit** (measured on the
unit, with where it is recorded), **not run** (written and built, shown nowhere yet).

## Interfaces

### The card

| Thing | Value | Known by |
|---|---|---|
| Card | `simple-audio-card`, name `ALPHATHETA,D810`, id `ALPHATHETAD810`. Found by id, not by number: on the utility image `snd-aloop` is card 0 and this is card 1 | unit, 2026-11-20, key `a897c633fe69` |
| Device 0 | deck 1: playback only, one substream (`d810-deck1`). SSI1 through audio mux port 3 | unit, 2026-11-20, key `a897c633fe69` |
| Device 1 | deck 2: playback, and capture of the DSP's record output, one substream each (`d810-deck2`). SSI2 through audio mux port 5 | unit, 2026-11-20, key `a897c633fe69`: the program played both devices, and the capture read 176,128 frames twice with no overrun |
| Rate | 44,100 Hz only | source: `d810.c`'s tables. Refusal in `hw_params`: not run |
| Format | `S24_LE` only: a 32-bit little-endian word, 24 significant bits. A captured word's top byte is zero: the SSI does not extend the sign, and `S24_LE` does not promise it. A reader takes the sign from bit 23 | source for the tables; unit, 2026-11-20, key `a897c633fe69` for the captured words (every one of 704,512 had a zero top byte) |
| Channels | 2 only | the same |
| Playback and capture on device 1 | the same rate, format and channels, whichever opens first: the SSI runs both directions from one clock (`fsl_ssi` synchronous mode: `symmetric_rate`, `_channels`, `_sample_bits`) | source |
| Access | interleaved; `read`/`write` and mapped buffers (`MMAP`, `MMAP_VALID`, `INTERLEAVED`) | source: `soc-generic-dmaengine-pcm.c` |
| Periods | at least 2 a buffer; a period of any whole number of frames from 8 (64 bytes) up. Nothing rounds a period: the one step constraint in `fsl_ssi` is for its two-FIFO mode, which the SoC include's `dmas` do not select. So a program that asks for a period as a minimum and a count of periods gets that period and that buffer | source: the dmaengine PCM's limits from the SSI's DMA burst of 8 words; `fsl_ssi_startup` |
| The pointer | moves once a period, at the SDMA period interrupt (`BATCH`): SDMA reports its position by whole segments. A delay or position read between two interrupts is as of the last one, up to a period old | source: `imx-sdma.c` (`DMA_RESIDUE_GRANULARITY_SEGMENT`), `soc-generic-dmaengine-pcm.c` |
| The status and control pages | mappable (ALSA core; the offsets for 64-bit time on this 32-bit target are `SNDRV_PCM_MMAP_OFFSET_STATUS_NEW` and `_CONTROL_NEW`): the pointer and the time of its last move read with no system call | source; not run on the unit |
| The time stamp's clock | `CLOCK_MONOTONIC` when asked for by `SNDRV_PCM_IOCTL_TTSTAMP`: the clock the link driver stamps a microcontroller's frame with | source; not run on the unit |

Not offered: a 32-bit format, any other rate, mono, capture on device 0 (the stock card's is a
dummy: the pad goes to a test point), a mixer control of any kind (the DSP's settings are the
mixer microcontroller's).

### Device tree

| Node | Says |
|---|---|
| `audio-codec` (`pioneerdj,d810`, `#sound-dai-cells = <1>`) | the DSP's end of the links. The cell is the link: 0 is deck 1, 1 is deck 2 |
| `sound` (`simple-audio-card`) | two links, each I2S with the codec end as bit-clock and frame master. No slot properties: `fsl_ssi` in I2S mode is two words a frame, takes its word length from the stream, and as clock slave takes each word at the DSP's frame edge whatever the bit clocks between |
| `&audmux` | port 1 (SSI1) takes clocks and data from port 3, port 2 (SSI2) from port 5, and the other way for transmit data: the unit's values under stock ([board values](../../kernel/notes/board-values.md#audio)) |
| `&ssi1`, `&ssi2` | enabled; SDMA carries both directions of each (`dmas` of the SoC's include: the single-FIFO scripts) |
| `&sdma` | no RAM script named: the ROM scripts carry the SSIs ([kernel spec](../../kernel/spec/README.md)) |

## Behaviour

### What the codec driver does

`sound/soc/codecs/d810.c`. It touches no hardware.

| Call | Does |
|---|---|
| Probe | registers one component with two DAIs, `d810-deck1` (playback) and `d810-deck2` (playback and capture), each 44,100 Hz, `S24_LE`, two channels |
| `set_fmt` | refuses (`EINVAL`, one error line) a card whose link is not I2S, normal clock polarity, with the codec giving bit and frame clock. A tree that states the links wrongly does not bind |
| `hw_params` and the rest | nothing of its own: ALSA's core refuses what the tables do not hold |

### The links on the wire

| Fact | Value | Known by |
|---|---|---|
| Clocks | the DSP drives bit and frame clock on both links, with no stock program running; the SoC supplies none (its audio PLL is powered down) | unit ([board values](../../kernel/notes/board-values.md): `clk.audio_pll`; xzii's ring probe took every period on both links) |
| Rate, by the SoC's clock | 44,100.4 Hz on each link: 5,294,080 frames between two period stamps 120.046 s apart, the program playing. The DSP's clock is 8 parts in a million fast of the SoC's | unit, 2026-11-20, key `a897c633fe69` |
| Frame | two slots of 32 bit clocks; a 24-bit sample at the head of each, most significant bit first, one bit clock after the frame edge | stock's source and the SSI's registers under stock ([board values](../../kernel/notes/board-values.md#audio)) |
| What the DSP receives, read back from its record output | a deck's left channel played at 440 Hz and 0.5 of full scale and its right at 660 Hz and 0.25 come back left 440.00 Hz and right 660.00 Hz, the left twice the right, everything but the tone 70 to 86 dB below it, on deck 1 and on deck 2. So each deck's samples arrive in their own channel, whole: a word misplaced in its slot either way would not come back a clean sine. The level is the mixer's: 4.9 dB down for deck 1 and 14.6 dB down for deck 2 as its controls stood | unit, 2026-11-20, key `a897c633fe69`: xzii's `ring-probe --readback=0,1` and `=1,1`, the deck program held off, 4 s each, no underrun or overrun |
| Both links from one clock | over those 120 s both links moved the same 5,294,080 frames, and the two elapsed times differ by 51 us (0.4 parts in a million, inside the stamps' jitter). One SDMA interrupt a period: 10,342 for 10,340 periods, all on core 0 | unit, 2026-11-20, key `a897c633fe69` |
| Master clock | 22.5792 MHz at the converters (512 times the rate), by the service manual. No master clock crosses to the SoC | hardware.md; not measured |

### Starting and stopping, against stock

| | Stock (its source: `sound/soc/imx/imx-ssi.c` in the vendor's GPL package) | This kernel (`fsl_ssi.c`) |
|---|---|---|
| The SSI is enabled | when both playback and capture of that SSI have been started, the two together with the synchronous frame bit | when the first direction starts |
| The SSI is disabled | never: a stop clears the direction's enable and its DMA request only, and the SSI's clock is never gated | when the last direction stops |
| Mode | network mode always, two slots, both FIFOs enabled, the DMA bursts 12 words out and 10 in | I2S slave mode, one FIFO (the SoC include's `dmas`), bursts of 8 words |
| What the DSP can see of it | only the SoC's transmit data line: the clocks are its own, and the SoC's receiver is an input | the same |

Nobody has shown that any of these differences matters to the DSP. The first is the one
difference from stock found in the kernel's part of first sound, and is tried by itself
(`audio.run-as-stock`).

## Limits and budgets

| Quantity | Value | Source |
|---|---|---|
| Sample rate | 44,100 Hz | the DSP |
| Smallest period | 8 frames by the driver's limits; what the wake path can keep is **to measure** | `audio.wake-path` |
| Smallest buffer | 2 periods | the dmaengine PCM |
| SSI FIFO | 15 words; a DMA request at 8 free (transmit) or 8 held (receive) | `fsl_ssi.c` |
| The deck's use today | 128-frame periods, 4 a buffer: 11.6 ms | xzii's audio.md |

## How it is checked

| Check | Shows |
|---|---|
| `xz/drivers.py`, whose `--check` xzii's emulator check runs (its `bound` case) | the tree's `pioneerdj,d810` node has its driver in the release kernel |
| On the unit, with the generic codecs (before `d810.c`) | the card binds; both links take silence alone and together with no underrun and one SDMA interrupt a period ([kernel spec](../../kernel/spec/README.md#how-it-is-checked)); the program's two deck threads took every period for 39 s with the test tone (xzii's audio.md) |
| On the unit, with `d810.c` (2026-11-20, key `a897c633fe69`, the utility image by kexec, RAM only) | the card binds with the codec's two DAIs and no sound line at warning level or above; the program plays both devices (`RUNNING`, `S24_LE`, 44,100 Hz, 2 channels, the test build's 1,024 x 4); device 1 has its capture substream and it reads; the read-back and the clock rows above. Not shown: a refusal (nothing in the image asks for a wrong rate or format) |
| In the emulator | the codec's device binds to its driver (xzii's check, the `bound` case); the card does not exist there: the machine has no SSI model, the emulator's tree turns the card off, and the check plays into `snd-aloop` (`audio.ssi-model`) |

## Decisions

| Decision | Because |
|---|---|
| The DSP has a codec driver of ours, though it has nothing to control | the generic route cannot say what the links are. `simple-audio-card` takes one codec a link, so a transmitter stub leaves the record output without a stream; and the stubs accept every rate and format while `fsl_ssi` as clock slave accepts a continuous range, so a wrong request was played at the DSP's clock instead of refused. The driver is tables and one check |
| One codec device with a DAI a link, not a device a link | it is one DSP; the cell says which link |
| Capture is stated on link 1 only | link 0's receive pad goes to a test point. The tree states the board |
| Two channels exactly | `fsl_ssi` changes the SSI's mode for one channel; the links are stereo |
| The format's inversion and clock roles are checked by the codec | they are facts of the DSP, and a wrong card should fail at probe, not play noise |

## Gaps

| Gap | Task |
|---|---|
| A request the links cannot carry is refused by the tables in `d810.c` and has not been seen refused: the utility image has nothing that asks for one, and the emulator's check plays into `snd-aloop` | `audio.codec` |
| The SSI and audio mux registers under this kernel while a stream plays have not been set against stock's | `kernel.dsp-clocking` |
| Nothing is heard at the analogue outputs under our program. It is not the links: each deck's tone comes back from the DSP's record output, so the DSP mixes what the SoC plays. What mutes the analogue outputs (the mixer's frames, the power controller's mute line) is xzii's to read | `kernel.first-sound` |
| Each link run as stock runs it, both directions together and never stopped, is untried | `audio.run-as-stock` |
| The time from the SDMA period interrupt to a deck thread running is unmeasured; the interrupt is on core 0 here and on core 3 under stock, and no affinity is stated | `audio.wake-path`; `supervisor.rt-policy` |
| A link whose clock stops is not told to the program: it infers it from eight periods without room. Wanted: the waiter woken, a state and error distinct from an underrun, and recovery when the clock returns | `audio.clock-stopped` |
| The emulator has no model of the SSI, the audio mux or SDMA, so the real card and driver run only on the unit | `audio.ssi-model` |
| The service manual's audio sheets (MAIN 6/15, 15/15) are not read | `kernel.schematic-sheets` |
