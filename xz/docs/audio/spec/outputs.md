# The outputs: what passes sound, and when

The path from the SoC's audio pads to the sockets, what opens and closes it, and what on it moves
at a start, a stop, a reset and a power-off. Where a statement comes from is marked: the service
manual's schematics (SM), the stock firmware of the power controller and the mixer's
microcontroller (FW), the DSP's program (DSP), the stock host program (HOST), the parts' data
sheets (DS), the SoC's reference manual (RM), our own source (SRC) and the emulator (EMU). What was
read on a unit says so, with its date.

One line mutes every output, and only the power controller drives it. Once it is open, no frame closes
it short of the machine's power-down ([the mute](../../mculink/spec/power-controller.md#the-mute)). A
restart of the program or the kernel is therefore made with the outputs open, and whatever moves on the
path is heard. The stock software never restarts warm: each of its starts follows a supply-on, with the
outputs closed for at least 12 s (HOST; FW).

## The path

| Element | Driven by | At power-on | What changes it | |
|---|---|---|---|---|
| The decks' data lines (`AUD3`, `AUD5`) | the SoC | inputs, a 100k pull-up: the DSP reads -1 at 24 bits | the audio mux, the streams | RM |
| Bit clock 2.8224 MHz, word clock 44.1 kHz | the DSP | none until it runs | the DSP's reset; an SoC pad driving the same net | SM |
| Master clock 22.5792 MHz | a crystal on the audio board | runs with the 12 V supply | the supply alone | SM |
| The DSP | the mixer's microcontroller: its reset, program and parameters | in reset | that microcontroller's start and its standby request | FW |
| Channels 1 and 2's source, in the DSP | the mixer's microcontroller, from byte 1 bits 6 and 7 of its frame | the SoC's link | [the source change](../../mculink/spec/mixer.md#the-source-change) | FW; DSP |
| The converters: AK4458 (master, booth, send), AK4384 (headphones) | reset by the DSP; two tables written over I2C by the mixer's microcontroller, 10 ms after the DSP answers and again if that answer is lost and returns ([its states](../../mculink/spec/mixer.md#its-states)) | powered down | the DSP's reset; loss of their clocks | FW; SM |
| The master attenuator, analogue: 0, -6, -12 dB | the mixer's microcontroller, two pins, byte 6 bits 5 and 4 | | that field; 3 leaves it | FW; SM |
| The output amplifiers | none | on with the supply | the supply | SM |
| A transistor to ground on each output, after its coupling capacitor | `ERP_xAMUTE`, from the power controller | closed: muted | that line; for the master its level knob too; the circuit itself, from a capacitor of its own, when the mains goes | SM |

There is no relay. A second input mutes the master alone: a comparator on its level knob at the least.

