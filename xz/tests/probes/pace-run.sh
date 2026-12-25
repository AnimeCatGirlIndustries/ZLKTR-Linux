#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# One run of the gated links' pacing measurement (the mculink spec, "The jogs' rate is ours to
# choose"), on the unit, in its shell (BusyBox).
#
#   pace-run.sh OUT SECONDS LABEL=PERIOD_US ...
#   e.g.  pace-run.sh /tmp/pace-1000 60 mixer=1000 jog-l=1000 jog-r=1000
#
# Sets each named link's period (0: none, as the driver runs today), binds those links again so
# that their first-transfers records begin with the run, waits SECONDS, and leaves in OUT the
# kernel's processor times, interrupts and each link's counts before and after, and the
# records. Read the records with `python -m xzemu.pace OUT/LABEL.first READ_LENGTH`.
#
# The period file, /sys/kernel/debug/mculink/LABEL.period in microseconds, is the interface the
# pacing change is proposed to give (mculink.gated-pace); it does not exist yet. Without it a
# period of 0 is the only one this takes, which measures the driver as it is.
set -eu

[ $# -ge 3 ] || { echo "usage: pace-run.sh OUT SECONDS LABEL=PERIOD_US ..." >&2; exit 2; }
out=$1 seconds=$2
shift 2
dbg=/sys/kernel/debug/mculink
mkdir -p "$out"
mountpoint -q /sys/kernel/debug || mount -t debugfs none /sys/kernel/debug

spi_of() {  # the SPI device whose tree node has this label
    for d in /sys/bus/spi/devices/*; do
        [ -e "$d/of_node/label" ] || continue
        [ "$(tr -d '\0' < "$d/of_node/label")" = "$1" ] && { basename "$d"; return 0; }
    done
    return 1
}

snapshot() {  # $1: before or after
    cat /proc/uptime > "$out/uptime.$1"
    grep '^cpu' /proc/stat > "$out/stat.$1"
    cat /proc/interrupts > "$out/interrupts.$1"
    for label in $labels; do
        cat "/sys/class/misc/mcu-$label/stats" > "$out/$label.stats.$1"
    done
}

labels=
for arg in "$@"; do
    label=${arg%%=*} period=${arg#*=}
    spi_of "$label" > /dev/null || { echo "no link labelled $label" >&2; exit 1; }
    if [ -e "$dbg/$label.period" ]; then
        echo "$period" > "$dbg/$label.period"
    elif [ "$period" != 0 ]; then
        echo "$dbg/$label.period is not there: this kernel takes no period" >&2
        exit 1
    fi
    echo "$period" > "$out/$label.period"
    labels="$labels $label"
done

# bound again with the program running: it opens its nodes again within a second
devs=
for label in $labels; do devs="$devs $(spi_of "$label")"; done
for d in $devs; do echo "$d" > /sys/bus/spi/drivers/mculink/unbind; done
for d in $devs; do echo "$d" > /sys/bus/spi/drivers/mculink/bind; done
tries=50
for label in $labels; do
    until [ -e "/dev/mcu-$label" ]; do
        tries=$((tries - 1))
        [ "$tries" -gt 0 ] || { echo "/dev/mcu-$label did not come back" >&2; exit 1; }
        sleep 0.1
    done
done

snapshot before
sleep "$seconds"
snapshot after
for label in $labels; do
    cat "$dbg/$label.first" > "$out/$label.first"
done

# the kernel's share of the processors over the run, and each link's transfers a second
awk 'FNR == 1 && /^cpu / { u = $2 + $3; s = $4 + $7 + $8; w = $6; t = 0; for (i = 2; i <= 9; i++) t += $i;
         if (n++) printf "system %.1f%% iowait %.1f%% user %.1f%%\n", 100 * (s - s0) / (t - t0), 100 * (w - w0) / (t - t0), 100 * (u - u0) / (t - t0);
         s0 = s; w0 = w; u0 = u; t0 = t }' "$out/stat.before" "$out/stat.after"
t0=$(cut -d' ' -f1 "$out/uptime.before") t1=$(cut -d' ' -f1 "$out/uptime.after")
for label in $labels; do
    awk -v l="$label" -v dt="$(awk -v a="$t0" -v b="$t1" 'BEGIN { print b - a }')" '
        { for (i = 1; i < NF; i += 2) v[FNR == NR, $i] = $(i + 1) }
        END { printf "%s period-us %s a-second %.1f", l, p, (v[0, "transfers"] - v[1, "transfers"]) / dt
              printf " bad-check %d stalled %d errors %d\n", v[0, "bad-check"] - v[1, "bad-check"], v[0, "stalled"] - v[1, "stalled"], v[0, "errors"] - v[1, "errors"] }
    ' p="$(cat "$out/$label.period")" "$out/$label.stats.before" "$out/$label.stats.after"
done
echo "records and counts in $out"
