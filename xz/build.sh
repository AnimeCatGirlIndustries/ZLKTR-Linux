#!/bin/sh
# SPDX-License-Identifier: GPL-2.0
# The XDJ-XZ's kernels from this tree, in xz/kbuild.Dockerfile's container, as `xzk build` runs it:
#
#   docker run --rm -v <tree>:/src:ro -v <tmp>:/out -v <tree>/build/kobj:/kobj \
#     -e VARIANTS="utility release recovery recovery-stock" -e OUT=/out -e KOBJ=/kobj \
#     <image> sh /src/xz/build.sh
#
# The source is read-only: objects go to $KOBJ/arm-<variant>. Each
# variant's outputs go to $OUT/<variant>/: zImage, config, System.map, version.txt, the unit's
# tree imx6q-xdj-xz.dtb, the emulator's imx6q-xdj-xz-emu.dtb and drivers.json; the utility
# variant's also imx6q-xdj-xz-diagnostic.dtb, imx6q-xdj-xz-emu-diagnostic.dtb and
# imx6q-xdj-xz-emu-display.dtb, the recovery variant's also
# imx6q-xdj-xz-recovery-diagnostic.dtb and imx6q-xdj-xz-emu-recovery-diagnostic.dtb. Every driver is built in; no kernel has module support.
# $OUT/toolchain.txt is the compiler's version line, the same in every variant's config or the
# build fails. Nothing else is written. The variants (xz/README.md):
#   release         xz-common, xz-stock-loader, xz        either loader
#   utility         xz-common, xz, xz-utility             loader B only
#   recovery        xz-common, xz-recovery, xz-recovery-fit   loader B
#   recovery-stock  xz-common, xz-stock-loader, xz-recovery   stock loader A
set -eu
: "${VARIANTS:?name the variants}" "${OUT:?name the output directory}" "${KOBJ:?name the object directory}"
SRC=$(cd "$(dirname "$0")/.." && pwd)
CONFIGS=$SRC/arch/arm/configs
TREES=$SRC/arch/arm/boot/dts/nxp/imx
# The same inputs give the same bytes whoever builds them and whenever: no build host, user,
# time or count of ours in the version line or the modules. Past the v7.3.4 tag the kernel's
# setlocalversion would add "+" to the release when LOCALVERSION is unset: it is set, empty.
export KBUILD_BUILD_USER=xzii KBUILD_BUILD_HOST=xzii KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP='Thu Jan  1 00:00:00 UTC 1970'
export LOCALVERSION=
cd "$SRC"
# the link driver's logic, tested on the host before any kernel is built
zig test drivers/misc/mculink/link.zig --cache-dir "$KOBJ/zig-test" --global-cache-dir "$KOBJ/zig-test"
for variant in $VARIANTS; do
  case "$variant" in
    release)        fragments="xz-common xz-stock-loader xz" ;;
    utility)        fragments="xz-common xz xz-utility" ;;
    recovery)       fragments="xz-common xz-recovery xz-recovery-fit" ;;
    recovery-stock) fragments="xz-common xz-stock-loader xz-recovery" ;;
    *) echo "unknown kernel variant: $variant" >&2; exit 2 ;;
  esac
  export KBUILD_OUTPUT=$KOBJ/arm-$variant
  KO=$KBUILD_OUTPUT
  V=$OUT/$variant
  mkdir -p "$KO" "$V"
  : > "$KO/all.config"
  for f in $fragments; do cat "$CONFIGS/$f.config" >> "$KO/all.config"; done
  # everything not named in the fragments is off
  make ARCH=arm KCONFIG_ALLCONFIG="$KO/all.config" allnoconfig >/dev/null
  # every value asked for is in the final configuration: a =y or a number survived Kconfig, and
  # a =n was not selected back on (the last line naming an option wins, as in allnoconfig)
  dropped=""
  for line in $(grep -oE "^CONFIG_[A-Z0-9_]+=[^ ]+" "$KO/all.config" | awk -F= '{v[$1]=$0} END {for (o in v) print v[o]}'); do
    o=${line%%=*}; v=${line#*=}
    if [ "$v" = n ]; then
      if grep -qE "^$o=(y|m)" "$KO/.config"; then dropped="$dropped $o(on)"; fi
    else
      grep -qx "$line" "$KO/.config" || dropped="$dropped $line"
    fi
  done
  if [ -n "$dropped" ]; then
    echo "$variant: options asked for and not so in the final configuration:$dropped" >&2
    exit 1
  fi
  make ARCH=arm -j"$(nproc)" zImage scripts_dtc
  cp -f "$KO/arch/arm/boot/zImage" "$V/zImage"
  cp -f "$KO/.config" "$V/config"
  # an oops in the release image prints addresses; this turns them back into names
  cp -f "$KO/System.map" "$V/System.map"
  # The deck's trees, compiled here against the kernel's headers with its own dtc: the utility
  # variant's are told so (XZ_UTILITY: its image runs the supervisor's development plan), and
  # both recovery variants compile the recovery sources under the same names
  define=""
  if [ "$variant" = utility ]; then define="-DXZ_UTILITY"; fi
  suffix=""
  case "$variant" in recovery|recovery-stock) suffix="-recovery" ;; esac
  for dts in imx6q-xdj-xz imx6q-xdj-xz-emu; do
    "${CROSS_COMPILE}gcc" -E -P -nostdinc -undef -D__DTS__ $define -x assembler-with-cpp \
      -I "$SRC/include" -I "$TREES" -I "$SRC/scripts/dtc/include-prefixes" \
      "$TREES/$dts$suffix.dts" -o "$KO/$dts.pp.dts"
    "$KO/scripts/dtc/dtc" -q -I dts -O dtb -o "$V/$dts.dtb" "$KO/$dts.pp.dts"
  done
  # The utility variant alone has three more trees, each one of the two above with one thing
  # changed: the diagnostic pair (a shell for init) and the emulator's with the display path on
  more=""
  case "$variant" in
    utility)  more="imx6q-xdj-xz-diagnostic imx6q-xdj-xz-emu-diagnostic imx6q-xdj-xz-emu-display" ;;
    # the recovery variant loader B starts has the recovery trees with a shell for init
    recovery) more="imx6q-xdj-xz-recovery-diagnostic imx6q-xdj-xz-emu-recovery-diagnostic" ;;
  esac
  for dts in $more; do
    "${CROSS_COMPILE}gcc" -E -P -nostdinc -undef -D__DTS__ $define -x assembler-with-cpp \
      -I "$SRC/include" -I "$TREES" -I "$SRC/scripts/dtc/include-prefixes" \
      "$TREES/$dts.dts" -o "$KO/$dts.pp.dts"
    "$KO/scripts/dtc/dtc" -q -I dts -O dtb -o "$V/$dts.dtb" "$KO/$dts.pp.dts"
  done
  make -s kernelversion > "$V/version.txt"
  python3 "$SRC/xz/drivers.py" --json "$V/imx6q-xdj-xz.dtb" "$KO/arch/arm/boot/Image" > "$V/drivers.json"
done
# the compiler, the same in every variant built
toolchain=""
for variant in $VARIANTS; do
  cc=$(grep '^CONFIG_CC_VERSION_TEXT=' "$OUT/$variant/config")
  if [ -n "$toolchain" ] && [ "$cc" != "$toolchain" ]; then
    echo "$variant was built with another compiler: $cc, not $toolchain" >&2
    exit 1
  fi
  toolchain=$cc
done
printf '%s\n' "${toolchain#CONFIG_CC_VERSION_TEXT=}" | tr -d '"' > "$OUT/toolchain.txt"
