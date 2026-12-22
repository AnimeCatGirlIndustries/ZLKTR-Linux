# A link whose clock has stopped: why the program is told as it is

Agreed with the archived deck project's Audio/Deck position, whose deck threads were the users then (2026-11-20). Built:
the rule itself is the spec's
([A link whose clock has stopped](../spec/README.md#a-link-whose-clock-has-stopped)), and this
note keeps why it is that rule and what was not chosen. Task: `audio.clock-stopped`. The
kernel's side came with the emulator's SSI model, which can stop a link's clock; the program's
side was the archived deck project's change after it (its main `7b2724ff`), which deleted what the program inferred.
The user now is zlktr-xz's program, which takes the same signal: a suspended stream is
prepared again ([its audio.md](../../../../../zlktr-xz/docs/components/deck/spec/audio.md#what-the-device-says)).

## Why

The DSP drives both links' clocks. If it stops them (the DSP reset, its microcontroller
restarting it, a fault), the SSI stops moving samples and no SDMA period interrupt comes: the
stream stays `RUNNING` with its pointer standing still, and nothing told the program. A
deck thread inferred it: its device gave no room for eight periods (23 ms at 128 frames), and
none at a second look, and the deck gave its device up
(the archived deck project's `docs/components/deck/spec/audio.md`, Faults). What
Audio/Deck asked for: the waiter woken, a state and an error that are not an underrun's, the
time stated, and a way back when the clock returns.

## What can know

No driver sees the DSP's clock: the codec has no register and no line, and the SSI as clock
slave has no interrupt for a clock that is absent. What does show is the pointer: while the
clock runs it moves once a period, at the period interrupt
([spec](../spec/README.md#the-card)). So the detector is a watch on a running stream's pointer,
fed by time. It lives in the codec driver (`d810.c`), whose DAI is told when each stream starts
and stops.

## What it replaces in the program

| Before | With the signal |
|---|---|
| "No room for eight periods, and none at a second look: the link's clock stopped" (`config.audio.device_wait_periods`), after which the deck gives its device up for good | the wait returns `POLLERR` and the write says `ESTRPIPE`: the deck's state says the device is suspended, it is counted and said once, and the deck prepares and tries again once a second until it plays, which it says once. `EPIPE` and everything else stay as they are |
| The deck's wait for its device has a time-out that is a deadline on the link's clock | gone with the inference, not kept as a guard: the driver's eight periods are the deadline |

## Considered and not proposed

| Signal | Why not |
|---|---|
| `XRUN`, as the kernel's own period watchdog would give | it is the underrun's state and error: the program could not tell a late deck from a dead clock |
| `DISCONNECTED` | it is final: every later call fails and only closing and opening the device comes back from it |
| A control element with an event | a second descriptor in each deck's ring for something the stream's own state can carry |

## How it is checked

| Where | How |
|---|---|
| The unit | the DSP's clock cannot be stopped from the SoC, but its way in can: the audio mux's port for the SSI is given its clocks from a port that carries none while a stream runs, and back, one register write each way, in RAM: run, [spec](../spec/README.md#how-it-is-checked) |
| The emulator | the model holds a link's clock and lets it go by a property of the machine: run, [spec](../spec/README.md#how-it-is-checked) |

## What Audio/Deck settled

| Question | Answer |
|---|---|
| Before the emulator's SSI model, or with it | with it: a signal the emulator cannot produce is code its check never runs, and two ways of knowing would stand for good. The program's inference and its second look were deleted by the archived deck project's change that takes the signal |
| Eight of the stream's own periods, or a fixed time | the stream's periods; a fixed time is wrong for one of the program's two builds whichever is picked |
| After `ESTRPIPE` | the deck prepares and retries by itself, once a second: a DSP its microcontroller restarted is the case that comes back |
| Is `tstamp` enough to state the time | yes; no count |
