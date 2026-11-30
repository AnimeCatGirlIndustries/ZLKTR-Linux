# SPDX-License-Identifier: GPL-3.0-only
"""Probing: the utility kernel can be looked inside without a rebuild. A kprobe event placed on
a kernel function's entry counts the calls a command makes, through tracefs, and the kernel
goes on; the function tracer and the real-time latency tracers are offered."""

TRACING = "/sys/kernel/tracing"
# a kernel function every read passes through. Not every function's entry can take a kprobe:
# on this Thumb-2 kernel a probe on an entry that begins with a 16-bit push of some register
# lists (do_sys_openat2's) panics in kprobes' emulation of the push (docs/components/kernel/spec)
FUNCTION = "ksys_read"
# the command whose reads are counted: BusyBox's dd reads with read(), where its cat may copy
# by sendfile and read nothing; and only dd's own events are counted, not whatever else reads
# meanwhile (an earlier form counted every read in the window and passed on others' reads)


def run(m):
    _, tracers = m.ssh(f"mountpoint -q {TRACING} || mount -t tracefs nodev {TRACING}; cat {TRACING}/available_tracers")
    offered = tracers.split()
    m.check(f"probing: tracefs offers the function tracer and the latency tracers ({' '.join(offered)})",
            all(t in offered for t in ("function", "osnoise", "timerlat")))
    rc, out = m.ssh(f"cd {TRACING} && echo 'p:xzprobe {FUNCTION}' > kprobe_events && echo > trace && "
                    "echo 1 > events/kprobes/xzprobe/enable && "
                    "for i in 1 2 3 4 5; do dd if=/proc/version of=/dev/null bs=64 count=1 2>/dev/null; done; "
                    "echo 0 > events/kprobes/xzprobe/enable; grep -c '^ *dd-[0-9]* .*xzprobe:' trace; "
                    "echo '-:xzprobe' >> kprobe_events; grep -c xzprobe kprobe_events")
    words = out.split()
    m.check(f"probing: a kprobe event on {FUNCTION} records the reads of five commands, and is removed again ({' '.join(words)})",
            rc != 255 and len(words) == 2 and words[0].isdigit() and int(words[0]) >= 5 and words[1] == "0")
