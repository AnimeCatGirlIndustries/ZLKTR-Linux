#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# One run of the gated links' pacing measurement (the mculink spec, "The jogs' rate is ours to
# choose"), on the unit, in its shell (BusyBox), with the deck's program running.
#
#   pace-run.sh OUT SECONDS LABEL=PERIOD_US[:FORM] ...
#   e.g.  pace-run.sh /tmp/pace-1000 60 mixer=1000:grid jog-l=1000:grid jog-r=1000:grid
#
# LABEL is mixer, jog-l or jog-r. FORM is grid (marks a period apart, a late start made up) or
# least (no sooner than a period after the last start); a period other than 0 needs one.
#
# Sets each named link's period (0: none, as the driver runs today; a period stands for its
# label through a binding), binds the link again so that its first-transfers record begins
# with the run and holds paced transfers only, waits SECONDS, and leaves in OUT the kernel's
# processor times, interrupts and each link's counts before and after, the period each link
# says it has, and the records. Read a record on the host with
# `python -m xzemu.pace OUT/LABEL.first READ_LENGTH`. The period stays as set when the run ends,
# until the next boot; a run that stops before its end sets its links back to none. OUT/paces
# has the pace of all three links, those not named too.
#
# The files are /sys/kernel/debug/mculink/LABEL.period (microseconds) and LABEL.grid (1 a grid, 0
# a least interval), of the trial kernel (mculink.gated-pace). Without them a period of 0 is the
# only one this takes, which measures the driver as it is.
#
# Only the three gated links are taken: binding the power controller's link again on a running
# unit would take away its node, the switch the supervisor reads and the power key.
set -eu

[ $# -ge 3 ] || { echo "usage: pace-run.sh OUT SECONDS LABEL=PERIOD_US[:grid|:least] ..." >&2; exit 2; }
out=$1 seconds=$2
shift 2
case "$seconds" in ''|*[!0-9]*|0*) echo "SECONDS is a whole number of seconds, 1 or more" >&2; exit 2 ;; esac
# the utility image's root has links to only some of BusyBox's tools: the rest by BusyBox itself
for tool in awk basename cat cut grep mkdir mount sleep tr; do
    command -v "$tool" > /dev/null && continue
    rc=0
    busybox "$tool" --help > /dev/null 2>&1 || rc=$?
    [ "$rc" -ne 127 ] || { echo "no $tool here, and no BusyBox that has it" >&2; exit 1; }
    eval "$tool() { busybox $tool \"\$@\"; }"
done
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
    label=${arg%%=*} period=${arg#*=} form=none
    case "$period" in *:*) form=${period#*:} period=${period%%:*} ;; esac
    case " $named " in *" $label "*) echo "$label is named twice" >&2; exit 2 ;; esac
    named="$named $label"
    case "$label" in
        mixer|jog-l|jog-r) ;;
        *) echo "$label is not a gated link (mixer, jog-l, jog-r)" >&2; exit 2 ;;
    esac
    case "$period" in ''|*[!0-9]*) echo "$label: a period is microseconds, 0 for none" >&2; exit 2 ;; esac
    # the driver's own limit
    { [ ${#period} -le 6 ] && [ "$period" -le 100000 ]; } || { echo "$label: a period is 100000 us at the most" >&2; exit 2; }
    case "$period:$form" in
        0:none|[1-9]*:grid|[1-9]*:least) ;;
        *) echo "$label: a period is PERIOD_US:grid or PERIOD_US:least, and none is 0 alone" >&2; exit 2 ;;
    esac
done
[ -d /sys/bus/spi/drivers/mculink ] || { echo "no mculink driver here: this runs on the unit" >&2; exit 1; }
[ -d "$dbg" ] || mount -t debugfs none /sys/kernel/debug
[ -d "$dbg" ] || { echo "$dbg is not there: this kernel keeps no first-transfers record" >&2; exit 1; }
mkdir -p "$out"
labels= devs=
for arg in "$@"; do
    label=${arg%%=*} period=${arg#*=} form=0
    case "$period" in *:grid) form=1 ;; esac
    period=${period%%:*}
    dev=$(spi_of "$label") || { echo "no link labelled $label" >&2; exit 1; }
    [ -e "$dbg/$label.first" ] || { echo "$dbg/$label.first is not there" >&2; exit 1; }
    if { [ ! -e "$dbg/$label.period" ] || [ ! -e "$dbg/$label.grid" ]; } && [ "$period" != 0 ]; then
        echo "$dbg/$label.period and .grid are not there: this kernel takes no period" >&2
        exit 1
    fi
    echo "$period" > "$out/$label.period.asked"
    echo "$form" > "$out/$label.grid.asked"
    labels="$labels $label" devs="$devs $dev"
done

# whatever stops the run, no named link is left unbound, nor at a pace whose run did not end
ended=
leave() {
    trap '' INT TERM HUP           # a second signal must not cut this short
    if [ -z "$ended" ]; then
        for label in $labels; do
            [ ! -e "$dbg/$label.period" ] || echo 0 > "$dbg/$label.period" || echo "$label may still have a period" >&2
        done
    fi
    bind_all
}
bind_all() {
    for d in $devs; do
        [ -e "$drv/$d" ] || echo "$d" > "$drv/bind" || echo "$d could not be bound again" >&2
    done
}
trap leave EXIT
trap 'exit 1' INT TERM HUP         # so that a signal leaves by the line above

# the pace first: it stands through the binding, so the record holds no transfer without it
for label in $labels; do
    for what in grid period; do
        [ ! -e "$dbg/$label.$what" ] || cat "$out/$label.$what.asked" > "$dbg/$label.$what"
    done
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
    for what in period grid; do
        if [ -e "$dbg/$label.$what" ]; then
            cat "$dbg/$label.$what" > "$out/$label.$what"
        else
            echo 0 > "$out/$label.$what"
        fi
        [ "$(cat "$out/$label.$what")" = "$(cat "$out/$label.$what.asked")" ] ||
            { echo "$label: asked $what $(cat "$out/$label.$what.asked"), the link says $(cat "$out/$label.$what")" >&2; exit 1; }
    done
done

# the pace of all three, named in this run or not: one set earlier stands beside it
for label in mixer jog-l jog-r; do
    [ ! -e "$dbg/$label.period" ] || echo "$label period-us $(cat "$dbg/$label.period") grid $(cat "$dbg/$label.grid")"
done > "$out/paces"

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
        END { printf "%s period-us %s grid %s a-second %.1f", l, p, g, (v[0, "transfers"] - v[1, "transfers"]) / dt
              printf " bad-check %d stalled %d errors %d\n", v[0, "bad-check"] - v[1, "bad-check"], v[0, "stalled"] - v[1, "stalled"], v[0, "errors"] - v[1, "errors"] }
    ' p="$(cat "$out/$label.period")" g="$(cat "$out/$label.grid")" "$out/$label.stats.before" "$out/$label.stats.after"
done
ended=1
echo "records and counts in $out; the pace of every gated link:"
cat "$out/paces"
