# kernel: spec

## Purpose

The Linux kernel the deck runs: this fork of Linux, branch `xdj-xz/7.3`, which is the upstream
release v7.3.4 with each change of ours as a commit, the XZ's device trees, the configuration
fragments, and the microcontroller link driver ([mculink](../../mculink/README.md)) built in.
It produces, for each variant, the kernel image and the device tree blobs, kept by key in the
kernel store ([xz/README.md](../../../README.md)). Its consumers are the deck's project (xzii),
which pins one build in its `kernel.lock`; the packager and delivery (xzii-services); the
loaders (xz-uboot); and the emulator (xz-emu). They take files from the store by key; nothing
is imported.

## Interfaces

### Source and our changes

| Piece | Where | Rule |
|---|---|---|
| Upstream | tag `v7.3.4` of the Linux stable repository (`origin`) | a new release is one deliberate step: the branch's commits rebased onto the new tag |
| Our changes to upstream code | one commit each on the branch, directly after the tag | each is reviewable on its own and says why in its message |
| What is the deck's alone | the trees in `arch/arm/boot/dts/nxp/imx/`, the fragments in `arch/arm/configs/xz-*.config`, the link driver in `drivers/misc/mculink/`, the build and tools in `xz/` | in their upstream places, so the tree builds the way upstream does |

| Change (commit subject) | What it does | Why |
|---|---|---|
| `drm/imx: ldb: select DRM_DISPLAY_HELPER` | one `select` line in the LVDS option's Kconfig entry | upstream gap: a configuration with the LVDS output and no other display output does not link (`drm_bridge_connector_init` undefined). The i.MX defconfig hides it by enabling other outputs |
| `dmaengine: imx-sdma: ... the ROM scripts, without a warning` | the SDMA probe's line for a node that names no RAM script becomes an information line | the deck uses SDMA for the two SSIs only, on the i.MX6Q ROM scripts, and loads no SDMA firmware (`FW_LOADER` is off): the tree deletes `fsl,sdma-ram-script-name`, and upstream warns at every boot for that. The ECSPIs take no SDMA channel in the tree: on this SoC their transmit script is a RAM script, without which the SPI driver tries DMA and falls back at run time; their frames are 20 to 148 bytes and run by interrupt |
| `spi: imx: a node that names no DMA channel is not asked for one` | the SPI driver's DMA set-up returns before asking for a channel when the node has no `dmas` | the four ECSPIs name no channel (row above); upstream asks anyway and prints "can't get the TX DMA channel!" at error level on each bus at every boot before going on by interrupt. The driver is left as the failed request left it |
| `drm/imx: ipuv3-crtc: turn vblank on only at the enabling commit` | the display controller's driver switches vblanks on in the commit that enables the CRTC, not in every commit | upstream calls `drm_crtc_vblank_on` at every commit, and each call adds one to the vblank count: with a flip a frame the flip event's sequence rose by two a frame on the unit (924 flips, 1846 counts, the interrupt once a frame), so a gap in it no longer meant a frame shown again, which is what the deck program reads from it ([deck display spec](../../../../../xzii/docs/components/deck/spec/display.md)). The emulator's display is another driver and never showed it. With the change the sequence rises by one a flip on the unit ([how it is checked](#how-it-is-checked)) |
| `usb: misc: a driver that releases a TUSB4020B hub configured over SMBus` | a new small I2C driver, `USB_HUB_TUSB4020_SMBUS`, matching `ti,tusb4020b`: at probe and on resume it writes 1 to the hub's Device Status and Command register (0xf8), which clears `cfgActive` | the deck's USB-A hub is strapped for configuration over I2C1 and, by its data sheet, does not connect on its upstream port while `cfgActive` is set; stock clears it from a start-up script, upstream has no driver that does. The hub's reset defaults are kept: the six other registers stock writes are not needed for it to appear |
| `drm/etnaviv: skip the hang check when the hardware finished the job` | the GPU driver's job-timeout handler bails out, before reading any register, when the job's hardware fence is signalled | a job's runtime PM reference is dropped at its completion interrupt, before the scheduler's worker signals the job's own fence; a worker late by more than the 200 ms autosuspend let the handler read the front end of a core whose power domain was off. The evidence is the emulator model's log of two such reads, from `etnaviv_sched_timedout_job`, and the source; no check forces the race (`emulator.gpu-power-order`). On a deck such a read is an access to an unpowered block |

### Configuration

The configuration is built up, not cut down: `make allnoconfig` with our fragments as its
answers, so every option not named in them, or selected by one that is, is off. A fragment
option that does not reach the final configuration stops the build.

