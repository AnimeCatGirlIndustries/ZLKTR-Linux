#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# One run of the gated links' pacing measurement (the mculink spec, "The jogs' rate is ours to
# choose"), on the unit, in its shell (BusyBox), with the deck's program running.
#
#   pace-run.sh OUT SECONDS LABEL=PERIOD_US ...       LABEL: mixer, jog-l or jog-r
#   e.g.  pace-run.sh /tmp/pace-1000 60 mixer=1000 jog-l=1000 jog-r=1000
#
# Sets each named link's period (0: none, as the driver runs today; a period stands for its
# label through a binding), binds the link again so that its first-transfers record begins
# with the run and holds paced transfers only, waits SECONDS, and leaves in OUT the kernel's
# processor times, interrupts and each link's counts before and after, the period each link
# says it has, and the records. Read a record on the host with
# `python -m xzemu.pace OUT/LABEL.first READ_LENGTH`. The period stays as set when the run ends,
# until the next boot.
#
# The period file, /sys/kernel/debug/mculink/LABEL.period in microseconds, is the interface the
# pacing change is proposed to give (mculink.gated-pace); it does not exist yet. Without it a
# period of 0 is the only one this takes, which measures the driver as it is.
#
# Only the three gated links are taken: binding the power controller's link again on a running
# unit would take away its node, the switch the supervisor reads and the power key.
set -eu

[ $# -ge 3 ] || { echo "usage: pace-run.sh OUT SECONDS LABEL=PERIOD_US ..." >&2; exit 2; }
out=$1 seconds=$2
shift 2
case "$seconds" in ''|*[!0-9]*|0*) echo "SECONDS is a whole number of seconds, 1 or more" >&2; exit 2 ;; esac
dbg=/sys/kernel/debug/mculink
drv=/sys/bus/spi/drivers/mculink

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

# the arguments are refused before anything is touched, and what the unit can refuse before a
# link is unbound
named=
for arg in "$@"; do
    label=${arg%%=*} period=${arg#*=}
    case " $named " in *" $label "*) echo "$label is named twice" >&2; exit 2 ;; esac
    named="$named $label"
    case "$label" in
        mixer|jog-l|jog-r) ;;
        *) echo "$label is not a gated link (mixer, jog-l, jog-r)" >&2; exit 2 ;;
    esac
    case "$period" in ''|*[!0-9]*) echo "$label: a period is microseconds, 0 for none" >&2; exit 2 ;; esac
done
[ -d /sys/bus/spi/drivers/mculink ] || { echo "no mculink driver here: this runs on the unit" >&2; exit 1; }
[ -d "$dbg" ] || mount -t debugfs none /sys/kernel/debug
[ -d "$dbg" ] || { echo "$dbg is not there: this kernel keeps no first-transfers record" >&2; exit 1; }
mkdir -p "$out"
labels= devs=
for arg in "$@"; do
    label=${arg%%=*} period=${arg#*=}
    dev=$(spi_of "$label") || { echo "no link labelled $label" >&2; exit 1; }
    [ -e "$dbg/$label.first" ] || { echo "$dbg/$label.first is not there" >&2; exit 1; }
    if [ ! -e "$dbg/$label.period" ] && [ "$period" != 0 ]; then
        echo "$dbg/$label.period is not there: this kernel takes no period" >&2
        exit 1
    fi
    echo "$period" > "$out/$label.period.asked"
    labels="$labels $label" devs="$devs $dev"
done

# whatever stops the run, no named link is left unbound
bind_all() {
    for d in $devs; do
        [ -e "$drv/$d" ] || echo "$d" > "$drv/bind" || echo "$d could not be bound again" >&2
    done
}
trap bind_all EXIT
trap 'exit 1' INT TERM HUP         # so that a signal leaves by the line above

# the period first: it stands through the binding, so the record holds no transfer without it
for label in $labels; do
    [ ! -e "$dbg/$label.period" ] || cat "$out/$label.period.asked" > "$dbg/$label.period"
done
# bound again with the program running: it opens its nodes again within a second
for d in $devs; do echo "$d" > "$drv/unbind"; done
bind_all
tries=100
for label in $labels; do
    until [ -e "/dev/mcu-$label" ]; do
        tries=$((tries - 1))
        [ "$tries" -gt 0 ] || { echo "/dev/mcu-$label did not come back" >&2; exit 1; }
        sleep 0.1 2>/dev/null || sleep 1
    done
done

# read back after the binding: what the link itself says it runs at
for label in $labels; do
    if [ -e "$dbg/$label.period" ]; then
        cat "$dbg/$label.period" > "$out/$label.period"
    else
        echo 0 > "$out/$label.period"
    fi
    [ "$(cat "$out/$label.period")" = "$(cat "$out/$label.period.asked")" ] ||
        { echo "$label: asked $(cat "$out/$label.period.asked") us, the link says $(cat "$out/$label.period")" >&2; exit 1; }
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
