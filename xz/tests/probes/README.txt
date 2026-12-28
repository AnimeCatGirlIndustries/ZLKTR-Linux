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
    The link driver's mute call on /dev/mcu-erp: 1 up (stock's running frame), 0 down (the wound-down
    frame), state = what was last asked (-1 nothing since binding). The frame asked for stays on the link
    after the tool exits. /dev/mcu-erp must be free: the deck program held.

pace-run.sh OUT SECONDS LABEL=PERIOD_US[:grid|:least] ...
    One run of the gated links' pacing measurement (the mculink spec, "The jogs' rate is ours to choose"),
    in the unit's shell with the deck program running: sets each named link's period and form, binds those links
    again so that their first-transfers records begin with the run, waits, and leaves in OUT the processor
    times, the interrupts and each link's counts before and after, and the records; prints the kernel's
    share of the processors and each link's transfers a second. The spacing is read from a record on the
    host: uv run --project xz python -m xzemu.pace OUT/jog-l.first 24  (the read length: mixer 56, a jog 24).
    It writes /sys/kernel/debug/mculink/LABEL.period (microseconds) and LABEL.grid; on a kernel without
    them only a period of 0 is taken, which measures the driver as it is. Run on an emulated machine (2026-12-27: no pace, a grid,
    a least interval, refused, stopped halfway); not yet on the unit.