| Variant | Fragments | Started by | For |
|---|---|---|---|
| `release` | `xz-common`, `xz-stock-loader`, `xz` | either loader | the deck in use; it keeps the stock loader's tag support while a power-on enters stock loader A (see [What stock loader A still costs](#what-stock-loader-a-still-costs)) |
| `utility` | `xz-common`, `xz`, `xz-utility` | loader B only: larger than the 7 MiB stock loader A reads | the development image: the emulator, and the unit in development. Its trees also carry the supervisor's `dev` word (`XZ_UTILITY` when they are compiled), so the image runs the development plan with SSH |
| `recovery` | `xz-common`, `xz-recovery`, `xz-recovery-fit` | loader B | minimal recovery and debugging, with the console of the boot before kept in the trees' ramoops region (`PSTORE_RAM`) and an early console; the region is fixed at 0x4d000000, 1 MiB, the same in both recovery trees and reserved in loader B's own tree too, about 23 MiB below what B occupies (its page table, framebuffer, code, heap and stack, from about 0x4e700000 up, rewritten every boot) and above where B places a Linux payload (below 0x20000000), so a loader run between a crash and the read leaves it whole. Whether RAM keeps it across the warm and watchdog resets is measured by the first read on the unit; see the [build profile](../../../../../xzii/docs/components/build/spec/README.md#recovery-profile-and-delivery) |
| `recovery-stock` | `xz-common`, `xz-stock-loader`, `xz-recovery` | stock loader A | the same recovery, loader A's fallback, booting recovery's root. It has no early console driver, so its tree's `earlycon` word does nothing there |

Loader B passes the tree in `r2` with no tags, so `xz-common.config` turns the tag support
off (`ATAGS`, `ARM_APPENDED_DTB`, `ARM_ATAG_DTB_COMPAT` as `=n`, which the build checks) and
`xz-stock-loader.config` turns it back on for the two variants loader A starts. Every variant
resets 10 s after a panic or an oops, and keeps a watchdog the loader started alive until init
opens it, for at most 30 s (`WATCHDOG_HANDLE_BOOT_ENABLED`, `WATCHDOG_OPEN_TIMEOUT`): loader B
starts it before it jumps, so a boot that hangs before the supervisor's open is reset and
comes back to loader A.

The utility variant has kexec, for [starting the next kernel from a running one](../../../../../xzii/docs/components/bench/spec/utility-image.md#the-next-kernel-by-kexec). On an SMP ARM kernel Kconfig allows kexec only with suspend support (`SUSPEND`, which brings `PM_SLEEP_SMP` and `HOTPLUG_CPU`), so the utility variant builds with it only as kexec's dependency. Nothing uses it: the deck does not suspend ([the supervisor's Switching off](../../../../../xzii/docs/components/supervisor/spec/README.md#switching-off): with the power switch off the SoC has no supply).

The two cannot drift apart: the utility image is the release image plus the utility fragment,
and the utility fragment adds drivers and inspection only.

What the release fragment holds, by purpose:

| Purpose | Options (prefix `CONFIG_` left off) |
|---|---|
| The image | `THUMB2_KERNEL`, `CC_OPTIMIZE_FOR_SIZE`, `KERNEL_XZ`, `LD_DEAD_CODE_DATA_ELIMINATION`; in `xz-stock-loader.config` only: `ARM_APPENDED_DTB`, `ARM_ATAG_DTB_COMPAT`, `ATAGS` (stock loader A passes tags; the tree is appended and the tags' memory and command line merged in) |
| The SoC | `ARCH_MXC`, `SOC_IMX6Q`, `SMP` with 4 CPUs, `VFP`, `NEON`, `HIGHMEM` (1 GB), the L2 cache and the Cortex-A9 errata, the GPT and TWD timers, CPU frequency (performance governor), thermal, OCOTP, power domains, pin control, GPIO, the UART console, I2C, the PF0100 and the SoC's own regulators, the watchdog, SDMA and the APBH DMA, PWM, the panel's LEDs on GPIO |
| What user space runs on | `ARM_THUMB` (user programs are Thumb-2), `COMPAT_32BIT_TIME` (Zig's standard library and older musl binaries make the 32-bit time calls), `FUTEX`, `EPOLL`, `SIGNALFD`, `TIMERFD`, `EVENTFD`, `SHMEM`, `INOTIFY_USER`, `IO_URING` (in every variant: the supervisor's loop is one ring wherever it is PID 1, recovery included; and the program's ring), ELF and script loaders, an initramfs (gzip), devtmpfs, tmpfs, proc, sysfs |
| Real time and isolation | `PREEMPT_RT` (fully pre-emptible), `HZ_1000`, `HIGH_RES_TIMERS`, `NO_HZ_FULL`, `RCU_NOCB_CPU`, `CPU_ISOLATION`, cgroups: memory, cpusets, CPU, I/O, pids, freezer. `RT_GROUP_SCHED` stays off, and CPU hotplug is off in the release variant: the program's real-time thread and its pinned cores rely on that ([supervisor](../../../../../xzii/docs/components/supervisor/spec/README.md)). The utility variant carries hotplug as kexec's dependency (above); nothing takes a core offline, and a run with a core offline is not a valid check |
| Modules | none: `MODULES` is off in every variant (`xz-common.config`), and the build checks it stayed off. Every driver, the link driver included, is built in |
| Display | `DRM`, `DRM_IMX` with the IPUv3 core, `DRM_IMX_LDB`, `DRM_PANEL_LVDS`, the PWM backlight, built-in `DRM_ETNAVIV` (Vivante, including the GC2000 3D core), 64 MB of CMA. The hardware tree exposes all three cores; the emulator tree disables 3D and vector graphics because those models are absent. No HDMI, TV encoder, parallel display, DSI, frame-buffer emulation or media subsystem |
| Touch | `INPUT_EVDEV`, `TOUCHSCREEN_TSC2007` |
| Sound | `SND_SOC_FSL_SSI`, `SND_SOC_IMX_AUDMUX`, `SND_SIMPLE_CARD`, `SND_SOC_D810` (the sound card: [audio](../../audio/spec/README.md)); `SND_USB_AUDIO` |
| Control protocols | MIDI: `SND_RAWMIDI`, on which sit the USB audio driver's MIDI part (controllers plugged into the deck) and the gadget's MIDI function (the deck as a MIDI device to a computer). Open Sound Control needs no driver: it is UDP, so `INET` with `IP_MULTICAST`, and `IPV6` |
| The microcontroller buses | `SPI_IMX` and the link driver on it, `XZ_MCULINK` ([mculink](../../mculink/spec/README.md)), built in, in `xz-common.config`: every variant has the power controller's link |
| Storage | raw NAND: `MTD_NAND_GPMI_NAND`, `MTD_OF_PARTS` (the tree's `fixed-partitions`; without it the chip is one unpartitioned device, as the emulator's NAND model showed), UBI with fastmap, UBIFS with zstd; `MTD_CMDLINE_PARTS` off (the stock command line's `mtdparts=` must not replace the tree's read-only partitions). USB sticks and SD: SDHCI, SCSI disk, USB storage; MS-DOS and GPT partition tables; exFAT and no other file system for a stick (the owner's decision: one format, with its check tool in the root; a stick in another format is not mounted) |
| USB | ChipIdea host and device with its i.MX attachment (`USB_CHIPIDEA_IMX`) and the MXS PHY; keyboards and mice (`USB_HID`, read through evdev); the gadget through configfs with the HID, MIDI and UAC2 functions |
| Network | `FEC` with a fixed link, IPv4 and IPv6, UNIX and packet sockets. No wireless, no Bluetooth, no CAN |

What the utility fragment adds:

| Purpose | Options |
|---|---|
| The emulator's stand-ins | `VIRTIO_MMIO` with the network and random-number drivers (no input driver: the machine has the deck's own touch controller; no display driver: the machine has the deck's own display path; no loopback card: it has the deck's own sound card, on its SSIs: [audio](../../audio/spec/README.md)). No block driver and no ext4: the emulator's storage is its NAND model, through the release image's drivers |
| The emulator check's tools | `SPI_SPIDEV`, `GPIO_CDEV` (its wire-level part) |
| Looking inside | `DEBUG_FS` (the link counters), `KALLSYMS` with `KALLSYMS_ALL` and `DEBUG_BUGVERBOSE` (names in an oops and for probes), `IKCONFIG_PROC` |
| Probing without a rebuild | `FTRACE` with the function tracer and dynamic ftrace, `KPROBE_EVENTS` and `UPROBE_EVENTS` (kprobes and uprobes placed at run time through tracefs), `PERF_EVENTS`, and the real-time latency tracers `OSNOISE_TRACER` and `TIMERLAT_TRACER`. Development never needs a kernel build to look at a function, an event or a latency. One caution, seen on the emulator: a kprobe on a function's first instruction panics the kernel when that instruction is a 16-bit push of some register lists (`do_sys_openat2`'s), in kprobes' emulation of it; the entries of `ksys_read` and `vfs_read`, and `do_sys_openat2+4`, take a probe. Place a probe past such a push, or use the function tracer |
| Sound, looking inside | `SND_PROC_FS` and `SND_VERBOSE_PROCFS`: a running stream's negotiated format, rate, period, buffer and position in `/proc/asound` |
| Development on the unit | `KEXEC` (and `SUSPEND` as its dependency, above); `I2C_CHARDEV`, for probing a device on an I2C bus that no driver of ours holds; `NVMEM_SYSFS` (the fuse words as a file, read back by the emulator check's `fuses` case) |

Not in either: the BPF system call, debug information, the device mapper. The probing costs
the utility kernel 1.2 MB compressed and 3.7 MB unpacked over the release kernel's 2.7 MB and
6.5 MB, which is why the release kernel has none of it: an oops there prints addresses, and
the release variant's `System.map` from the same build turns them back into names.

### The build

`xz/build.sh`, run in `xz/kbuild.Dockerfile`'s container by `xzk build`
([xz/README.md](../../../README.md) has the commands, the store and the key). The source is
mounted read-only; objects go to `$KOBJ/arm-<variant>/` and outputs to `$OUT/<variant>/`.

A build carries nothing of when, where or by whom it was made, so the same inputs give the same
bytes. Three things hold that, and a change to any of them is a change of key:

| What | Where | Why |
|---|---|---|
| The kernel's build user and host (`xzii`), build count (1) and timestamp (the epoch) are fixed | `xz/build.sh` | the version line reads the same from every build |
| `LOCALVERSION` is set, empty | `xz/build.sh` | past the `v7.3.4` tag the kernel would add `+` to the release; it stays `7.3.4` |
| The container is Debian 13.7 with packages from a dated snapshot (`SNAPSHOT` in the Dockerfile): gcc 14.2.0-19, binutils 2.44-3, Zig 0.17.1 | `xz/kbuild.Dockerfile` | another snapshot is another compiler. The compiler's version line is recorded in the manifest and must be the same in every variant |

No build path reaches the image, so where the object directory is mounted does not matter.

For each variant in `VARIANTS`:

| Step | Output |
|---|---|
| `link.zig`'s host tests, once, before any kernel | the build stops on a failure |
| `allnoconfig` with the variant's fragments as its answers, then the value check: every `CONFIG_X=value` asked for is so in the final configuration, and a `=n` was not selected back on | the build stops on a miss. It has caught `HOTPLUG_CPU` returning through kexec, `PSTORE` needing `MISC_FILESYSTEMS`, and `SERIAL_EARLYCON` reachable only through `SERIAL_IMX_EARLYCON` |
| `zImage` built | `zImage`, `config`, `System.map`, `version.txt` |
| The unit's and the emulator's trees compiled with the kernel's headers and its `dtc`; the utility variant's with `XZ_UTILITY` defined, both recovery variants' from the recovery sources under the same output names | `imx6q-xdj-xz.dtb`, `imx6q-xdj-xz-emu.dtb` |
| The utility variant's two further trees | `imx6q-xdj-xz-diagnostic.dtb`, `imx6q-xdj-xz-emu-diagnostic.dtb` |
| The recovery variant's two further trees | `imx6q-xdj-xz-recovery-diagnostic.dtb`, `imx6q-xdj-xz-emu-recovery-diagnostic.dtb` |
| `xz/drivers.py` on the unit's tree and the uncompressed image | `drivers.json` |

`$OUT/toolchain.txt` is the compiler's version line. No kernel has module support.

### Device trees

In `arch/arm/boot/dts/nxp/imx/`. The recovery trees are these two with `xz-recovery.dtsi`
([Recovery device tree](#recovery-device-tree)).

| File | Root `compatible` | Is |
|---|---|---|
| `imx6q-xdj-xz.dts` | `pioneerdj,xdj-xz`, `fsl,imx6q` | the XZ, on `imx6q.dtsi` |
| `imx6q-xdj-xz-diagnostic.dts`, `imx6q-xdj-xz-emu-diagnostic.dts` | the same | the two trees with a command line that starts a shell (`rdinit=/bin/sh`) instead of the supervisor, the rest as the utility variant's: for packages that test the boot chain's faults. Utility variant only |
| `imx6q-xdj-xz-recovery-diagnostic.dts`, `imx6q-xdj-xz-emu-recovery-diagnostic.dts` | the same | the two recovery trees with the shell's command line (`dev`, no `recovery`, `rdinit=/bin/sh`): for xz-uboot's case of a Linux that starts and then does nothing, and for a shell on the recovery console. Recovery variant only |
| `imx6q-xdj-xz-emu.dts` | the same | the XZ tree as the emulator's machine runs it (see [emulator](../../../../../xz-emu/docs/spec/README.md)). Never for a deck |

What the XZ tree describes, and the binding each part uses:

| Part | Node | Binding and properties that are ours to choose |
|---|---|---|
| Console | `&uart1`, `stdout-path` | 115200 |
| Memory | `memory@10000000` | 1 GiB |
| Microcontrollers | one `mcu@N` per microcontroller under `&ecspi2` to `&ecspi5` | the binding is [mculink's](../../mculink/spec/README.md): a compatible per kind, `label`, and `ready-gpios` or `request-gpios`. ECSPI4 has `cs-gpios` for its two devices; the other three buses have no chip select |
| Sound | `sound`, `audio-codec` (`pioneerdj,d810`), `&audmux`, `&ssi1`, `&ssi2` | `simple-audio-card` named `ALPHATHETA,D810` (card id `ALPHATHETAD810`), two I2S links with the DSP's end as bit-clock and frame master. PCM device 0 is deck 1 (SSI1 through AUD3), device 1 is deck 2 and the DSP's record output (SSI2 through AUD5). The card's contract, the codec driver and the links on the wire: [audio](../../audio/spec/README.md) |
| Display | `panel` (`panel-lvds`), `&ldb`, `backlight` (`pwm-backlight` on PWM1) | 800x480, 30 MHz over 928 x 525 total: 61.58 frames a second (16.24 ms a frame), as the stock system on the unit reports it, 18-bit; brightness 0 to 248, default 159. The LVDS clock's selector is assigned to the video PLL on `&clks` ([board values](../notes/board-values.md), `clk.ldb_di0_parent`): the kernel registers that selector read-only and moves it only while it sets the clocks up, from this assignment, so the tree is the one place it can be chosen. The LVDS driver then asks the selector for seven times the pixel clock, and the request passes up to the PLL |
| Touch | `touchscreen@48` under `&i2c3` | `ti,tsc2007`, the part the unit runs; interrupt `gpio4_14`. On in the emulator's tree too: the machine models the part (xz-emu `eeb815e`), set over QMP; with the pen line as `gpios` the driver reports a reading of Z1 = 0 as its greatest pressure, so a release between its look at the line and its readings gives one report at full pressure before `BTN_TOUCH` 0 (emu, 6 of 10 releases on the model; the unit's event stream around a release is not recorded) |
| Storage | `&gpmi` with fixed partitions | the stock table's fourteen partitions, writable as on the stock kernel; no `nand-on-flash-bbt` |
| Ethernet | `&fec` | RMII, `fixed-link` at 100 Mbit full duplex, the 50 MHz reference clock from the SoC |
| PMIC | `pmic@8` under `&i2c2` | `fsl,pfuze100`; every rail `regulator-always-on` |
| USB | `&usbh1` host, `&usbotg` peripheral; two GPIO hogs hold the hub and redriver resets high; the USB-A hub is a node at 0x44 on `&i2c1` (`ti,tusb4020b`), released onto host 1 by the TUSB4020B driver (above). The emulator's tree disables that node: the machine has no such hub | |
| LEDs | `leds` (`gpio-leds`) | twelve key LEDs and two debug LEDs, `xz:<name>`, off at boot |
| Pins | `&iomuxc` | generated from the stock pad table (below) |
| SD | `&usdhc3` | disabled: the board has no socket |

Where each line and polarity comes from is in the tree's comments and in
[the board's hardware reference](../../../../../xzii/docs/boards/xdj-xz/hardware.md). Three marks are used
in the tree: `stock:` (the vendor's board file or driver), `manual:` (the service
manual), `ASSUMED` (neither; a choice to settle on a unit).

### `xz/pads.py`

Translates a pad table of the stock 3.0.101 board header into mainline pin entries,
matching by register offsets, mux mode and input select, never by name.

```
uv run xz/pads.py <stock kernel tree> <mainline kernel tree> [array]
uv run xz/pads.py <stock kernel tree> <mainline kernel tree> [array] --check <file.dts>
```

`array` defaults to `mx6q_xdj_pads_rev8` (the XZ). Without `--check` it prints
`MX6QDL_PAD_... 0x<config>` lines grouped under the stock comments; a pad the stock table
leaves without pad control comes out as `0x80000000`, a place to fill with the unit's value:
the deck's tree states every pad. With `--check` it exits non-zero unless every pad of the
stock table is in the `.dts` with the same macro and:

| The stock table | The tree |
|---|---|
| gives a value | has the same value, unless the pad is in the tool's `FROM_UNIT` table, where the tree has that value |
| gives none | states a value, with the forced-input bit as the stock table has it. The value is the unit's register, which xzii's `unit_capture/registers/compare_dts.py` holds the built tree against ([board values](../notes/board-values.md#pads-and-gpio)) |

A pad the tree names that is in no stock table also has to state a value.

### `xz/drivers.py`

```
uv run xz/drivers.py [--check] [--json] <tree.dtb> <Image>
```

Compares a compiled tree with a kernel image without booting either: every enabled node
with a `compatible` must have one of its compatible strings in the uncompressed image, or be in the tool's
`NO_DRIVER` table with the reason it needs none. `--check` exits 1 on a device without a
driver or a table entry that is no longer needed; `--json` writes the report the build keeps
as `drivers.json` for each variant.

It proves a driver is present, not that it binds; binding is what the emulator check's
`bound` case shows on the utility kernel. It exists because the release kernel cannot be
booted before the unit.

### Packages

This project packs nothing. xzii-services' `xs package` makes both envelopes from a variant's
files in the store and a root from xzii, and its `docs/packaging.md` owns the formats, the
memory layout, the read limit and the identity rules: a legacy image for stock loader A (the
tree appended to the `zImage`), a FIT for loader B (the kernel, the tree and the root, each
hashed).

### Recovery device tree

Recovery retains the complete board tree and adds `xz-recovery.dtsi`: only the
power MCU remains enabled among the five controllers. The SRC is exposed as a
syscon with a standard `syscon-reboot-mode` child. A named `secondary` RESTART2
request masks GPR10 bit 30 at offset 0x44; it does not write NAND. Config and DT
presence do not qualify the physical warm restart. A recovery arming command and
a complete install/select/reset test are xzii-services' and xz-uboot's (`xs bootloader`,
xz-uboot's `docs/secondary-trial.md`). Both recovery trees reserve the ramoops region
([What loader B hands over](#what-loader-b-hands-over)).

### The command line

Each tree's `/chosen/bootargs` is the whole command line, and the one place it is written:
xzii-services' packager takes it from the packaged tree alone, refuses a spec that names a
command line of its own, and refuses a line with a bare word after `rdinit=` or `init=`. It
passes the tree's words through unchanged and adds `xzii.image=`; loader B adds only
`xzii.source=`. Both words are the supervisor's.
The words `dev`, `emu` and `recovery` are the supervisor's plan words and `rdinit=/init` names
xzii's init: a change to them is made here and in xzii together. Every bare word stands before
`rdinit=`: the kernel hands a word with no `=` that it does not know to init as an argument, and
`rdinit=` discards those collected before it, so a bare word after it changes what init is run
with (a shell given `dev` runs the directory `/dev` as a script and exits). A variant stock loader A
starts is built with `ARM_ATAG_DTB_COMPAT_CMDLINE_EXTEND`: its command line is the tree's
words, then the line loader A passes.

| Words | From | For |
|---|---|---|
| `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 rdinit=/init`, with `dev` before `rdinit=` in the utility variant | the deck's tree | the audio core kept clear. No `ubi.mtd=`: nothing attaches UBI to a NAND partition, since on a deck the settings partition holds the stock volume, which leaves no room for UBI's bad-block reserve, and an attach may erase or scrub blocks. Where saved state lives is not decided |
| the same with `emu` before `rdinit=` | the emulator's tree | the supervisor's [arguments](../../../../../xzii/docs/components/supervisor/spec/README.md#arguments) on the emulator; the check boots it with no `-append`, so the machine starts on these words |
| `console=ttymxc0,115200 earlycon loglevel=7 recovery rdinit=/init`, with `emu` in the emulator's | the recovery trees | the supervisor's recovery plan and the early console |
| `console=ttymxc0,115200 fec_mac=… mtdparts=… consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 …` | stock loader A, from its environment | the stock kernel. Ours takes the console from it. `mtdparts=` is not read (`MTD_CMDLINE_PARTS` is off, so the tree's partitions stand); `fec_mac=`, `ti_tsc=` and `jtag=` are not options of this kernel and reach init's environment, unused |

Loader A's `isolcpus=3` arrives after the tree's and cannot be removed without writing the
unit's environment. The kernel accepts the first `isolcpus=` and turns a later one away
with `Housekeeping: nohz_full= must match isolcpus=` on the console, whether it repeats
the tree's list or not. So the tree decides which cores are isolated, and the warning line
is expected on every start by loader A.

So nothing the deck needs depends on the unit's environment, and nothing has to be written
to the unit's environment for our kernel to start. When the emulator places the kernel itself
there are no tags and no `-append`: the tree's words stand.

### What loader B hands over

Loader B is xz-uboot's U-Boot 2026.10. It passes the packaged tree in `r2` and no tags. The
tree states everything about the board (memory, partitions, every pad), so the loader fixes up
only what a tree cannot know:

| From loader B | The kernel's side | State |
|---|---|---|
| The root image's range (`linux,initrd-start`, `-end`) | `BLK_DEV_INITRD`, `RD_GZIP` | |
| The Ethernet address, on the node the `ethernet0` alias names (`&fec`), from the factory environment block after its checksum | the FEC driver takes the tree's address | the supervisor also reads the address from its own words; which of the two stays is open (`kernel.loader-handoff`) |
| `/memory` | the tree's own: 1 GiB at 0x10000000 | B writes the same value, and refuses to boot unless the memory controller reports exactly 1 GiB |
| WDOG1 running, 60 s, started about 15 ms before entry (after the FIT is verified and the display is off) and not serviced by B again | `WATCHDOG_HANDLE_BOOT_ENABLED` keeps it alive until init opens it, for at most 30 s (`WATCHDOG_OPEN_TIMEOUT`); a boot that hangs before the supervisor's open is reset and comes back to loader A | xz-uboot `f16f9081` |
| The ramoops region, 0x4d000000, 1 MiB, reserved (`no-map`) in B's control tree; B's check fails if its stack comes within 1 MiB of the region's end | the same range in `xz-recovery.dtsi`; `PSTORE_RAM` in the `recovery` variant. Both move together | xz-uboot `f16f9081` |
| The LAN switch released from reset and its SoC port forced up over MDIO | none: the link is `fixed-link`, and the kernel does not talk to the switch | a kernel started by stock loader A or by kexec relies on whichever loader ran first |
| The panel lit with B's picture at brightness 159 of 248 (the tree's default, and stock's), and the tree's `/chosen/framebuffer` node enabled and filled in | [The display from loader B](#the-display-from-loader-b) | shown on the unit with B's hand-over build (below). B as committed in xz-uboot (`f16f9081`) still blanks the panel and stops the IPU before the jump, and then the kernel finds nothing running and starts the display as before |
| `/chosen/u-boot,bootconf` | none; user space reads it | |
| `/bootstage`: B's boot-stage records, below | none: no driver binds it, and it stays readable under `/proc/device-tree`. The kernel must not reset the SNVS low-power counter the records are joined to: `RTC_CLASS` is off, so no driver touches it | a clock driver (`kernel.cmdline`'s gap) has to keep the counter running |
| `SRC_GPR10` bit 30 cleared early in B | the recovery trees' `reboot-mode` sets it for a named `secondary` restart | |

`/bootstage`, as xz-uboot states it (read by xzii's boot-time probe, which joins the counter to
`CLOCK_MONOTONIC`):

| Property | Is |
|---|---|
| `snvs-lpcr` | the SNVS `LPCR` register at fix-up time; bit 0 is the counter enabled |
| `snvs-srtc-enabled-by-loader` | 1 when B started the counter because it was stopped |
| `stage@0` to `stage@3` | in order `magenta visible`, `handover`, `ipu running`, `kernel jump` (with the display handed over; `backlight off` and `ipu stopped` in B as committed today); each has `name`, `mark` (B's timer in microseconds, wrapping at 2^32) and `snvs-lp-srtc` (two cells: `LPSRTCMR & 0x7fff`, then `LPSRTCLR`, a 32,768 Hz count). A stage not reached holds zeros |

### The display from loader B

B leaves the panel showing its picture: IPU1's interface 0 scanning out through the LDB's
channel 0, the LVDS clock from the video PLL at 210 MHz, the backlight on. The kernel keeps
that picture until the program's first mode set. Every step below acts only on what it finds
running, so a kernel started with the display off (stock loader A, the emulator, B as it was)
behaves as before.

| When | What | Where |
|---|---|---|
| In B | the tree's `/chosen/framebuffer` node (`simple-framebuffer`, disabled in the tree, with the four clocks the scanout needs: `IPU1`, `IPU1_DI0`, `LDB_DI0`, `PWM1`) is enabled and given `reg`, `width`, `height`, `stride` and `format` (`r5g6b5`, 800 x 480, stride 1600), and the framebuffer's memory at the top of RAM is reserved `no-map` | U-Boot's `fdt_simplefb_enable_and_mem_rsv`; `/chosen` has one address and one size cell so `reg` is `<base size>` |
| Clock init | the video PLL is left enabled and the display interface's clock selector left on the LDB clock, when an LDB clock runs from the video PLL and the tree assigns it the parent it already has. Upstream stops the PLL here to switch the LDB selector without a glitch; there is nothing to switch | `clk-imx6q.c` |
| simpledrm's probe | holds the node's clocks; a DRM card shows B's picture | `DRM_SIMPLEDRM` |
| The IPU's probe | a display found scanning out (an interface enabled in `IPU_CONF` and a synchronous channel enabled) is kept: no reset, no memory reset, no start values in the display registers. The interface takes its own clock, which through its parents holds the LDB clock and the video PLL | `ipu-common.c`, `ipu-di.c` |
| The LDB's probe | an enabled channel's control register (`GPR2`, 0x201 from B and from stock) is kept instead of zeroed | `imx-ldb.c` |
| imx-drm's bind | simpledrm is removed (its clocks are dropped; the interface's hold keeps them running), and unused clocks are gated shortly after | `imx-drm-core.c` |
| The program's first mode set | the IPU is taken over before anything is programmed: the reset, the memories' reset and the start values the probe left out, the interrupt enables put back. The picture stops here until the new mode's first frame. The interface gives up the clock it held once the mode set has its own | `ipu_handover_end()`, from the CRTC's mode set |

The tree states `vsync-active = <0>` in the panel's timing, so the mode set writes the same
`GPR2` as B and stock (0x201). The program refuses simpledrm's card by its driver name; the
card is gone before the program starts.

On the emulator the display path is the deck's too: the emulator's tree leaves IPU1, the LDB,
the panel and the backlight on, and xz-emu's machine holds their registers, answers the IPU's
resets, raises the display channel's end of frame, takes page flips and shows the picture.
Placed directly, with no loader, the kernel finds nothing running and starts the display from
nothing: the path xzii's check takes. Started through loader B, which lights its display, the
kernel takes the steps above: xz-uboot's standing case asserts them in order (the PLL kept,
simpledrm on B's framebuffer, the IPU kept at probe with no reset, imx-drm bound and
simpledrm's card gone, exactly one reset at the program's first mode set, frames counted
after it), first passed on key `af718bc9b3ab`.

On the unit (2026-11-20, B's hand-over build, the utility variant of key `dca9316cdad0`, read by
xz-uboot and xzii's Display/GPU from the running kernel; whether the eye sees the picture hold
is not yet recorded):

| Kernel time | What |
|---|---|
| 0.000 s | the framebuffer's memory reserved at 0x4f800000; the video PLL kept at clock init |
| 0.292 s | simpledrm bound to the framebuffer (`r5g6b5`, `reg` 0x4f800000 0xbb800) |
| 0.294 s | the IPU: a display is scanning out, kept |
| 0.966 s | imx-drm bound; simpledrm's card gone |
| 1.003 s | unused clocks gated. After it the video PLL (840 MHz), `ldb_di0_sel` (210 MHz), `ldb_di0` and `ipu1_di0` (30 MHz) each have one enable: the interface's hold |
| 4.950 s | the takeover, at the program's mode set; the mode set returned at 4.981 s and the program's first frame was shown at 5.014 s |

So the picture was without its source for about 64 ms, backlight on: the reset, the mode set
(31 ms with the reset, most of the rest the commit waiting for its first refreshes), and two
refreshes until the program's first flip. The program now draws its first frame before the mode
set, which removes the last two refreshes. On key `7c90ab82b7b8` the reset is timed in the
takeover's line: 9,110 us on the unit.

Seen by eye on the unit on key `7c90ab82b7b8` (2026-11-20): B's picture holds through the
download and the kernel's start and goes straight to the program's view, with no blank and no
change of brightness, at level 159 throughout.

The backlight, as found on the way: pwm-backlight's probe applied a duty of zero to a PWM it
found running before applying the level (changed: a PWM found enabled keeps its duty through
the probe). And a change of level while lit, 159 to 200, written by xzii's supervisor about a
second into the boot, left the panel dimmer than at either level, with the PWM's registers
exactly as set, until the backlight had been switched fully off and on again; the supervisor's
write is gone, and nothing changes the level now. What the LED driver does with a step of duty
is not understood, and anything that is to change the brightness has to deal with it
(`kernel.backlight`). The kernel's own clock
starts 2.5 s after B's jump: the `zImage` unpacking itself and the earliest boot.

### What stock loader A still costs

A power-on enters stock loader A (U-Boot 2009.08); loader B is reached only by a warm restart
from recovery. While that holds, the kernel keeps what A needs, and all of it goes together
when A is no longer the power-on path (`kernel.stock-loader-removal`):

| Kept for loader A | Where |
|---|---|
| Tags, the appended tree, and the tags' memory, root image and command line merged into it | `xz-stock-loader.config`, in `release` and `recovery-stock` |
| The whole `recovery-stock` variant | `xz/build.sh` |
| `MTD_CMDLINE_PARTS` off, so A's `mtdparts=` cannot replace the tree's partitions | `xz-common.config` |
| The duplicate `isolcpus=` warning on every start by A | [The command line](#the-command-line) |
| The 7 MiB read limit on a release package | xzii-services' packager |

## Behaviour

| Topic | What the kernel does |
|---|---|
| Boot on the unit | by loader B from a FIT: the tree in `r2`, [what B hands over](#what-loader-b-hands-over). By stock loader A from a legacy image: the tree appended, the memory size and the root image's place from A's tags, and [the command line](#the-command-line) the tree's words followed by A's. By kexec from a running kernel of ours |
| NAND | detected and partitioned; bad blocks found by scanning, no table written |
| Modules | none exists: every driver is built in and nothing is loaded |
| Deferred devices | a device whose supplier never appears stays unbound; nothing times out into a fallback |

### Under the fully pre-emptible kernel

What `PREEMPT_RT` changes for anything that runs in the kernel, and what each of our
drivers does under it. The kernel's lock and sleep checking (`PROVE_LOCKING`,
`DEBUG_ATOMIC_SLEEP`, `DEBUG_PREEMPT`, `DEBUG_RT_MUTEXES`) has found nothing in our code on
the emulator's whole check; it is not in either variant.

| Change | Consequence for our code |
|---|---|
| Every interrupt handler runs in a thread of its own (`irq/<number>-<name>`), `SCHED_FIFO` priority 50 unless set, and can be pre-empted and pinned like any thread | a handler may sleep on a lock; how soon it runs is a scheduling decision, which is what the schedule table is for |
| `spinlock_t` becomes a sleeping lock with priority inheritance; only `raw_spinlock_t` still disables pre-emption | code holding one of ours can be pre-empted; nothing of ours may take one from a hard-interrupt handler or a raw-locked section |
| Mutexes inherit priority | a low-priority reader holding a lock a real-time thread wants is boosted until it lets go, so the wait is bounded by the reader's critical section |
| Timer callbacks run in a thread, not in the interrupt | a timer's work is scheduled, not immediate |
| Work queues are ordinary threads at normal priority, below every real-time thread | work queued for "soon" waits for every real-time thread that is runnable |

| Driver | Under it |
|---|---|
| [mculink](../../mculink/spec/README.md) | correct as it is. Its line handler is a thread, so the frame's time is taken when that thread runs, not at the edge; its transfers run on a work queue, behind every real-time thread; its per-device mutex inherits priority. The first two are the departures `mculink.rt-path` removes |

## Limits and budgets

| Limit | Value | From |
|---|---|---|
| Image stock loader A loads from a NAND slot | 7 MiB read of a 10 MiB slot | the stock environment's `nand read` length ([boot and storage](../../../../../xzii/docs/boards/xdj-xz/boot-and-storage.md)) |
| Release slot image | the release kernel, its tree and the release root image together within the 7 MiB the stock environment reads of a bank | the factory boot path reads that much ([boot and storage](../../../../../xzii/docs/boards/xdj-xz/boot-and-storage.md)) |
| Release kernel | 2,465,528 bytes (`zImage`, xz) without module support (2,743,768 with it, on key `7c90ab82b7b8`) | a build of this branch, not yet a key |
| Utility kernel | 3,750,056 bytes (the probing) | the same build |
| Recovery kernel | 1,649,696 bytes (`recovery`) | the same build |
| A NAND kernel slot | 10 MiB, and that is the stock NAND kernel partitions' size only: loader B's TFTP route takes a FIT to about 35 MB unchanged (uboot, 2026-11-21), so the size binds only when a kernel is kept in NAND, and repartitioning then is the owner's decision. The utility FIT on key `af718bc9b3ab` was 10,404,696 bytes (the kernel 3,750,056, xzii's utility root 6,606,315, the tree and the FIT's own), 81 KB under; on key `781726468ef7` the utility kernel is 3,616,664 bytes (no FAT, HFS+, FUSE, loopback card or virtio display driver) and the FIT, with `fsck.exfat` in its root, is 83,268 bytes under (the Orchestrator's figure): less than one 128 KiB erase block, so no room for a bad block. Where the utility kernel has slack, measured on that key (utility zImage 3,616,664 bytes; release 2,374,784): without the function tracer and dynamic ftrace 3,263,160 (353,504 less); also without all symbols in kallsyms and the embedded configuration 3,111,224 (505,440 less). Neither is removed: the tracing positions decide when the size binds. The recovery FIT is 6.27 MB. A utility or release image kept in NAND needs a smaller root, larger slots with a reserve, or both; a faster-unpacking kernel (LZ4, about 1.3 MB larger) makes it worse | xz-uboot's suites, 2026-11-20 |
| Release slot image size | about 3.9 MB of the 7 MiB: no padding needed | xzii-services' legacy package of the release variant |
| Full build, release and utility | about 5 minutes on 8 cores with a warm compiler cache | observed |

What the choices cost, each measured on the release kernel by changing that one thing (on an
earlier configuration, 2.7 MB; the differences are what matter):

| Change | `zImage` | Uncompressed | Note |
|---|---|---|---|
| as chosen: xz, Thumb-2, `-Os`, IPv6, no symbol names | 2,700,192 | 6,146,080 | |
| LZMA instead of xz | 2,889,048 | | |
| gzip instead of xz | 3,482,008 | | |
| LZ4 instead of xz | 3,959,408 | | the fastest to unpack; still under the target |
| without IPv6 | 2,601,776 | 5,936,544 | IPv6 costs 98 KB compressed and brings in one thing besides itself, the SHA-1 library |
| ARM instructions instead of Thumb-2 | 2,670,784 | 8,120,352 | 29 KB smaller compressed, 2 MB larger in memory |
| `-O2` instead of `-Os` | 3,215,040 | 7,325,888 | |
| with `KALLSYMS` | 2,988,848 | 6,809,696 | |

The fully pre-emptible kernel costs 4 KB over the pre-emptible one.

## How it is checked

| Check | Covers |
|---|---|
| The build's own report | every fragment option is in the final configuration, or the build stops; `link.zig`'s host tests pass |
| `xz/drivers.py --check`, run by the emulator check's `bound` case (xzii) | the release kernel holds a driver for each of the 100 devices the deck's tree enables, or the device is listed with why it needs none |
| `xz/pads.py --check` | all 182 pads of the XZ table and the 15 NAND pads are in the tree: 48 with the stock table's value, 2 with the unit's where it differs, and 147 that the stock table leaves to the boot loader stated |
| xzii's `unit_capture/registers/compare_dts.py`, with the registers read off a unit | the built tree's mux mode, input select and pad value equal the unit's on all 189 pins of enabled devices; none is left alone |
| xzii's `tests/e2e/emulator/check.py`, the whole check a kernel change passes before xzii's `kernel.lock` takes its key | the utility image and the emulator tree boot on the XZ machine: console, PMIC driver, ECSPI controllers, the microcontroller nodes bound to mculink, GPIO interrupts |
| xzii-services' `tests/unit/xs/test_legacy.py` | the legacy image's header and checksums as `bootm` checks them, the two parts and their padding, the root image kept clear of the `zImage`, an image longer than U-Boot reads refused |
| On the unit, by probes run from RAM | SDMA on its ROM scripts (the SDMA and SPI changes): no warning or error line; SDMA holds transmit and receive for each SSI and no ECSPI holds a channel; both DSP links take silence, alone and together from two real-time threads, with no underrun and one SDMA interrupt a period. Every enabled device has its driver, with no deferred device. The log is not free of lines at warning level or above, as an earlier reading with a `dmesg` option this busybox lacks had it: twelve were read on key `a897c633fe69` (`kernel.log-warnings`). With the tree's policy words, core 3 is isolated and without a tick and every device interrupt is on cores 0 and 1. The twelve key LEDs are the keys the tree names. The touch controller reports raw X, Y and pressure 0 to 4095, X running right to left and Y top to bottom, about every 7 ms while touched, matching the stock program's reads. The TUSB4020B driver releases the USB-A hub at start, and the hub and a stick behind it appear with nothing run. The vblank change: the flip event's sequence rises by one a flip, and a refresh is 16.24 ms with the LVDS clock from the video PLL |

Not covered anywhere: the release kernel (it is built, and nothing boots it: the emulator
needs the utility fragment's stand-ins). The deck tree's display, sound, Ethernet, USB and
PMIC nodes have no QEMU model, so the emulator tree turns them off: what covers them is the
unit's row above.

## Decisions

Those that apply across the system are in
[decisions.md](../../../../../xzii/docs/design/decisions.md): the kernel as its own project, the appended tree, the NAND table, the PMIC on the first boot. Specific to this component:

| Decision | Because |
|---|---|
| The tree takes no size, inversion or fuzz properties for touch: raw values out, calibration in the program | what a program reads is the `tsc2007` driver's event node as measured on the unit ([How it is checked](#how-it-is-checked)): `ABS_X`, `ABS_Y` and `ABS_PRESSURE` raw, 0 to 4095, X running right to left and Y top to bottom, `BTN_TOUCH` around each touch, a report about every 7 ms while touched and none otherwise. A second place for the panel's geometry would be a second place for it to be wrong |
| The build mounts the source read-only and writes objects elsewhere | a build cannot change the commit it is named by |
| Device trees are compiled by `xz/build.sh`, not by the kernel's Makefiles | one source gives each variant's tree under one output name (`XZ_UTILITY`, the recovery sources), which the kernel's own tree rules do not do |
| The tree states the board; a loader fixes up only what a tree cannot know | the kernel then behaves the same whichever loader, or kexec, started it, and each fact has one home |
| Expert mode is on, and what it exposes is reviewed | `ATAGS` and `PREEMPT_RT` need `EXPERT`, and with it on, `allnoconfig` turns off every option whose question only an expert sees, though its default is yes. That silently removed Thumb user programs, the 32-bit time calls and the USB controller's i.MX attachment, each found only when something failed. Of the 174 such options in this kernel, 30 are off here with a default that is not no; each has been read, and only the USB attachment was wanted. The driver audit above is the standing guard |
| The configuration starts from nothing and names what it wants | a defconfig cut down still carries every other i.MX board's drivers (it built a 10.2 MB image); naming each option keeps the image to what this board has, and makes each one answerable |
| Utility is a strict addition to release; recovery shares only the common fragment | the deck should not carry the emulator's drivers, a debug file system or symbol tables; making the utility image the release image plus one fragment keeps what is tested the same as what ships in everything the fragment does not name |
| xz | the smallest of the four the ARM boot code can unpack, by 0.2 to 1.3 MB. It is also the slowest to unpack; the time on the unit is **to measure**, and LZ4 still fits the target if it matters |
| Thumb-2 | 2 MB less memory for 29 KB more in the compressed image. Modules must then be Thumb-2 as well, the Zig object included |
| `-Os` | 0.5 MB smaller compressed than `-O2`; whether any hot path (the SPI link, the audio path) wants `-O2` is **to measure** on the unit |
| The kernel is fully pre-emptible (`PREEMPT_RT`) | the deck is one instrument with no desktop and no workload we did not write: every thread and interrupt is known, with its core, its priority and how often it runs, so the scheduler should decide all of it and throughput lost to pre-emption costs nothing we use. Linux 7.3 offers it on 32-bit ARM |
| Every PMIC rail is always-on in the tree | which rails the board uses is unknown, and the regulator core switches off a rail nobody claims |

## Gaps

| Gap | Task |
|---|---|
| The release kernel has never booted: the emulator needs the utility fragment, and the unit runs the utility variant. Unpack time with xz on the Cortex-A9, and whether `-Os` costs anything that matters, are **to measure** there | |
| The logical volume manager (device mapper) was considered and is undecided; it is not in the configuration | |
| On the unit, by xz-uboot's record (its `docs/status.md`): the recovery FIT has started through loader B, and the recovery kernel through stock loader A as a legacy image. The `utility` and `release` variants have not started through B as a FIT | `kernel.loader-handoff` |
| `ASSUMED` in the tree: the glass size, the backlight enable pulse (`kernel.backlight`), `PNL_REQ` polarity (it read low throughout on the unit and was never seen asserted), PMIC rail use. The touch plate's values are stock's, and the raw readings match stock's ([How it is checked](#how-it-is-checked)) | `kernel.dts-assumptions` |
| The sound card's gaps (the codec driver unseen on the unit, what the DSP receives, the links' clocking, first sound, the wake from the device, a stopped clock) are in [audio](../../audio/spec/README.md#gaps) | its `status.toml` |
| The SDMA interrupt lands on core 0 on the unit (343 of 343); stock keeps its audio SDMA interrupt on core 3, the audio core here too. No affinity is stated for it | `supervisor.rt-policy` |
| The twelve key LEDs are on or off: the tree gives each line to `leds-gpio` (brightness 0 or 1), as stock drives them (it rewrites every line about every 20 ms with its present value; USB 1 and MIDI blink at about 247 ms). A key that is off still glows faintly. The program will want three levels a key (off, dim, full), each on its own and changed within a frame, as a brightness range on each LED class device | `kernel.key-led-levels` |
| Enabled in the tree and never exercised on the unit: the USB device side (no gadget configured, never plugged into a computer under our kernel), the second USB-A port and both ports' over-current lines, the watchdog (present; opening it starts it) | |
| Time and the network, as the session clock's spec needs them stated (read from the built configuration and the unit, 2026-11-20): no RTC and nothing in the kernel sets the time, so the realtime clock starts at zero and keeps a fixed offset from the monotonic one; the clocksource is the SoC's GPT (`mxc_timer1`), the only one; cpufreq has the performance governor alone and CPU idle is off. The FEC's 1588 part is not built (`PTP_1588_CLOCK` off): no hardware packet stamps, software stamps only. The FEC's two interrupt threads run at FIFO 50 on CPU 0, threaded NAPI off. None of this is measured against a budget yet | `kernel.net-rt`, `kernel.lan-switch`, `kernel.usb-midi` |
| The Ethernet switch is set up by the stock boot loader before our kernel starts, and our kernel does not talk to it, drive its reset or use its interrupt; whether a kernel started by kexec finds it still set up has not been looked at as a question (the network has worked after each kexec so far) | |
| The PMIC's rails under stock are the settings this kernel reads, except the two core rails, which stock moves with the CPU's speed (1.25 V at one reading against 1.375 V here); whether to scale them with the frequency here is open ([hardware](../../../../../xzii/docs/boards/xdj-xz/hardware.md#power-reset-and-the-power-switch)). The authentication chip at 0x10 on the PMIC's bus is not needed and has no driver | `kernel.dts-assumptions` |
| No clock device: `RTC_CLASS` is not configured, so the SoC's RTC node has no driver; the board keeps no time while off, so a clock would only count from each start | `kernel.cmdline` |
| The USB-A hub: not looked at are what the six other registers stock writes at start are for (they are not needed for the hub to appear; port charging is one guess), the hub across a stick pulled and replaced, over-current on a port, and resume, which the kernel does not do yet | |
| The service manual's MAIN sheets for the connectors (1/15) and audio (6/15, 15/15) are not read | `kernel.schematic-sheets` |
| Under the fully pre-emptible kernel every interrupt handler is a thread at the kernel's default real-time priority (50), on any core: none of ours has a stated priority or core yet | `supervisor.rt-policy` |
| UBI's reserve for bad blocks is the kernel's default, 20 blocks in every 1024 of the whole chip: 40 of the 80 in the settings partition, which leaves a new volume 34 (seen on the emulator). The stock volume uses 74 | `kernel.ubi-reserve` |
| The release configuration carries the gadget's audio function (`USB_CONFIGFS_F_UAC2`), which the unit shows the SoC never presents: MIDI and HID only. It goes when the gadget is configured | `supervisor.gadget` |
| The deck has no clock that survives power-off (the unit's SNVS clock starts at 1970), and the kernel has no driver for it. The time must be set at run time from a source that is not chosen: files the deck writes to a stick are misdated until then | `kernel.cmdline` |
