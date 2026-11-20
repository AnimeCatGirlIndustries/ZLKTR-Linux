# A link whose clock has stopped: what the program is told

Agreed with xzii's Audio/Deck position, whose deck threads are the users (2026-11-20). Not
built: the [spec](../spec/README.md) says what the card does today. Task: `audio.clock-stopped`.
It lands with xzii's side in one change, since it replaces what the program infers today, and
it waits for the emulator's SSI model (`audio.ssi-model`): while the emulator's card is
`snd-aloop` the check could not produce the signal, and the program's own inference would have
to stay beside it.

## Why

The DSP drives both links' clocks. If it stops them (the DSP reset, its microcontroller
restarting it, a fault), the SSI stops moving samples and no SDMA period interrupt comes: the
stream stays `RUNNING` with its pointer standing still, and nothing tells the program. Today a
deck thread infers it: its device gives no room for eight periods (23 ms at 128 frames), and
none at a second look, and the deck gives its device up
([xzii's audio.md](../../../../../xzii/docs/components/deck/spec/audio.md), Faults). What
Audio/Deck asked for: the waiter woken, a state and an error that are not an underrun's, the
time stated, and a way back when the clock returns.

## What can know

No driver sees the DSP's clock: the codec has no register and no line, and the SSI as clock
slave has no interrupt for a clock that is absent. What does show is the pointer: while the
clock runs it moves once a period, at the period interrupt
([spec](../spec/README.md#the-card)). So the detector is a watch on a running stream's pointer,
fed by time. It lives in the codec driver (`d810.c`), whose DAI is told when each stream starts
and stops.

## The contract

| Piece | Rule |
|---|---|
| The watch | one a running stream (deck 1 playback, deck 2 playback, the record capture), armed when the stream starts and gone when it stops for any reason. It looks every four periods of that stream, from a work item on a general core, never on the audio core |
| Stopped | the stream is `RUNNING` and its pointer has not moved for eight of its periods (23 ms at 128 frames, 186 ms at 1,024): the stream's own periods, since what is counted is period interrupts that did not come. Eight is one named constant in the driver. Found between eight and twelve periods after the last period interrupt |
| What the stream becomes | `SUSPENDED` (ALSA's state for "the hardware is not there for now"), by the kernel's own stop: the SSI's direction is switched off as at any stop |
| The waiter | woken at once: a `poll` for room returns with `POLLERR` beside `POLLOUT` (`POLLIN` for capture), as ALSA does for any state that is not running |
| A write or a read after it | `ESTRPIPE` (86), where an underrun or overrun is `EPIPE` (32). So also the delay and sync calls |
| The mapped status | `state` reads `SUSPENDED` (7); `tstamp` is the last period interrupt's time: when the clock was last seen |
| The way back | `SNDRV_PCM_IOCTL_PREPARE`, as after an underrun: the stream is `PREPARED` and starts at its start threshold. If the clock is still stopped it runs for eight periods and is `SUSPENDED` again. Nothing says "the clock is back" by itself: nothing in the SoC can see it without a stream running. The deck prepares and tries again by itself once a second, silent meanwhile, and nothing above it is asked |
| Said once | one line in the kernel's log an event, at information level: which stream, and for how long the pointer stood |
| The two streams of device 1 | each has its own watch and its own state; one clock drives both, so both are found within the same four periods |
| An underrun | unchanged: `XRUN`, `EPIPE`. A stream that is not `RUNNING` is not watched |

## What it replaces in the program

| Today | Then |
|---|---|
| "No room for eight periods, and none at a second look: the link's clock stopped" (`config.audio.device_wait_periods`), after which the deck gives its device up for good | the wait returns `POLLERR` and the write says `ESTRPIPE`: the deck's state says the device is suspended, it is counted and said once, and the deck prepares and tries again once a second until it plays, which it says once. `EPIPE` and everything else stay as they are |
| The deck's wait for its device has a time-out that is a deadline on the link's clock | gone with the inference, not kept as a guard: the driver's eight periods are the deadline |

## Considered and not proposed

| Signal | Why not |
|---|---|
| `XRUN`, as the kernel's own period watchdog would give | it is the underrun's state and error: the program could not tell a late deck from a dead clock |
| `DISCONNECTED` | it is final: every later call fails and only closing and opening the device comes back from it |
| A control element with an event | a second descriptor in each deck's ring for something the stream's own state can carry |

## How it would be checked

| Where | How |
|---|---|
| The unit | the DSP's clock cannot be stopped from the SoC, but its way in can: the audio mux's port for the SSI is pointed away by one register write while a stream runs, and back. The stream must go `SUSPENDED` within twelve periods, the waiter wake, the write say `ESTRPIPE`, and `PREPARE` bring it back once the port is restored. A register write on the unit, in RAM, under the unit lease |
| The emulator | when the machine has an SSI model that can stop its clock (`audio.ssi-model`) |

## What Audio/Deck settled

| Question | Answer |
|---|---|
| Before the emulator's SSI model, or with it | with it: a signal the emulator cannot produce is code its check never runs, and two ways of knowing would stand meanwhile. The program's inference and its second look are deleted in the same change |
| Eight of the stream's own periods, or a fixed time | the stream's periods; a fixed time is wrong for one of the program's two builds whichever is picked |
| After `ESTRPIPE` | the deck prepares and retries by itself, once a second: a DSP its microcontroller restarted is the case that comes back |
| Is `tstamp` enough to state the time | yes; no count |
