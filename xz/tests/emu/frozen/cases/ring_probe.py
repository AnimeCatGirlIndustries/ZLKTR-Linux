# SPDX-License-Identifier: GPL-3.0-only
"""Ring probe: what the utility kernel does with the ring calls the program's threads are
designed around, measured by the deck's own probe (docs/components/deck/spec/runtime.md, The
ring probe): a message from one pinned thread's ring to another's arrives whole and in order;
a playback device waited for in a ring and written without waiting takes every period on the
calling thread. What a full ring and a write issued through the ring do is reported, not
required: the design is chosen from those lines, and what they showed is in that section.
The machine is emulated: this settles how the calls behave, not how long they take. The
program is held for the case: each of the card's devices has one playback stream.

Then the two decks' threads as designed (`--both=A,B`): a thread a link at the audio
thread's priority, both writing at once. Each layout must end by itself with every period
of both links accounted for: a thread at a real-time priority that held a general core
would stop the run, which is what this is here to catch."""
import re


def fields(line):
    return {k: int(v) for k, v in re.findall(r"([a-z-]+) (\d+)(?= |$)", line.split(": ", 1)[1])} if line else {}


def run(m):
    with m.program_held("ring probe"):
        status, out = m.ssh("ring-probe")
        lines = {l.split(":")[0]: l for l in out.splitlines() if ": " in l}
        m.check(f"ring probe: it ran to the end (exit status {status})", status == 0 and "ring-probe" in lines)

        msg = fields(lines.get("msg"))
        m.check(f"ring probe: messages between two pinned threads' rings arrive whole and in order ({lines.get('msg', 'no line')})",
                bool(msg) and msg["received"] == msg["sent"] and msg["refused"] == 0 and msg["out-of-order"] == 0 and msg["wrong"] == 0)

        full = fields(lines.get("full"))
        m.check(f"ring probe: every message to a ring nobody reads is taken or refused, none lost ({lines.get('full', 'no line')})",
                bool(full) and full["taken"] + full["refused-overflow"] + full["refused-other"] == full["sent"]
                and full["delivered"] == full["taken"])

        line = lines.get("pcm wait-then-write", "")
        threads = re.search(r"threads (\d+) (\d+)$", line)
        w = fields(line)
        # an underrun is the writer being late, which on the emulator says nothing: it is counted
        # with the periods taken, and what must not happen is a write that found no room after
        # the wait said there was, a part of a period, or any other error
        m.check(f"ring probe: a device waited for in the ring and written directly takes a whole period at every wake, with no new thread ({line or 'no line'})",
                bool(w) and bool(threads) and w["whole"] + w["underrun"] == w["periods"] and w["whole"] > 0
                and w["short"] == 0 and w["again"] == 0 and w["other"] == 0 and threads[1] == threads[2])

        for name in ("pcm ring-write non-blocking", "pcm ring-write blocking"):
            m.check(f"ring probe: reported, not required: {lines.get(name, name + ': no line')}", name in lines)

        # the two decks' threads on one general core together, and on a general core each;
        # ten seconds a layout. A command started over SSH is in the supervisor's `system`
        # group, whose cores are 0 and 1, so the program's cores 2 and 3 cannot be asked for
        # here: on those the probe runs unpinned, which says nothing
        for cores in ("1,1", "0,1"):
            status, out = m.ssh(f"timeout 30 ring-probe --both={cores}")
            both = [fields(l) for l in out.splitlines() if l.startswith("pcm both, stream")]
            told = "; ".join(l for l in out.splitlines() if l.startswith("pcm both")) or "no line"
            m.check(f"ring probe: both links at once, threads on cores {cores}, ends by itself with every period accounted for"
                    f" (exit status {status}; {told})",
                    status == 0 and len(both) == 2
                    and all(b.get("periods", 0) > 0 and b["whole"] + b["underrun"] == b["periods"]
                            and b["short"] == 0 and b["again"] == 0 and b["other"] == 0
                            and b["pinned"] == 1 and b["fifo"] == 1 for b in both))

        # the test tone through the deck thread's write path: every period taken, nothing
        # refused; what it sounds like is the unit's to show
        status, out = m.ssh("timeout 30 ring-probe --tone=0")
        line = next((l for l in out.splitlines() if l.startswith("tone, stream 0")), "")
        t = fields(line.split(" for ", 1)[1] if " for " in line else "")
        m.check(f"ring probe: the test tone on deck 1's link, every period taken (exit status {status}; {line or 'no line'})",
                status == 0 and bool(t) and t.get("periods", 0) > 0 and t["whole"] + t["underrun"] == t["periods"]
                and t["short"] == 0 and t["again"] == 0 and t["other"] == 0)

        # the read-back: a tone a channel on a deck's link while the card's capture is
        # recorded. The capture is the mixer DSP's record output, on device 1: the two decks'
        # frames, each at half, summed, the top byte of each word zero. With the program held
        # the other deck is silent, so each channel comes back in its own place at its own
        # pitch and half its level.
        for stream in (0, 1):
            status, out = m.ssh(f"timeout 30 ring-probe --readback={stream},1")
            line = next((l for l in out.splitlines() if l.startswith(f"readback, stream {stream}")), "")
            got = re.findall(r"(left|right) ([0-9.]+) Hz peak ([0-9.]+) of full scale \(0x([0-9a-f]{8})\)", line)
            want = {"left": (440.0, 0.25), "right": (660.0, 0.125)}
            m.check(f"ring probe: deck {stream + 1}'s two tones come back from the record input each in its channel, "
                    f"at its pitch and half its level (exit status {status}; {line or 'no line'})",
                    status == 0 and len(got) == 2 and "write SUCCESS" in line and "read SUCCESS" in line
                    and all(abs(float(hz) - want[name][0]) < 2 and abs(float(peak) - want[name][1]) < 0.01
                            for name, hz, peak, _ in got))

        # the audio clock as a deck reports it: the device's pointer and the kernel's stamp
        # after every write, a line each. The pointer never goes back, the stamps go on, and
        # over the run the two move at the device's rate
        status, out = m.ssh("timeout 30 ring-probe --edges=0,3 && cat /tmp/edges.txt")
        line = next((l for l in out.splitlines() if l.startswith("edges, stream 0")), "")
        rows = [tuple(int(x) for x in l.split()) for l in out.splitlines() if re.fullmatch(r"\d+ \d+ \d+ \d+", l)]
        # the longest stream of the run: on a loaded host the probe's 128-frame period underruns,
        # and each recovery is a prepare that starts another stream's count
        streams = {}
        for r in rows:
            streams.setdefault(r[1], []).append(r)
        run = max(streams.values(), key=len) if streams else []
        frames = run[-1][2] - run[0][2] if run else 0
        ns = run[-1][3] - run[0][3] if run else 0
        back = [(a, b) for a, b in zip(run, run[1:]) if b[2] < a[2] or b[3] < a[3]]
        ordered = not back
        m.check(f"ring probe: the device's pointer and its stamp after every write, a line each: in order, and at the device's rate "
                f"(exit status {status}; {line or 'no line'}; {len(rows)} lines in {len(streams)} streams, the longest {len(run)}: {frames} frames in {ns // 1000} us, "
                f"{frames * 1e9 / ns if ns else 0:.0f} a second; {len(back)} steps back, the first {back[:2]})",
                status == 0 and len(run) > 20 and ordered and ns > 0 and abs(frames * 1e9 / ns - 44100) < 44100 * 0.02)
