# audio: spec

## Purpose

The sound card the deck's program plays into and records from. The D810 mixer DSP owns the
whole audio path of the machine: the SoC plays one stereo deck into it on each of two links and
takes its stereo record output back on the second
(the archived deck project's `docs/boards/xdj-xz/hardware.md`, Audio). The DSP is started and
configured by the mixer microcontroller and gives both links their clocks; the SoC has no
register, line or interrupt of the DSP's. So the kernel's part is to carry frames at the DSP's
clock and to say exactly what the links are.

The user is the deck's program, zlktr-xz's, which uses the PCM character devices directly with
no ALSA library ([audio.md](../../../../../zlktr-xz/docs/components/deck/spec/audio.md), which
names [The card](#the-card) as its authority). A change to anything under The card is agreed
with zlktr-xz first and lands on both sides together.

Each row below says how it is known: **source** (read in this tree), **unit** (measured on the
unit, with where it is recorded), **emulator** (measured on xz-emu's machine), **not run**
(written and built, shown nowhere yet).

## Interfaces

### The card

| Thing | Value | Known by |
|---|---|---|
| Card | `simple-audio-card`, name `ALPHATHETA,D810`, id `ALPHATHETAD810`: the only card (card 0); found by id, not by number (it was card 1 beside a loopback card on the images this was measured on) | unit, 2026-11-20, key `a897c633fe69` |
| Device 0 | deck 1: playback only, one substream (`d810-deck1`). SSI1 through audio mux port 3 | unit, 2026-11-20, key `a897c633fe69` |
| Device 1 | deck 2: playback, and capture of the DSP's record output, one substream each (`d810-deck2`). SSI2 through audio mux port 5 | unit, 2026-11-20, key `a897c633fe69`: the program played both devices, and the capture read 176,128 frames twice with no overrun |
| Rate | 44,100 Hz only: 48,000, 96,000 and 22,050 Hz are refused (`EINVAL` from `hw_params`) on each of the three streams | unit, 2026-11-20, key `a897c633fe69` |
| Format | `S24_LE` only: a 32-bit little-endian word, 24 significant bits; `S16_LE`, `S32_LE` and `S24_3LE` are refused. A captured word's top byte is zero: the SSI does not extend the sign, and `S24_LE` does not promise it. A reader takes the sign from bit 23 | unit, 2026-11-20, key `a897c633fe69` (every one of 704,512 captured words had a zero top byte) |
| Channels | 2 only: 1 and 4 are refused | unit, 2026-11-20, key `a897c633fe69` |
| Playback and capture on device 1 | the same rate, format and channels, whichever opens first: the SSI runs both directions from one clock (`fsl_ssi` synchronous mode: `symmetric_rate`, `_channels`, `_sample_bits`) | source |
| Access | interleaved; `read`/`write` and mapped buffers (`MMAP`, `MMAP_VALID`, `INTERLEAVED`) | source: `soc-generic-dmaengine-pcm.c` |
| Periods | at least 2 a buffer; a period of any whole number of frames from 8 (64 bytes) up; a buffer of at most 65,536 frames (512 KiB, the dmaengine PCM's allocation). Nothing rounds a period: the one step constraint in `fsl_ssi` is for its two-FIFO mode, which the SoC include's `dmas` do not select. So a program that asks for a period as a minimum and a count of periods gets that period and that buffer | source; unit, 2026-11-20, key `a897c633fe69`: the one legal request with nothing else stated settles at a period of 8 frames and a buffer of 65,536 |
| The pointer | moves once a period, at the SDMA period interrupt (`BATCH`): SDMA reports its position by whole segments. A delay or position read between two interrupts is as of the last one, up to a period old | source: `imx-sdma.c` (`DMA_RESIDUE_GRANULARITY_SEGMENT`), `soc-generic-dmaengine-pcm.c`; unit, 2026-11-21, measured by the archived deck project's Audio/Deck (image `183fea8d80d0`): at 128 x 4 the status call's pointer moved by exactly 128 frames between answers in each of 289,000 |
| A link whose clock stops | the stream becomes `SUSPENDED` eight to twelve of its periods after the last period interrupt: its waiter wakes with `POLLERR`, a write, read, delay or sync says `ESTRPIPE` (86), and `SNDRV_PCM_IOCTL_PREPARE` brings it back, to be suspended again while the clock is stopped. An underrun or overrun stays `XRUN` and `EPIPE` (32) ([A link whose clock has stopped](#a-link-whose-clock-has-stopped)) | emulator and unit ([How it is checked](#how-it-is-checked)) |
| The status and control pages | mappable (ALSA core; the offsets for 64-bit time on this 32-bit target are `SNDRV_PCM_MMAP_OFFSET_STATUS_NEW` and `_CONTROL_NEW`): the pointer and the time of its last move read with no system call | source; not run on the unit |
| The time stamp of a status | with time stamps enabled, a running stream's is the time its pointer last moved: a period's end. A stream that has had no period since it was opened reads a stamp of zero. The status call on a stream that is not running (prepared, stopped, suspended) is stamped with the time of the question, where the mapped page keeps the last period's | source: `pcm_native.c` (`snd_pcm_status64`), `pcm_lib.c`; unit, 2026-11-21, the archived deck project's Audio/Deck with the status call (image `183fea8d80d0`): the zero before the first period and the time of the question on a prepared stream |
| The time stamp's clock | `CLOCK_MONOTONIC` when asked for by `SNDRV_PCM_IOCTL_TTSTAMP`: the clock the link driver stamps a microcontroller's frame with | source; not run on the unit |

Not offered: a 32-bit format, any other rate, mono, capture on device 0 (the stock card's is a
dummy: the pad is drawn "(NC)", ending at a test point), a mixer control of any kind (the DSP's settings are the
mixer microcontroller's).

### Device tree

| Node | Says |
|---|---|
| `audio-codec` (`pioneerdj,d810`, `#sound-dai-cells = <1>`) | the DSP's end of the links. The cell is the link: 0 is deck 1, 1 is deck 2 |
| `sound` (`simple-audio-card`) | two links, each I2S with the codec end as bit-clock and frame master. No slot properties: `fsl_ssi` in I2S mode is two words a frame, takes its word length from the stream, and as clock slave takes each word at the DSP's frame edge whatever the bit clocks between |
| `&audmux` | port 1 (SSI1) takes clocks and data from port 3, port 2 (SSI2) from port 5, and the other way for transmit data: the unit's values under stock ([board values](../../kernel/notes/board-values.md#audio)). The links' eight pads are its `default` state, and inputs in its `init` state |
| `&ssi1`, `&ssi2` | enabled; SDMA carries both directions of each (`dmas` of the SoC's include: the single-FIFO scripts) |
| `&sdma` | no RAM script named: the ROM scripts carry the SSIs ([kernel spec](../../kernel/spec/README.md)) |

## Behaviour

### What the codec driver does

`sound/soc/codecs/d810.c`. It touches no hardware: what it says, it knows from its tables and
from the streams' pointers.

| Call | Does |
|---|---|
| Probe | registers one component with two DAIs, `d810-deck1` (playback) and `d810-deck2` (playback and capture), each 44,100 Hz, `S24_LE`, two channels |
| `set_fmt` | refuses (`EINVAL`, one error line) a card whose link is not I2S, normal clock polarity, with the codec giving bit and frame clock. A tree that states the links wrongly does not bind |
| `hw_params` | a request the tables do not hold never reaches it: ALSA's core refuses it. For one they hold it sets how long a read or write blocked in the kernel waits for room: sixteen of the stream's periods where that is longer than ALSA's own wait (100 ms, or 1.1 buffers), so that the watch speaks before the wait runs out. For a playback stream it also sets the ramp that the silence behind the last written frame begins with (`silence_ramp`): 112 frames, 2.5 ms, or 16 less than a period where that is shorter, so that it ends before the frames the SSI's FIFO still holds at the stop ([Starting and stopping](#starting-and-stopping-against-stock)) |
| `trigger` | arms the stream's watch at a start, a resume or the release of a pause; disarms it at anything that stops the stream |
| `shutdown` | cancels the watch's work when the stream closes: no look outlives its stream |

### A link whose clock has stopped

The DSP can stop the clocks it gives the links (it is reset; its microcontroller starts it
again), and nothing on the SoC sees a clock that is absent: the SSI as clock consumer stops
moving samples, no SDMA period interrupt comes, and by ALSA alone the stream would stay
`RUNNING` with its pointer standing still. What does show is the pointer, which moves once a
period while the clock runs. So the codec driver watches it on every running stream
(why this signal and not another: [notes/clock-stopped.md](../notes/clock-stopped.md)).

| Piece | Rule |
|---|---|
| The watch | one a running stream (deck 1 playback, deck 2 playback, the record capture), armed when the stream starts and gone when it stops for any reason. It looks every four periods of that stream (`D810_CLOCK_LOOK`), from a work item on the default unbound queue, whose workers keep off an isolated core: never on the audio core |
| Stopped | the stream is `RUNNING` and its pointer has not moved for eight of its periods (`D810_CLOCK_PERIODS`: 23 ms at 128 frames, 186 ms at 1,024): the stream's own periods, since what is counted is period interrupts that did not come. Found between eight and twelve periods after the last period interrupt |
| What the stream becomes | `SUSPENDED` (7), ALSA's state for "the hardware is not there for now", by ALSA's own stop: the SSI's direction is switched off as at any stop |
| The waiter | woken at once: a `poll` returns `POLLERR` beside `POLLOUT` (`POLLIN` for capture), as ALSA does for any state that is not running |
| A write or a read | `ESTRPIPE` (86), where an underrun or overrun is `EPIPE` (32); so also the delay and sync calls. One blocked in the kernel when the clock stops is told the same: its wait is at least sixteen periods (`D810_CLOCK_WAIT`), past the watch's twelve, where ALSA's own wait would have run out first at long periods and said `EIO` |
| The mapped status | `state` reads `SUSPENDED`; with time stamps enabled, the page's `tstamp` is the last period interrupt's time: when the clock was last seen, and a retry that gets no period leaves it there. The status call does not say it: on a stream that is not running it stamps the time of the question ([The card](#the-card)). Source: the run did not map the page |
| The way back | `SNDRV_PCM_IOCTL_PREPARE`, as after an underrun: the stream is `PREPARED` and starts at its start threshold. If the clock is still stopped it runs for eight periods and is `SUSPENDED` again. Nothing says "the clock is back" by itself: nothing in the SoC can see it without a stream running |
| Said once | one line in the kernel's log an event, at information level, naming the stream and how long its pointer stood: `d810 audio-codec: Deck 1 Playback: no period for 24 ms: the link's clock has stopped`. A retry that is suspended again says nothing; the next line is after the pointer has moved again, or the stream has been closed and opened |
| The two streams of device 1 | each has its own watch and its own state; one clock drives both, so both are found within the same four periods |
| An underrun or overrun | unchanged: `XRUN`, `EPIPE`. A stream that is not `RUNNING` is not watched |

### The links on the wire

| Fact | Value | Known by |
|---|---|---|
| Clocks | the DSP drives bit and frame clock on both links, with no stock program running; the SoC supplies none (its audio PLL is powered down) | unit ([board values](../../kernel/notes/board-values.md): `clk.audio_pll`; the archived deck project's ring probe took every period on both links) |
| Rate, by the SoC's clock | 44,100.4 Hz on each link: 5,294,080 frames between two period stamps 120.046 s apart, the program playing. The DSP's clock is 8 parts in a million fast of the SoC's | unit, 2026-11-20, key `a897c633fe69` |
| The rate wanders with temperature | 44,100.43 falling steadily to 44,100.34 frames a second by the SoC's clock over fourteen minutes while the SoC cooled from 61.6 to 52.5 degrees: about two parts in a million. With the general cores loaded the ratio follows the SoC's own temperature within two minutes: 44,100.44 (+10.0 parts in a million) held for fifteen minutes at 63 degrees, rose to 44,100.50 (+11.3) as the SoC warmed to 70.5 degrees under load and fell back as fast when the load stopped: about 0.2 parts in a million a degree, the same slope as the cooling run's. Both clocks are in the ratio; timed against this host over SSH (a round trip of 5 to 8 ms) the SoC's clock could not be told apart from the DSP's to better than about ten parts in a million in a few minutes, so which one moves is not measured. That it follows the SoC's die so closely points to the SoC's side (the 24 MHz oscillator's amplifier is on the die), as an inference | unit, 2026-11-22 (kernel key `781726468ef7`, the utility image of the archived deck project's main `883a6465` by kexec; the deck program playing silence at 1,024 x 4 on both links, read every 2 s from `/proc`, no underrun); unit, 2026-11-21, measured by the archived deck project's Audio/Deck with the fit of its Timing position (image `183fea8d80d0`: silence at 128 x 4, one link at a time for 120 s, 120 s and 600 s, no underrun) |
| A period's stamp against the clock's line | every one within 30 us of a line fitted over 2,048 periods (5.9 s), and the next within -4 to +11 us of where that line puts it, the reader on the general cores at the default class and nothing rendering. Not shown: the scatter with the decks rendering or a stick being read | the same run |
| Frame | two slots of 32 bit clocks; a 24-bit sample at the head of each, most significant bit first, one bit clock after the frame edge | stock's source and the SSI's registers under stock ([board values](../../kernel/notes/board-values.md#audio)) |
| What the DSP receives, read back from its record output | a deck's left channel played at 440 Hz and 0.5 of full scale and its right at 660 Hz and 0.25 come back left 440.00 Hz and right 660.00 Hz, the left twice the right, everything but the tone 70 to 86 dB below it, on deck 1 and on deck 2. So each deck's samples arrive in their own channel, whole: a word misplaced in its slot either way would not come back a clean sine. The level is the mixer's: 4.9 dB down for deck 1 and 14.6 dB down for deck 2 as its controls stood | unit, 2026-11-20, key `a897c633fe69`: the archived deck project's `ring-probe --readback=0,1` and `=1,1`, the deck program held off, 4 s each, no underrun or overrun |
| Both links from one clock | over those 120 s both links moved the same 5,294,080 frames, and the two elapsed times differ by 51 us (0.4 parts in a million, inside the stamps' jitter). One SDMA interrupt a period: 10,342 for 10,340 periods, all on core 0 | unit, 2026-11-20, key `a897c633fe69` |
| Master clock | 22.5792 MHz at the converters (512 times the rate), by the service manual. No master clock crosses to the SoC | hardware.md; not measured |

### The registers, against stock

Read from the hardware on the unit (2026-11-20, key `a897c633fe69`), both playback streams
running and capture closed, beside stock's values with its program playing
([board values](../../kernel/notes/board-values.md#audio)). SSI1 and SSI2 read the same.

| Register | Stock | This kernel | The difference |
|---|---|---|---|
| SSI `SCR` | `0x115f` | `0x105b` | stock has the receiver on (it never stops it) and two-channel FIFO operation; here the receiver is on only while capture runs, and one FIFO |
| SSI `STCR` | `0x38d` | `0x28d` | stock's second transmit FIFO |
| SSI `SRCR` | `0x38d` | `0x20d` | stock's two receive FIFOs; here the first is enabled when capture starts |
| SSI `STCCR` | `0x56100` | `0x56100` | none: 24-bit words, two a frame |
| SSI `SRCCR` | `0x40100` | `0x40100` | none |
| SSI `STMSK`, `SRMSK` | by its source, all slots but the first two masked | `0`, `0` | no effect: a frame is two slots |
| Audio mux `PTCR1`, `PDCR1` | `0x94800800`, `0x4000` | the same | none |
| Audio mux `PTCR2`, `PDCR2` | `0xa5000800`, `0x8000` | the same | none |
| Audio mux `PDCR5` | `0x2000` | the same | none |

So the wire is set as stock sets it: the words, the frame, the clocks' direction and the routes
are equal, and what differs is how many FIFOs carry the two words and whether the receiver runs
without a reader.

### Starting and stopping, against stock

| | Stock (its source: `sound/soc/imx/imx-ssi.c` in the vendor's GPL package) | This kernel (`fsl_ssi.c`) |
|---|---|---|
| The SSI is enabled | when both playback and capture of that SSI have been started, the two together with the synchronous frame bit | when the first direction starts |
| The SSI is disabled | never: a stop clears the direction's enable and its DMA request only, and the SSI's clock is never gated | when the last direction stops |
| Mode | network mode always, two slots, both FIFOs enabled, the DMA bursts 12 words out and 10 in | I2S slave mode, one FIFO (the SoC include's `dmas`), bursts of 8 words |
| What the DSP can see of it | only the SoC's transmit data line: the clocks are its own, and the SoC's receiver is an input | the same |
| The transmit data line when no word is sent | | the SSI drives its transmit line only while a word is sent: it is not driven between words or after the transmitter is stopped. Clearing `TE` stops the transmitter at the end of the current frame and setting it starts at the next; an underrun repeats the last word. The data pads to the DSP (`CSI0_DAT5` for AUD3, `KEY_ROW0` for AUD5) carry the tree's 0x1b0b0, a 100k pull-up, which is also their reset value. So with the SSI idle or stopped the DSP reads all ones, -1 at 24 bits, a step from silence (source: the i.MX 6Dual/6Quad reference manual, rev. 2, 2014: the SSI chapter's pin table and network-mode transmit, the IOMUXC pad control registers). Unit, 2027-01-01, key `8ca49764`, the DSP's record output recorded (`xzt listen`; a tone at -40 dB of full scale came back from both decks): 60 streams of silence on deck 1 ended, 50 killed while they ran and four stops and starts of the deck program left it at exactly zero; that one step at 24 bits would show there was not shown |
| The links through a restart | | a warm reset keeps the pads' muxing and puts the audio mux's ports back to their defaults. Port 3's (`PTCR3` 0x9cc00800, `PDCR3` 0x6000) make its clocks and its data outputs, from port 4. With the pads left on the links the SoC so drove `AUD3_TXC` and `AUD3_TXFS`, the DSP's own clocks, which the converters take too, and deck 1's data, from the reset until the mux's probe, 0.16 s into the kernel, the loader between; and the outputs' mute is open through a warm restart. Unit, 2027-01-01: the pads and the ports read at that probe; `PDCR3` put to its default for 50 us at a time on a running system put single samples of up to about full scale on the DSP's record output. So the mux's driver takes the pads off the links at the kernel's shutdown and gives them back once its routes are written (the tree's `init` state; the case `sound.pads-off-at-shutdown`). A kexec keeps the routes. A reset with no shutdown (a panic's, or the watchdog's after a hang) still leaves the pads on the links, until the loader takes them off or the next kernel's probe; the recovery kernel, which has no mux driver, rests them by the pin controller's hog as that probes. Port 3's clocks then come from port 4's inputs, which a reset puts on two pads not connected and pulled up (`DISP0_DAT20`, `SD2_DAT1`), so the SoC would hold the DSP's bit and word clock high. So the six pads that only receive, both links' clocks and data in, carry drive strength 0 (0x1b080), which the manual calls HI-Z: no output driver whatever the mux asks, the input as before. That a warm reset keeps the pad control as it keeps the muxing is taken from the manual's reset scheme, not yet read on the unit. The two data pads out must drive; deck 1's then carries port 4's data, `SD2_DAT0`, the mixer link's reply line, until the loader takes it off |
| A stream its program stops writing | | a program killed or hung while it plays left a step from its last sample: to silence, or to all ones when the stream stopped (row above). A stream that asks for silence over its whole buffer (`silence_threshold` 0, `silence_size` the boundary or more) and for its stop one period past it (`stop_threshold` the buffer and a period) now ends in an even ramp from the last written frame to zero, then silence, then the stop. ALSA fills the ramp where it fills the silence, in the part of the buffer already played, so it stands before the position reaches it and a program that goes on writing writes over it; a program is to keep its buffer full for it. A stream closed while it runs, which is what a kill does, runs on to that stop; the wait ends at the latest after twice the stop's time, and after a second. Without those two settings nothing changes: a program that plays has to ask for them, and the deck's program does from zlktr-xz's change for quiet starts and stops on. The case `sound.ends-in-silence`: at half scale, up on one channel and down on the other, 112 even steps, the last frame zero |
| A panic with a stream open | | the restart comes 10 s after the panic, and until then the SSI and its DMA went on over the last buffer. The SSI's driver now turns the transmitter off from the panic's notifiers, at the end of the frame (the case `sound.panic-silent`). The step to the undriven line is left: nothing runs that could ramp |

None of these differences matters to sound passing: a 440 Hz tone played by the deck's program
through these links, as this kernel runs them, is out at the master output and the headphones
(the archived deck project's record, 2026-11-20: heard on the unit by its owner). What had kept the outputs silent
was the power controller's analogue mute, which is released by a frame on that
microcontroller's link (today the program asks the link driver for it:
[mculink](../../mculink/spec/README.md#the-power-controllers-calls)), not by anything on the audio links.

What passes sound beyond these links, and what closes it, is [outputs.md](outputs.md).

### The wake from the device

From the SDMA period interrupt to the deck thread running. Under the fully pre-emptible kernel
the interrupt's handler is a thread (`irq/<n>-20ec000.dma-controller`, `SCHED_FIFO` 50 by
default); it calls the PCM's period handler under the stream's lock and wakes the deck thread,
which waits for room in its ring on core 3 at `SCHED_FIFO` 80. With `irqaffinity=0-1` the
interrupt and its thread are on core 0.

Measured on the unit (2026-11-20, key `a897c633fe69`, the utility image's program as it runs
by itself: the test build, 1,024-frame periods, four a buffer, both decks' devices running):
the kernel's `irq_handler_entry`, `sched_waking` and `sched_switch` events, filtered to the
interrupt, its thread and the two deck threads, 60 s a run, about 2,584 periods a deck, no
event lost. Microseconds from the interrupt to the deck thread running with the stream's lock
behind it, deck 1 / deck 2:

| The interrupt and its thread | Median | 99th percentile | Worst | Runs |
|---|---|---|---|---|
| Core 0, `SCHED_FIFO` 50: as the tree and the command line leave it | 63 / 55 | 149 to 152 / 146 to 154 | 181 to 239 / 190 to 216 | 3 |
| Core 3, `SCHED_FIFO` 50 | 101 to 102 / 94 | 123 to 129 / 109 to 112 | 143 to 188 / 122 to 133 | 3 |
| Core 3, `SCHED_FIFO` 85 | 63 / 56 | 85 / 71 | 104 / 80 | 1 |
| Core 0, `SCHED_FIFO` 85 | 62 / 54 | 110 / 101 | 147 / 146 | 1 |

The same with the release build's program in place of the image's (`xs deck`): 128-frame
periods, four a buffer, 100 s a run, 34,456 periods a deck, no event lost, no underrun by the
program's own counts. **The decks were idle in every release-build run here.** The program was
told to play a file on each deck (`--play`, from RAM and from a stick), and its disk thread
refused every load: `disk.loads` 0 and `disk.refused` equal to the files asked for, read after
the runs, with a block costing 38 to 45 us, which is an idle deck's. So these rows are the wake
of a deck thread that renders silence. The wake itself does not pass through the renderer, but
nothing here says what a deck that plays leaves of its period. The second pair of rows reads
the stick's device beside the program, end to end, to put USB traffic there: about 47,000 USB
interrupts a run, on core 0.

| The interrupt and its thread | Beside it | Median | 99th percentile | 99.9th | Worst |
|---|---|---|---|---|---|
| Core 0, `SCHED_FIFO` 50: as shipped | nothing (two runs) | 53 / 53 to 54 | 139 to 140 / 144 to 146 | 179 to 181 / 184 to 192 | 244 to 262 / 249 to 257 |
| Core 3, `SCHED_FIFO` 85 | nothing (two runs) | 54 / 54 | 67 to 69 / 68 to 69 | 75 / 76 | 113 to 131 / 109 to 119 |
| Core 0, `SCHED_FIFO` 50: as shipped | the stick read continuously | 63 / 62 | 348 / 344 | 491 / 513 | 767 / 711 |
| Core 3, `SCHED_FIFO` 85 | the stick read continuously | 59 / 60 | 120 / 120 | 165 / 161 | 231 / 244 |

Two periods a buffer (256 frames, 5.8 ms; a build of the program with the archived deck project's `-Dperiods=2`),
the decks idle as above, and four periods again, ten more runs of 100 s:

| Buffer | The interrupt and its thread | Beside it | Median | 99th percentile | 99.9th | Worst | Runs |
|---|---|---|---|---|---|---|---|
| 2 periods | Core 0, `SCHED_FIFO` 50: as shipped | nothing | 53 / 54 | 147 / 142 | 191 / 180 | 385 / 240 | 1 |
| 2 periods | Core 3, `SCHED_FIFO` 85 | nothing | 54 / 54 | 69 / 68 | 76 / 75 | 106 / 90 | 1 |
| 2 periods | Core 0, `SCHED_FIFO` 50: as shipped | the stick read | 63 to 64 / 63 to 64 | 345 to 353 / 343 to 346 | 520 to 523 / 510 to 519 | 713 to 744 / 782 to 820 | 2 |
| 2 periods | Core 3, `SCHED_FIFO` 85 | the stick read | 59 to 60 / 59 to 60 | 121 to 125 / 121 to 124 | 164 to 169 / 162 to 171 | 210 to 233 / 207 to 254 | 2 |
| 4 periods | Core 0, `SCHED_FIFO` 50: as shipped | nothing | 54 / 53 | 142 / 146 | 182 / 191 | 247 / 281 | 1 |
| 4 periods | Core 3, `SCHED_FIFO` 85 | nothing | 54 / 54 | 69 / 69 | 75 / 76 | 94 / 91 | 1 |
| 4 periods | Core 0, `SCHED_FIFO` 50: as shipped | the stick read | 60 / 65 | 342 / 350 | 498 / 499 | 945 / 802 | 1 |
| 4 periods | Core 3, `SCHED_FIFO` 85 | the stick read | 57 / 61 | 111 / 125 | 151 / 168 | 209 / 250 | 1 |

In all sixteen release-build runs, about 34,456 periods a deck each: no underrun and no stream
error by the program's counts, at two periods as at four, with idle decks.

With the decks playing. `--play` takes a path relative to the stick's root, and given one the
program loads and plays; each run below was checked first by the program's own counts
(`disk.loads` equal to the lanes asked for, none refused). A six-minute file streamed from the
stick, `--lanes=N` playing it on N lanes of each deck, 100 s a run, 34,456 periods a deck. The
block column is the program's mean time from its device having room to its write returning.

| Buffer | Lanes a deck | A block | The interrupt and its thread | Median | 99th percentile | Worst | Underruns in the run |
|---|---|---|---|---|---|---|---|
| 4 periods | 1 | 186 us | Core 0, `SCHED_FIFO` 50: as shipped | 55 / 54 | 148 / 146 | 478 / 340 | 0 |
| 4 periods | 1 | 188 us | Core 3, `SCHED_FIFO` 85 | 55 / 55 | 71 / 70 | 114 / 99 | 0 |
| 4 periods | 4 | 611 us | Core 0, `SCHED_FIFO` 50: as shipped | 57 / 57 | 152 / 154 | 600 / 380 | 0 |
| 4 periods | 4 | 618 us | Core 3, `SCHED_FIFO` 85 | 56 / 55 | 76 / 73 | 129 / 141 | 0 |
| 2 periods | 1 | 186 us | Core 0, `SCHED_FIFO` 50: as shipped | 55 / 55 | 145 / 149 | 391 / 500 | 0 |
| 2 periods | 1 | 188 us | Core 3, `SCHED_FIFO` 85 | 55 / 55 | 72 / 70 | 141 / 124 | 0 |
| 2 periods | 4 | 609 us | Core 0, `SCHED_FIFO` 50: as shipped | 58 / 56 | 157 / 154 | 652 / 609 | 0 |
| 2 periods | 4 | 620 us | Core 3, `SCHED_FIFO` 85 | 87 / 57 | 158 / 77 | 352 / 144 | 0 (two on deck 1, and one block of 2,697 us, at the moment the interrupt was moved, before the run) |
| 4 periods | 8 on deck 1, deck 2 idle | 1,176 us | Core 0, `SCHED_FIFO` 50: as shipped | 57 / 386 | 149 / 492 | 459 / 824 | 0 |
| 4 periods | 8 | about 1,100 us | Core 0, `SCHED_FIFO` 50: as shipped | 61 / 62 | 162 / 165 | 386 / 1,257 | one in its first 12 s, then the program faulted 30 s into the run |
| 4 periods | 8, a core a deck (the archived deck project's trial: deck 2's thread on core 2) | 1,097 / 1,122 us | Core 0, `SCHED_FIFO` 50: as shipped | 60 / 69 | 157 / 181 | 613 / 801 | none by 14 s; the program faulted 57 s into the run (19,641 periods) |
| 2 periods | 8, a core a deck | 1,101 / 1,130 us | Core 0, `SCHED_FIFO` 50: as shipped | 62 / 65 | 167 / 172 | 648 / 1,046 | none by 14 s; the program faulted 55 s into the run (18,844 periods) |

| Reading | |
|---|---|
| With decks playing, the wake is what it is with idle decks, at four periods and at two | the wake path does not depend on what a deck renders |
| Two periods a buffer held with one lane and with four lanes a deck playing, on both settings, 100 s each | a buffer of two periods is within reach for a load that fits the core |
| A deck's block is about 140 us a lane: 186 us for one, about 610 for four, about 1,100 for eight. Eight lanes on one deck cost the same with the other deck idle, and the same from a 60 s file that is wholly resident with the disk thread quiet (1,091 to 1,133 us, `disk.pages` standing still) | it is neither the two decks waiting for each other nor the stick being read. It is the deck's tempo: the 440 Hz file, played by the program on deck 1 and read back from the DSP's record output, is 440.435 Hz (1.00099 of the file's; the clocks' own difference is 0.000008), so every lane reads between two frames of its track for each output frame, which the archived deck project measured for its engine alone at about 130 us a lane against 76 at a tempo of exactly 1. The tempo comes from the deck's slider, which does not rest at the program's centre value |
| With the archived deck project's hold of a centred slider at a tempo of exactly 1 (both decks then report 1,000,000 parts in a million), the same loads cost 122 us for one lane a deck, 368 for four and 691 for eight: about 81 us a lane on a deck thread's own 41 | the tempo was the whole of the difference, and eight lanes a deck at a tempo of 1 are 1.4 ms of work a 2.9 ms period for both decks. A deck being played is seldom at exactly 1, so the between-frames cost above is the one to plan on |
| With the archived deck project's lanes then reading a run of frames from the arena at a time (its `975e2b82`), at a tempo of exactly 1: 81 us for one lane a deck, 198 for four and 345 for eight, about 38 us a lane | the lanes' part is halved again; eight lanes a deck at rest are 0.7 ms of work a 2.9 ms period for both decks. Off a tempo of 1 with this change is not read yet |
| Both deck threads share core 3 at one priority, so a deck woken while the other renders waits for it: the idle deck beside eight lanes waits 386 us at the median | two decks of eight lanes are 2.2 ms of work in a 2.9 ms period on one core; four and four (1.2 ms) held |
| An instance playing eight lanes on each deck ended by itself in all three of its traced runs, 50 to 75 s after its start: on the shared core at four periods, and with a core a deck at four periods and at two, with no underrun counted and no frame late on the display when last read. Run by hand with its output kept, the same program ends 48 s after its start with a segmentation fault and exit status 134, at about the moment its 511 MiB arena is first full of the sixteen lanes' pages; its unstripped build faults at the same point and names the place: the disk thread, in the arena's first eviction (`arena.zig`, `evict` from `take`) | it was a fault in the deck program (the disk thread's stack overrun by a copy of the arena's page table; fixed in the archived deck project and shown fixed on the unit: an instance 150 s old and eight traced ones past the fill), not the core the decks share and not the kernel |
| Moving the interrupt and its thread's priority while decks play costs a late period: the program's longest wait reads 4 to 5 ms afterwards, and at two periods with four lanes it was two underruns | the supervisor makes the setting at start, before anything plays |

After the eight-and-eight instance ended, every start of the program refused its loads
(`disk.loads` 0) until the stick was unmounted by hand with the program held: an instance that
ends without unmounting leaves a mount the next does not take up (a fault of the archived deck project's program, the record).
Runs of that sitting made before this was seen had idle decks and are not in the table.

Eight lanes a deck with the program's fault fixed (the archived deck project's `c0bb9b04`), on both layouts: the
decks sharing core 3, and the archived deck project's trial with deck 2's thread on core 2. A block is about 1,160 to
1,210 us on each deck (1,769 us worst outside the moments the interrupt was moved); every
instance played all sixteen lanes for its whole run, past its arena's fill, and none ended by
itself. The display's late count stayed 0 in all eight.

| Layout | Buffer | The interrupt and its thread | Median | 99th percentile | Worst | Underruns in the run |
|---|---|---|---|---|---|---|
| Shared core | 4 periods | Core 0, `SCHED_FIFO` 50: as shipped | 60 / 218 | 161 / 335 | 460 / 622 | 0 |
| Shared core | 4 periods | Core 3, `SCHED_FIFO` 85 | 57 / 304 | 83 / 409 | 651 / 1,020 | 0 |
| Shared core | 2 periods | Core 0, `SCHED_FIFO` 50: as shipped | 59 / 58 | 160 / 153 | 608 / 390 | 0 |
| Shared core | 2 periods | Core 3, `SCHED_FIFO` 85 | 101 / 57 | 212 / 84 | 523 / 319 | 2 (and 7 at the moment the interrupt was moved) |
| A core a deck | 4 periods | Core 0, `SCHED_FIFO` 50: as shipped | 59 / 61 | 157 / 169 | 641 / 433 | 0 |
| A core a deck | 4 periods | Core 3, `SCHED_FIFO` 85 | 56 / 62 | 76 / 105 | 127 / 150 | 0 |
| A core a deck | 2 periods | Core 0, `SCHED_FIFO` 50: as shipped | 59 / 62 | 152 / 172 | 484 / 687 | 0 |
| A core a deck | 2 periods | Core 3, `SCHED_FIFO` 85 | 58 / 57 | 139 / 88 | 207 / 154 | 0 (4 at the moment the interrupt was moved) |

With a core a deck, deck 2's figures are over the last 22,297 periods of each run: the trace
buffer for its core was left small and lost the first 12,159.

| Reading | |
|---|---|
| On the shared core the deck that is woken second waits for the first to finish its 1,160 us: the times above are to the thread first running, and in the four-period runs deck 2's median is 218 to 304 us for that reason | which deck waits depends on how the two links' periods fall against each other in that start |
| The shared core carried eight and eight (2.3 ms of work a 2.9 ms period) at four periods with no underrun, and at two periods as shipped with none; at two periods with the interrupt on that same core above the decks it took two | at the heaviest load the interrupt's thread on the decks' one core is one thing too many at two periods |
| A core a deck with the interrupt on core 3 above the decks is the best of the eight: no underrun in the run at either buffer, the worst wake 127 to 207 us | the layout for eight lanes a deck, and for two periods |


| Reading | |
|---|---|
| As it is, with nothing beside the program the worst wake is 239 to 262 us, a tenth of a 128-frame period (2,902 us). With a stick being read it is 767 us, a quarter of a period, and one period in a hundred waits 350 us: the SDMA interrupt's thread stands behind the USB controller's on core 0, at the same priority (interrupt to its thread running: 303 us at the 99th percentile, 723 us worst) | four periods hold either way with idle decks (no underrun in any run); what is left of a period for rendering is what the stick takes away |
| With the interrupt on core 3 and its thread above the deck threads, a stick being read moves the worst wake from about 100 us to about 250 us; as shipped it reaches 945 us, a third of a period | the audio core does not share the USB controller's turn |
| On core 0 the tail is the interrupt's thread waiting its turn. From the interrupt to its thread running: 18 us median either way; at priority 50, 102 to 104 us at the 99th percentile and 136 to 197 us worst; at 85, 46 us and 79 us. Other interrupt threads share the core and the default priority | a priority above them shortens it |
| On core 3 below the deck threads' priority, every period costs two more switches: the woken deck thread pre-empts the interrupt's thread, waits for the stream's lock that thread still holds, and runs again when it lets go. The median is 40 us worse, the tail better than core 0's | the interrupt on the audio core is only worth having with its thread above the deck threads |
| On core 3 above the deck threads the median is core 0's and the worst is half of it, at both periods; with a stick read beside it the worst is a third of core 0's and the 99.9th percentile 165 us against about 500 | the best of the four, and by more under load |

Not measured: runs of minutes; two periods with the stick's device read beside playing decks;
eight lanes a deck with a slider off its hold after the archived deck project's run-at-a-time reads; a traced
two-period run on the shared core at that new lane cost.
None of them holds anything up: the interrupt's core and its thread's priority are decided
(core 3, above the deck threads) and set at start by the supervisor at run time
(`/proc/irq/<n>/smp_affinity_list`, the scheduler's call: zlktr-xz's [supervisor](../../../../../zlktr-xz/docs/components/supervisor/spec/README.md#the-start), its start's step 8);
nothing in the tree states them. The buffer the program asks for is the program's to choose
from the tables above.

## Limits and budgets

| Quantity | Value | Source |
|---|---|---|
| Sample rate | 44,100 Hz | the DSP |
| Smallest period | 8 frames by the driver's limits. The wake from the device took at most 385 us as shipped and 945 us with a stick read beside it; what buffer the program can keep with every lane playing is **to measure** | `audio.wake-path` |
| Smallest buffer | 2 periods | the dmaengine PCM |
| SSI FIFO | 15 words; a DMA request at 8 free (transmit) or 8 held (receive) | `fsl_ssi.c` |
| The deck's use today | 128-frame periods, 2 a buffer: 5.8 ms (`config.audio.periods`; two with the whole program running is unproven there) | zlktr-xz's audio.md; the archived deck project's program used 4 a buffer, 11.6 ms (the record) |
| A clock taken as stopped | 8 of the stream's periods without a period interrupt, found within 12; a blocked read or write waits 16 at least | `d810.c`: `D810_CLOCK_PERIODS`, `_LOOK`, `_WAIT` |

## How it is checked

| Check | Shows |
|---|---|
| `xz/drivers.py` at the build, its `drivers.json` read by the emulator case `drivers.release` | the tree's `pioneerdj,d810` node has its driver in the release kernel |
| The kernel's emulator cases `sound.*` (`xzemu`, [emu-cases](../../kernel/notes/emu-cases.md)), a raw-ioctl stream of the test root's `xzt` against the machine's far end: on key `667da93315fd`, 2026-12-03, all four passed | the card binds as `ALPHATHETA,D810` with two playback devices and the record input; S24_LE, two channels, 44,100 Hz, 1,024 x 4: on each link the frames written reach the far end in order, none missing (18,655 and 18,630 of 22,050 before the close, the rest left in the buffer); the far end's count on the record input read back two a frame, the right word one past the left; with `clock-1` held the writer is told `ESTRPIPE` and the driver says once `Deck 1 Playback: no period for 186 ms: the link's clock has stopped` |
| On the unit, with the generic codecs (before `d810.c`) | the card binds; both links take silence alone and together with no underrun and one SDMA interrupt a period ([kernel spec](../../kernel/spec/README.md#how-it-is-checked)); the program's two deck threads took every period for 39 s with the test tone (the archived deck project's audio.md) |
| On the unit, with `d810.c` (2026-11-20, key `a897c633fe69`, the utility image by kexec, RAM only) | the card binds with the codec's two DAIs and no sound line at warning level or above; the program plays both devices (`RUNNING`, `S24_LE`, 44,100 Hz, 2 channels, the test build's 1,024 x 4); device 1 has its capture substream and it reads; each of the three streams takes 44,100 Hz, `S24_LE`, 2 channels and refuses eight wrong requests (three rates, three formats, two channel counts) with `EINVAL`; the read-back, the clock and the register rows above |
| In the emulator (xz-emu's machine has the SSIs, the audio mux and SDMA since its `3f6dbb1`, built from [notes/ssi-model.md](../notes/ssi-model.md); this tree's emulator tree turns the card on) | first boot, 2026-11-20, a trial build of that tree (key `edfd323a876b`) with the archived deck project's utility root: the card binds as on the unit, the only card, with no sound line at warning level or above; the program's two playback streams run; the SSIs' and the audio mux's registers read the unit's values to the bit; no `Timeout waiting TX FIFO filling` and no `restart cyclic channel`; each of the three streams takes the one legal request and refuses the eight wrong ones; the record capture, beside the program playing 440 Hz at 0.5 on deck 1, reads 440.000 Hz at 0.25 on both channels with the top byte zero, everything else 118 dB down; the model counts no access the drivers make outside its registers and refuses none (the three it has no register for come from reading an SSI's regmap file in debugfs). The program had one underrun a deck in four minutes on a host at load 7 |
| the archived deck project's whole emulator check with the card on (2026-11-21, key `c64586d01592`, the archived deck project's `audio-ssi-capture` at `472ec498`, QEMU `47bd4eb726bf`; host load 5.5 as the deck's machine started, 3.3 as recovery's did) | 321 cases passed and none failed, exit 0, its cases that read what the program played from the far end's capture among them (they are the archived deck project's: its documents say what each shows). Handed over to the archived deck project's Orchestrator |
| In the emulator, a link's clock stopped (2026-11-20, key `69cd70ed3166`, the archived deck project's utility root with its program held off; a raw-ioctl player that polls and a reader that blocks, the model's `clock-1` and `clock-2` held and let go over QMP; host load 5 to 8) | no line about the watch at warning level or above. Deck 1 playback at 128 x 4, its clock held for 8 s: the poll returns `POLLOUT` and `POLLERR`, the write `ESTRPIPE` (86), the stream reads `SUSPENDED`; a prepare each second succeeds, takes four periods and is suspended again 25 to 28 ms after its start, seven times; with the clock back the next prepare has one underrun 8 ms in and then plays to the end. Deck 2 playback the same with its own clock, and the record capture beside it at 1,024 x 8, its reader blocked in the kernel, is told `ESTRPIPE` too (it was told `EIO` before the driver set the wait). One log line an event: `Deck 1 Playback` and `Deck 2 Playback` at 24 ms, `Record Capture` at 186 ms, none for the retries. A writer stopped for a second is told `EPIPE` (32) and a prepare plays on, as were two underruns the host's load caused: an underrun is still an underrun. The model counts no access it refuses |
| On the unit, a link's clock stopped (2026-11-22: kernel key `781726468ef7`, the utility image of the archived deck project's main `883a6465` by kexec; the archived deck project's program running as it does by itself, 1,024 x 4 on both links; the audio mux's port for SSI1, then SSI2, given its clocks from SSI3's port, which carries none, for 9 s and given them back: `PTCR1` 0x94800800 to 0xb5800800 and back, `PTCR2` 0xa5000800 to 0xb5800800 and back) | deck 1: the stream `SUSPENDED` within 0.3 s of the write, the kernel's line `Deck 1 Playback: no period for 186 ms` 185 ms after it and the program's own (`audio: deck-1: its link's clock has stopped`) 16 ms later; the program's retries a second apart each suspended again; 0.44 s after the port was given back the program's `its link's clock is back` and the pointer moving at the link's rate. Deck 2 the same, with the record capture read beside it by a reader blocked in the kernel at 1,024 x 8: `Record Capture` and `Deck 2 Playback` found 16 ms apart, the reader told `ESTRPIPE`, not `EIO`. The program counts one clock stop a deck and no underrun; no sound line at warning level or above |
| the archived deck project's emulator check, its stopped-clock case (the archived deck project's main `7b2724ff`, kernel key `781726468ef7`; as its Audio/Deck position reports it: a whole check of 340 passed and none failed) | the program takes the signal and no longer infers a stopped clock: with `clock-1` held at 1,024 x 4 deck 1 says the stop once, stays in place silent, prepares once a second and plays again by itself after the release, while deck 2 carries every frame |

## Decisions

| Decision | Because |
|---|---|
| The DSP has a codec driver of ours, though it has nothing to control | the generic route cannot say what the links are. `simple-audio-card` takes one codec a link, so a transmitter stub leaves the record output without a stream; and the stubs accept every rate and format while `fsl_ssi` as clock slave accepts a continuous range, so a wrong request was played at the DSP's clock instead of refused. The driver is tables, one check and the watch on the streams' pointers |
| One codec device with a DAI a link, not a device a link | it is one DSP; the cell says which link |
| Capture is stated on link 1 only | link 0's receive pad is drawn "(NC)", ending at a test point (MAIN 7/15). The tree states the board |
| Two channels exactly | `fsl_ssi` changes the SSI's mode for one channel; the links are stereo |
| The format's inversion and clock roles are checked by the codec | they are facts of the DSP, and a wrong card should fail at probe, not play noise |

## Gaps

| Gap | Task |
|---|---|
| Clicks and pops at the outputs on warm events (2026-12-05, 2027-01-01; the whole path, and what on it moves when: [outputs.md](outputs.md)). The causes in the SoC's hands are found and their changes built: the links' pads through a restart, a stream's end, a panic, the lights at a program's end and the DSP's reset before the mute at a power-off. Left: the loader taking the pads off first thing after a reset (xz-uboot); the deck program's own stop and start (zlktr-xz); one reading on the unit, a receiving pad's control register after a warm reset | `audio.outputs-transients` |
| The wake from the device is measured over 100 s a run; runs of minutes, and three cases at the archived deck project's newer lane cost, are named as not measured ([The wake from the device](#the-wake-from-the-device)). They need the unit with its owner at it and decide nothing that is waiting | |
