Audio probes for the click/pop sitting, 2026-12-05 (kernel audio session), run on the unit. Static ARM (musl);
built by: zig cc -target arm-linux-musleabihf -static -Os -idirafter include/uapi -o X X.c (silence also -lm). Times printed are CLOCK_MONOTONIC, the kernel log's clock.

silence DEVICE SECONDS [PERIOD_FRAMES] [TONE_HZ [DBFS]]
    Plays S24_LE, 2 channels, 44,100 Hz, 4 periods (default 128 frames) on DEVICE (/dev/snd/pcmC0D0p deck 1,
    pcmC0D1p deck 2). No TONE_HZ: digital silence. With TONE_HZ: a sine at DBFS (default -20), 50 ms fade in
    and out, a period of zeros before the drain, so the tool itself does not click. SECONDS 0: until
    SIGINT/SIGTERM (which fades out too). The deck program must be held: it owns the PCMs.
    e.g.  silence /dev/snd/pcmC0D0p 0 128 440 -20 &     (tone on deck 1 until killed)
          silence /dev/snd/pcmC0D0p 3                    (3 s of silence: the SSI's start and stop alone)

outputs 0|1|state [HOLD_SECONDS]
    The link driver's mute call on /dev/mcu-erp: 1 up (stock's settled frame), 0 down (the unheld
    frame), state = the request's state, bits 0 to 3: asked, sent, the mute open, a warm start. The request
    lasts only while the tool holds the node: at its exit the unheld frame goes out again, so give
    HOLD_SECONDS. /dev/mcu-erp must be free: the deck program held.

pace-run.sh OUT SECONDS LABEL=PERIOD_US ...
    One run of the gated links' pacing measurement (the mculink spec, "The jogs' rate is ours to choose"),
    in the unit's shell with the deck program running: sets each named link's period, binds those links
    again so that their first-transfers records begin with the run, waits, and leaves in OUT the processor
    times, the interrupts and each link's counts before and after, and the records; prints the kernel's
    share of the processors and each link's transfers a second. The spacing is read from a record on the
    host: uv run --project xz python -m xzemu.pace OUT/jog-l.first 24  (the read length: mixer 56, a jog 24).
    The period file it writes (/sys/kernel/debug/mculink/LABEL.period, microseconds) is the interface the
    pacing change is proposed to give and does not exist yet: until it does only a period of 0 is taken,
    which measures the driver as it is. Written 2026-12-25; its syntax and its two reports were checked on
    made-up inputs, and it has not been run on a machine.

mux US COUNT GAP_MS data|clocks|both
    The utility kernel only (/dev/mem), and under the unit's lease.
    Puts the audio mux's port 3 at its reset values for US microseconds, COUNT times, and back (through /dev/mem):
    what the links' lines do in a warm restart while the pads are left on them. "data" puts samples of up to full
    scale on the DSP's input. It sounds at the outputs: levels down. With xzt listen on /dev/snd/pcmC0D1c beside it.

idle SECONDS
    When the mixer's idle flag (its reply's byte 0 bit 3) was down, lows less than 0.3 s apart as one, from
    /dev/mcu-mixer: the deck program held, under the unit's lease. A pulse that lights a meter holds it down for 2.000 s.

start-pulse.py FILE LABEL
    On the host (uv run --project xz python xz/tests/probes/start-pulse.py), on a copy of
    /sys/kernel/debug/mculink/mixer.first: whether the idle flag was down in a start, and until when. No control
    moved, 2.000 s before that end is when the pulse was; a fall of one reply at the start is not such a pulse.
    A start without a fall may still have had one.