**The clocks are one net.** One pin of the DSP feeds the converters' buffers and the SoC's pads. On the
word clock the DSP comes to the common point through 44 ohm, and the SoC through 22 ohm and its pad's
own resistance (SM; the pads' supply is 3.3 V, MAIN 4/15). With an SoC pad driving the net high, the
DSP's low rests at 1.6 V or more by these resistances, near the buffers' threshold, so the converters
would lose a valid word clock: worked out, not measured. The AK4384 wants every clock while it runs;
the AK4458 clicks at a stop of its master clock, its reset and its power-down even with zero data, and
asks for a mute outside the chip (DS). What the loss of the word clock alone sounds like, neither says.

**The supply is one source.** A 12 V converter feeds everything; two switches split it into the branch
of the master, booth and send amplifiers and the converters, and that of the lights, the display, the
SoC and the headphone amplifier's converter. A third, always on, has the power controller and the
mute's circuit, which so hold the outputs closed with the main supply off. No regulator is shared
between the lights and the master output, and the 12 V source and the ground are (SM).

## What moves while the outputs are open

| # | What moves | When | What is heard of it | Kept from moving by |
|---|---|---|---|---|
| 1 | the SoC drives the DSP's clocks and deck 1's data | from a reset until the next kernel's audio mux probe, unless the kernel before took the pads off at its shutdown; in recovery, which has no such probe, until its pin controller's, which rests them | the mux's port put to its default on a running system gave single samples of up to about full scale at the DSP's output (unit, 2027-01-01). The converters' loss of clock would not be visible there | the pads off at the kernel's shutdown; no output driver on the six pads that receive; the loader's first code, which takes all eight off ([the links through a restart](README.md#starting-and-stopping-against-stock)) |
| 2 | the lights and displays switch on together | the program's start | recorded as a pop (the owner, 2026-12-05) | the program: it darkens nothing at its stop, and at a start the groups rise one after another once the streams run. The cause is the reading below |
| 3 | the backlight | off and on with the kernel alone: the kernel keeps the picture and the light when a program ends ([between programs](../../kernel/spec/README.md#between-programs)), until row 4's shutdown; on at the first program's start (SRC) | silent going off together with the lights, and silent coming on with the deck lights dark (2026-12-05, a handful of starts). Going off by itself was not compared | coming on: it rises from 0, last of the groups. Going off at a program's end: it does not. Going off with the kernel: nothing |
| 4 | the backlight and the 12 key lights on the SoC's own lines, off | the kernel's shutdown, 29.5 and 29.7 ms after an ordered restart is asked (EMU) | not compared | nothing |
| 5 | the lights the power controller holds, off | the next kernel's first frame to it, 0.65 s into it (unit, 2027-01-01) | not compared | nothing |
| 6 | the master attenuator | a warm start that sends the default before the saved setting (SRC; FW) | a step of up to 12 dB, when the saved one is not 0 dB | the program sends 3, as it is, until the saved setting is read or a hand sets it. A cold start sends 0 dB at once, behind the closed mute |
| 7 | the DSP is put in reset, and the converters with it | 82 ms after the mixer's standby request (FW), which is made only if a program wrote to the mixer since the kernel's start: in recovery the supply takes them | the converters' click (DS) | the power-off's order: the power controller's last frame first, the requests 10 ms after a transfer has carried it |
| 8 | a stream stops at whatever sample it has | a program killed or hung (SRC) | a step of that level | the stream's end in an even ramp, for a stream that asks for it |
| 9 | the last buffer repeats | a panic, for the 10 s to its restart (EMU) | both decks' last 5.8 ms, over and over | the transmitters off from the panic's notifiers. A kernel dead with its interrupts off still repeats it until the watchdog's reset |

**What stands, 2027-01-02.** The kernel's parts of 1 and 3, and 7, 8 and 9, are in this kernel and pass the
emulator's cases ([the audio spec](README.md#starting-and-stopping-against-stock),
[the kernel's](../../kernel/spec/README.md#how-it-is-checked), [mculink](../../mculink/spec/README.md)). The loader's part of 1 (xz-uboot) and the program's, 2, 6, its
part of 3 and its asking for 8 (zlktr-xz), are written and not on their projects' main. Of these only the
pads' release at the kernel's shutdown has run on the unit (key `01f713c1`); pops were still heard at
restarts with it ([the audit](../../mculink/notes/power-controller-audit.md#the-click-at-a-boot)). The
rest has not.

### The lights at a start

What makes that sound is taken to be the supply, by elimination. It was not measured.

| Step in the path | At a program's start | By |
|---|---|---|
| The streams, the DSP | not it | its output stayed at exactly zero over four stops and starts of the program (unit, 2027-01-01, key `8ca49764`) |
| The converters' registers, reset and clocks | do not move | FW: written after the DSP's start, and the DSP keeps running |
| The attenuator | did not move | the builds compared on 2026-12-05 send the same default |
| The mute | does not move | FW |
| The supply and the ground | move | the deck lights, key lights, backlight and jogs' displays switch on within about 150 ms |

Each half alone was silent on 2026-12-05: the backlight and the streams with the deck lights dark, and
the deck lights 5 s later. Together they popped. What limits the reading: the zero was read on another
day and kernel than the starts that popped; the same loads switched off together were silent, so their
switching on matters, perhaps by its inrush, and not the size of the step alone; the starts compared
were a handful; how the supply reaches an output is not shown, and no drawing or firmware says how
large the dip is. A probe on the 12 V line and an output during such a start would prove it or end it.

## A power-off, in stock and here

Stock asks six parts at once (the mixer, both jogs, both USB managers, its settings' writer) and sends
the power controller its last frame when all have answered, with no limit of its own on the wait and
one of 90 s in a USB manager (HOST). Its DSP goes into reset 82 ms after the request. So with a drive
in, stock too can reset its DSP with the outputs open. Here the outputs close first, 8 ms after the
last frame, and the supply stays 310 ms more, in which the mixer and the jogs are asked.

## Gaps

| Gap | What would settle it |
|---|---|
| The dip of the 12 V line as the lights come on | a probe on it and on an output |
| The boot ROM's time after a reset, when the two data pads are still on the links | the time from a reset to the loader's first code |
| Whether a warm reset keeps the pads' control registers, which row 1's six pads rest on | those registers read at the audio mux probe after one |
| Whether the backlight, and the lights, are heard going off by themselves (rows 3 to 5) | an output over an ordered restart |
| That the source change is silent at the outputs | the DSP's record output over one |
