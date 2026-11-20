# A link whose clock has stopped: what the program is told

A proposal to xzii's Audio/Deck position, whose deck threads are the users. Not built and not
agreed: the [spec](../spec/README.md) says what the card does today. Task: `audio.clock-stopped`.
It lands with xzii's side in one change, since it replaces what the program infers today.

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

## The contract proposed

| Piece | Rule |
|---|---|
| The watch | one a running stream (deck 1 playback, deck 2 playback, the record capture), armed when the stream starts and gone when it stops for any reason. It looks every four periods of that stream, from a work item on a general core, never on the audio core |
| Stopped | the stream is `RUNNING` and its pointer has not moved for eight of its periods (23 ms at 128 frames, 186 ms at 1,024). Found between eight and twelve periods after the last period interrupt |
| What the stream becomes | `SUSPENDED` (ALSA's state for "the hardware is not there for now"), by the kernel's own stop: the SSI's direction is switched off as at any stop |
| The waiter | woken at once: a `poll` for room returns with `POLLERR` beside `POLLOUT` (`POLLIN` for capture), as ALSA does for any state that is not running |
| A write or a read after it | `ESTRPIPE` (86), where an underrun or overrun is `EPIPE` (32). So also the delay and sync calls |
| The mapped status | `state` reads `SUSPENDED` (7); `tstamp` is the last period interrupt's time: when the clock was last seen |
| The way back | `SNDRV_PCM_IOCTL_PREPARE`, as after an underrun: the stream is `PREPARED` and starts at its start threshold. If the clock is still stopped it runs for eight periods and is `SUSPENDED` again; a deck retries at its own pace. Nothing says "the clock is back" by itself: nothing in the SoC can see it without a stream running |
| Said once | one line in the kernel's log an event, at information level: which stream, and for how long the pointer stood |
| The two streams of device 1 | each has its own watch and its own state; one clock drives both, so both are found within the same four periods |
| An underrun | unchanged: `XRUN`, `EPIPE`. A stream that is not `RUNNING` is not watched |

## What it replaces in the program

| Today | Then |
|---|---|
| "No room for eight periods, and none at a second look: the link's clock stopped" (`config.audio.device_wait_periods`) | the wait returns `POLLERR` and the write says `ESTRPIPE`: the deck gives the device up with that reason, or prepares and tries again |
| The deck's wait for its device has a time-out that is a deadline on the link's clock | the time-out is the driver's; the deck's linked time-out can be a guard against a driver that says nothing, or go |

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

## Open, for Audio/Deck

| Question | |
|---|---|
| The emulator's card is `snd-aloop`, which this driver does not serve, so there the program's own inference would have to stay until the SSI model exists: two ways for a while, against the rule of one. Is the signal worth having before the model, or do the two land together | |
| Eight periods of the stream's own period: right, or a fixed time whatever the period | |
| After `ESTRPIPE`, does the deck prepare and retry, or give the device up as today and leave the retry to something above it | |
| Is `tstamp` standing at the last period interrupt enough to state the time, or is a count wanted in the status | |
