# The outputs: what passes sound, and when

The path from the SoC's audio pads to the sockets, what opens and closes it, and what on it moves
at a start, a stop, a reset and a power-off. It holds for the unit as built, by the service
manual's schematics (SM), the stock firmware of the power controller and the mixer's
microcontroller (FW), the DSP's program (DSP), the parts' data sheets (DS) and the reference manual
of the SoC (RM). What was read on a unit says so, with its date.

One line mutes every output, and only the power controller drives it. Once it is open, no frame
closes it short of the machine's power-down ([the mute](../../mculink/spec/power-controller.md#the-mute)).
A restart of the program or the kernel is therefore made with the outputs open, and whatever moves
on the path is heard. The stock software never restarts warm: each of its starts follows a supply-on,
with the outputs closed for at least 12 s.

## The path

| Element | Driven by | At power-on | What changes it | |
|---|---|---|---|---|
| The decks' data lines (`AUD3`, `AUD5`) | the SoC | inputs, a 100k pull-up: the DSP reads -1 at 24 bits | the audio mux, the streams | RM |
| Bit clock 2.8224 MHz, word clock 44.1 kHz | the DSP | none until it runs | the DSP's reset; an SoC pad driving the same net | SM |
| Master clock 22.5792 MHz | a crystal on the audio board | runs with the 12 V supply | the supply alone | SM |
| The DSP | the mixer's microcontroller: its reset, program and parameters | in reset | that microcontroller's start and its standby request | FW |
| Channels 1 and 2's source, in the DSP | the mixer's microcontroller, from byte 1 bits 6 and 7 of its frame | the SoC's link | [the source change](../../mculink/spec/mixer.md#the-source-change) | FW; DSP |
| The converters: AK4458 (master, booth, send), AK4384 (headphones) | reset by the DSP; registers written once by the mixer's microcontroller, 10 ms after the DSP answers | powered down | the DSP's reset; loss of their clocks | FW; SM |
| The master attenuator, analogue: 0, -6, -12 dB | the mixer's microcontroller, two pins, byte 6 bits 5 and 4 | | that field; 3 leaves it | FW; SM |
| The output amplifiers | none | on with the supply | the supply | SM |
| A transistor to ground on each output, after its coupling capacitor | `ERP_xAMUTE`, from the power controller | closed: muted | the power controller alone | SM |

There is no relay. A second input mutes the master alone: a comparator on its level knob at the least.

**The clocks are one net.** One pin of the DSP feeds the converters' buffers and the SoC's pads.
On the word clock the DSP comes to the common point through 44 ohm, and the SoC through 22 ohm and
its pad's own resistance (SM; the pads' supply is 3.3 V, MAIN 4/15). An SoC pad that drives the net holds
it near the buffers' threshold, and the converters lose a valid word clock. The AK4384 wants every clock while
it runs; the AK4458 clicks at a stop of its master clock, its reset and its power-down even with
zero data, and asks for a mute outside the chip (DS). What the loss of the word clock alone sounds like, neither says.

**The supply is one source.** A 12 V converter feeds everything; two switches split it into the branch of the
master, booth and send amplifiers and the converters, and that of the lights, the display, the SoC and
the headphone amplifier's converter. So no regulator is shared between the lights and the master output, and the 12 V source
and the ground are (SM).

## What moves while the outputs are open

| # | What moves | When | What is heard of it | Kept from moving by |
|---|---|---|---|---|
| 1 | the SoC drives the DSP's clocks and deck 1's data | from a reset with no shutdown before it, to the next kernel's audio mux probe | unit, 2027-01-01: single samples of up to about full scale at the DSP's output. The converters' loss of clock is not visible there | the pads off at the kernel's shutdown; no output driver on the six pads that receive; the loader's first code, which takes all eight off ([the links through a restart](README.md#starting-and-stopping-against-stock)) |
| 2 | the lights and displays switch on together | the program's start | recorded as a pop (the owner, 2026-12-05) | the program: nothing goes dark at a stop, and at a start the groups rise one after another once the streams run. The cause is the reading below |
| 3 | the backlight switches | every end of the program, when the display is released; the next start | with the lights, see 2. It was silent going off together with the lights and coming on with the deck lights dark (2026-12-05, a handful of starts). Going off by itself was not compared | rising from 0, last of the groups |
| 4 | the master attenuator | a start that sends the default before the saved setting | a step of up to 12 dB, when the saved one is not 0 dB | the program sends 3, as it is, until the saved setting is read |
| 5 | the DSP is put in reset, and the converters with it | 82 ms after the mixer's standby request | the converters' click (DS) | the power-off's order: the power controller's last frame first, the requests 10 ms after a transfer has carried it |
| 6 | a stream stops at whatever sample it has | a program killed or hung | a step of that level | the stream's end in an even ramp |
| 7 | the last buffer repeats | a panic, for the 10 s to its restart | both decks' last 5.8 ms, over and over | the transmitters off from the panic's notifiers |

The kernel's own, 1, 5, 6 and 7, are in [the audio spec](README.md#starting-and-stopping-against-stock) and
[mculink](../../mculink/spec/README.md). The order the program keeps at its start and its stop is its
project's (zlktr-xz); rows 2, 3 and 4 hold from its quiet starts and stops on.

### The lights at a start

What makes that sound is the supply, by elimination. It was not measured.

| Step in the path | At a program's start | By |
|---|---|---|
| The streams, the DSP | not it | its output stayed at exactly zero over four stops and starts of the program (unit, 2027-01-01, key `8ca49764`) |
| The converters' registers, reset and clocks | do not move | FW: written once after the DSP's start; the DSP keeps running |
| The attenuator | did not move | the builds compared on 2026-12-05 send the same default |
| The mute | does not move | FW |
| The supply and the ground | move | the deck lights, key lights, backlight and jogs' displays switch on within about 150 ms |

Each half alone was silent on 2026-12-05: the backlight and the streams with the deck lights dark, and the deck
lights 5 s later. Together they popped. What limits the reading: the zero was read on another day and kernel
than the starts that popped; the same loads switched off together were silent, so it is their
switching on that counts, the inrush and not the size of the step; the starts compared were a handful; and how large the dip is, no drawing or
firmware says. A probe on the 12 V line and an output during such a start would prove it or end it.

## A power-off, in stock and here

Stock asks six parts at once (the mixer, both jogs, both USB managers, its settings' writer) and sends the power
controller its last frame when all have answered, with no limit of its own on the wait and one of 90 s in a USB manager. Its
DSP goes into reset 82 ms after the request. So with a drive in, stock too can reset its DSP with the
outputs open. Here the outputs close first, 8 ms after the last frame, and the supply stays
310 ms more, in which the mixer and the jogs are asked.

## Gaps

| Gap | What would settle it |
|---|---|
| The dip of the 12 V line as the lights come on | a probe on it and on an output |
| The boot ROM's time after a reset, when the two data pads are still on the links | the time from a reset to the loader's first code |
| Whether a warm reset keeps the pads' control registers, which row 1's six pads rest on | those registers read at the audio mux probe after one |
| That the source change is silent at the outputs | the DSP's record output over one |
