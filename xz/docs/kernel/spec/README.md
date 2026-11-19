# kernel: spec

## Purpose

The Linux kernel the deck runs: an upstream release pinned as a submodule, the few
changes we make to it as patch files, shared configuration fragments, and the XZ's device trees. This component produces the kernel image, the device tree blobs and
the build tree our modules are compiled against. It holds no driver code of ours: that is
[mculink](../../mculink/README.md).

## Interfaces

### Source and patches

| Piece | Where | Rule |
|---|---|---|
| Kernel source | the submodule `third_party/linux`, the Linux stable repository at tag `v7.3.4`, a shallow clone | never configured, built in or committed to |
| Our changes | `kernel/patches/NNNN-*.patch`, applied in name order | every change to the kernel is one of these files |
| Applying them | `sh kernel/apply-patches.sh <tree>`; the build script runs it first | a patch already in the tree is skipped; one that neither applies nor is applied stops the build; `--revert` returns the tree to upstream |

| Patch | What it does | Why |
|---|---|---|
| `0001-drm-imx-ldb-select-DRM_DISPLAY_HELPER` | one `select` line in the LVDS option's Kconfig entry | upstream gap: a configuration with the LVDS output and no other display output does not link (`drm_bridge_connector_init` undefined). The i.MX defconfig hides it by enabling other outputs |
| `0002-dmaengine-imx-sdma-rom-scripts-without-a-warning` | the SDMA probe's line for a node that names no RAM script becomes an information line | the deck uses SDMA for the two SSIs only, on the i.MX6Q ROM scripts, and loads no SDMA firmware (`FW_LOADER` is off): the tree deletes `fsl,sdma-ram-script-name`, and upstream warns at every boot for that. The ECSPIs take no SDMA channel in the tree: on this SoC their transmit script is a RAM script, without which the SPI driver tries DMA and falls back at run time; their frames are 20 to 148 bytes and run by interrupt |
| `0003-spi-imx-no-dma-request-without-dmas` | the SPI driver's DMA set-up returns before asking for a channel when the node has no `dmas` | the four ECSPIs name no channel (row above); upstream asks anyway and prints "can't get the TX DMA channel!" at error level on each bus at every boot before going on by interrupt. The driver is left as the failed request left it |
| `0004-drm-imx-ipuv3-crtc-vblank-on-at-the-enabling-commit` | the display controller's driver switches vblanks on in the commit that enables the CRTC, not in every commit | upstream calls `drm_crtc_vblank_on` at every commit, and each call adds one to the vblank count: with a flip a frame the flip event's sequence rose by two a frame on the unit (924 flips, 1846 counts, the interrupt once a frame), so a gap in it no longer meant a frame shown again, which is what the deck program reads from it ([deck display spec](../../deck/spec/display.md)). The emulator's display is another driver and never showed it. With the patch the sequence rises by one a flip on the unit ([how it is checked](#how-it-is-checked)) |
| `0005-usb-misc-tusb4020-smbus-release` | a new small I2C driver, `USB_HUB_TUSB4020_SMBUS`, matching `ti,tusb4020b`: at probe and on resume it writes 1 to the hub's Device Status and Command register (0xf8), which clears `cfgActive` | the deck's USB-A hub is strapped for configuration over I2C1 and, by its data sheet, does not connect on its upstream port while `cfgActive` is set; stock clears it from a start-up script, upstream has no driver that does. The hub's reset defaults are kept: the six other registers stock writes are not needed for it to appear |
| `0006-drm-etnaviv-no-hang-check-when-the-hardware-finished-the-job` | the GPU driver's job-timeout handler bails out, before reading any register, when the job's hardware fence is signalled | a job's runtime PM reference is dropped at its completion interrupt, before the scheduler's worker signals the job's own fence; a worker late by more than the 200 ms autosuspend let the handler read the front end of a core whose power domain was off. The evidence is the emulator model's log of two such reads, from `etnaviv_sched_timedout_job`, and the source; no check forces the race (`emulator.gpu-power-order`). On a deck such a read is an access to an unpowered block |

### Configuration

The configuration is built up, not cut down: `make allnoconfig` with our fragments as its
answers, so every option not named in them, or selected by one that is, is off. A fragment
option that does not reach the final configuration stops the build.

| Variant | Fragments | Started by | For |
|---|---|---|---|
| `release` | `xz-common`, `xz-stock-loader`, `xz` | either loader | the deck in use; it keeps the stock loader's tag support until loader B and a kernel-slot installer are in production |
| `utility` | `xz-common`, `xz`, `xz-utility` | loader B only: larger than the 7 MiB stock loader A reads | the development image: the emulator, and the unit in development. Its trees also carry the supervisor's `dev` word (`XZ_UTILITY` when they are compiled), so the image runs the development plan with SSH |
| `recovery` | `xz-common`, `xz-recovery`, `xz-recovery-fit` | loader B | minimal recovery and debugging, with the console of the boot before kept in the trees' ramoops region (`PSTORE_RAM`) and an early console; the region is fixed at 0x4d000000, 1 MiB, the same in both recovery trees and reserved in loader B's own tree too, about 23 MiB below what B occupies (its page table, framebuffer, code, heap and stack, from about 0x4e700000 up, rewritten every boot) and above where B places a Linux payload (below 0x20000000), so a loader run between a crash and the read leaves it whole. Whether RAM keeps it across the warm and watchdog resets is measured by the first read on the unit; see the [build profile](../../build/spec/README.md#recovery-profile-and-delivery) |
| `recovery-stock` | `xz-common`, `xz-stock-loader`, `xz-recovery` | stock loader A | the same recovery, loader A's fallback, booting recovery's root |

Loader B passes the tree in `r2` with no tags, so `xz-common.config` turns the tag support
off (`ATAGS`, `ARM_APPENDED_DTB`, `ARM_ATAG_DTB_COMPAT` as `=n`, which the build checks) and
`xz-stock-loader.config` turns it back on for the two variants loader A starts. Every variant
resets 10 s after a panic or an oops, and keeps a watchdog the loader started alive until init
opens it, for at most 30 s (`WATCHDOG_HANDLE_BOOT_ENABLED`, `WATCHDOG_OPEN_TIMEOUT`): loader B
starts it before it jumps, so a boot that hangs before the supervisor's open is reset and
comes back to loader A.

The utility variant has kexec, for [starting the next kernel from a running one](../../bench/spec/utility-image.md#the-next-kernel-by-kexec). On an SMP ARM kernel Kconfig allows kexec only with suspend support (`SUSPEND`, which brings `PM_SLEEP_SMP` and `HOTPLUG_CPU`), so the utility variant builds with it only as kexec's dependency. Nothing uses it: the deck does not suspend ([the supervisor's Switching off](../../supervisor/spec/README.md#switching-off): with the power switch off the SoC has no supply).

The two cannot drift apart: the utility image is the release image plus the utility fragment,
and the utility fragment adds drivers and inspection only.

What the release fragment holds, by purpose:

| Purpose | Options (prefix `CONFIG_` left off) |
|---|---|
| The image | `THUMB2_KERNEL`, `CC_OPTIMIZE_FOR_SIZE`, `KERNEL_XZ`, `LD_DEAD_CODE_DATA_ELIMINATION`; `ARM_APPENDED_DTB`, `ARM_ATAG_DTB_COMPAT`, `ATAGS` (the unit's U-Boot passes tags; the tree is appended and the tags' memory and command line merged in) |
| The SoC | `ARCH_MXC`, `SOC_IMX6Q`, `SMP` with 4 CPUs, `VFP`, `NEON`, `HIGHMEM` (1 GB), the L2 cache and the Cortex-A9 errata, the GPT and TWD timers, CPU frequency (performance governor), thermal, OCOTP, power domains, pin control, GPIO, the UART console, I2C, the PF0100 and the SoC's own regulators, the watchdog, SDMA and the APBH DMA, PWM, the panel's LEDs on GPIO |
| What user space runs on | `ARM_THUMB` (user programs are Thumb-2), `COMPAT_32BIT_TIME` (Zig's standard library and older musl binaries make the 32-bit time calls), `FUTEX`, `EPOLL`, `SIGNALFD`, `TIMERFD`, `EVENTFD`, `SHMEM`, `INOTIFY_USER`, `IO_URING` (the program's ring), ELF and script loaders, an initramfs (gzip), devtmpfs, tmpfs, proc, sysfs |
| Real time and isolation | `PREEMPT_RT` (fully pre-emptible), `HZ_1000`, `HIGH_RES_TIMERS`, `NO_HZ_FULL`, `RCU_NOCB_CPU`, `CPU_ISOLATION`, cgroups: memory, cpusets, CPU, I/O, pids, freezer. `RT_GROUP_SCHED` stays off, and CPU hotplug is off in the release variant: the program's real-time thread and its pinned cores rely on that ([supervisor](../../supervisor/spec/README.md)). The utility variant carries hotplug as kexec's dependency (above); nothing takes a core offline, and a run with a core offline is not a valid check |
| Our modules | `MODULES`, `MODULE_UNLOAD`, `ARM_MODULE_PLTS`; `MODVERSIONS` off (they are built against exactly this kernel, and one carries an object the kernel's compiler did not build) |
| Display | `DRM`, `DRM_IMX` with the IPUv3 core, `DRM_IMX_LDB`, `DRM_PANEL_LVDS`, the PWM backlight, built-in `DRM_ETNAVIV` (Vivante, including the GC2000 3D core), 64 MB of CMA. The hardware tree exposes all three cores; the emulator tree disables 3D and vector graphics because those models are absent. No HDMI, TV encoder, parallel display, DSI, frame-buffer emulation or media subsystem |
| Touch | `INPUT_EVDEV`, `TOUCHSCREEN_TSC2007` |
| Sound | `SND_SOC_FSL_SSI`, `SND_SOC_IMX_AUDMUX`, `SND_SIMPLE_CARD`, `SND_SOC_SPDIF` (the sound card, below); `SND_USB_AUDIO` |
| Control protocols | MIDI: `SND_RAWMIDI`, on which sit the USB audio driver's MIDI part (controllers plugged into the deck) and the gadget's MIDI function (the deck as a MIDI device to a computer). Open Sound Control needs no driver: it is UDP, so `INET` with `IP_MULTICAST`, and `IPV6` |
| The microcontroller buses | `SPI_IMX` (driven by [mculink](../../mculink/spec/README.md)) |
| Storage | raw NAND: `MTD_NAND_GPMI_NAND`, `MTD_OF_PARTS` (the tree's `fixed-partitions`; without it the chip is one unpartitioned device, as the emulator's NAND model showed), UBI with fastmap, UBIFS with zstd; `MTD_CMDLINE_PARTS` off (the stock command line's `mtdparts=` must not replace the tree's read-only partitions). USB sticks and SD: SDHCI, SCSI disk, USB storage; MS-DOS, GPT and Apple partition tables; FAT, exFAT, HFS+, FUSE |
| USB | ChipIdea host and device with its i.MX attachment (`USB_CHIPIDEA_IMX`) and the MXS PHY; keyboards and mice (`USB_HID`, read through evdev); the gadget through configfs with the HID, MIDI and UAC2 functions |
| Network | `FEC` with a fixed link, IPv4 and IPv6, UNIX and packet sockets. No wireless, no Bluetooth, no CAN |

What the utility fragment adds:

| Purpose | Options |
|---|---|
| The emulator's stand-ins | `VIRTIO_MMIO` with the network, input, display and random-number drivers; `SND_ALOOP`. No block driver and no ext4: the emulator's storage is its NAND model, through the release image's drivers |
| The emulator check's tools | `SPI_SPIDEV`, `GPIO_CDEV` (its wire-level part); `SND_PROC_FS` (its capture helper finds the card by name) |
| Looking inside | `DEBUG_FS` (the link counters), `KALLSYMS` with `KALLSYMS_ALL` and `DEBUG_BUGVERBOSE` (names in an oops and for probes), `IKCONFIG_PROC` |
| Probing without a rebuild | `FTRACE` with the function tracer and dynamic ftrace, `KPROBE_EVENTS` and `UPROBE_EVENTS` (kprobes and uprobes placed at run time through tracefs), `PERF_EVENTS`, and the real-time latency tracers `OSNOISE_TRACER` and `TIMERLAT_TRACER`. Development never needs a kernel build to look at a function, an event or a latency. One caution, seen on the emulator: a kprobe on a function's first instruction panics the kernel when that instruction is a 16-bit push of some register lists (`do_sys_openat2`'s), in kprobes' emulation of it; the entries of `ksys_read` and `vfs_read`, and `do_sys_openat2+4`, take a probe. Place a probe past such a push, or use the function tracer |
| Sound, looking inside | `SND_VERBOSE_PROCFS`: a running stream's negotiated format, rate, period, buffer and position in `/proc/asound` |
| Development on the unit | `KEXEC` (and `SUSPEND` as its dependency, above); `I2C_CHARDEV`, for probing a device on an I2C bus that no driver of ours holds; `NVMEM_SYSFS` (the fuse words as a file, read back by the emulator check's `fuses` case) |

Not in either: the BPF system call, debug information, the device mapper. The probing costs
the utility kernel 1.2 MB compressed and 3.7 MB unpacked over the release kernel's 2.7 MB and
6.5 MB, which is why the release kernel has none of it: an oops there prints addresses, and
`build/kernel/release/System.map` from the same build turns them back into names.

### Build script

`kernel/build_arm.sh`, run in the `kbuild-arm` container (see the
[build component](../../build/spec/README.md)); the source is mounted at `/src`, this
directory at `/kernel`, outputs under `/build`.

A build carries nothing of when, where or by whom it was made: the script fixes the kernel's
build user and host (`xzii`), its build count (1) and its timestamp (the epoch), so the
version line reads the same from every build: a variant built twice from nothing gives the
same bytes for `zImage`, the modules and both device trees on one toolchain image. Another
toolchain image is other inputs and another build.

For each variant (`KERNEL_VARIANTS`: by default `utility release recovery recovery-stock`; name one to build only it):

| Step | Output |
|---|---|
| Patches applied, configuration made, `zImage` built | objects in `build/kobj/arm-<variant>/`; `build/kernel/<variant>/zImage`, `config`, `System.map`, `version.txt` |
| Each device tree in `kernel/dts/` compiled with the kernel's headers and its `dtc` | `build/kernel/<variant>/<name>.dtb` |
| Each directory under `drivers/` that has a `Kbuild` built as a module against that variant, its sources (C and Zig) copied to `build/kernel/<variant>/obj/<name>/` first, debug sections stripped | `build/kernel/<variant>/modules/*.ko` |

A module loads only into the variant it was built against; each root image
(`images/build_rootfs.sh`) carries its own variant's. `MODULES_ONLY=1` skips the kernels and
rebuilds only the modules. Nothing is built in the
kernel source or in `drivers/`.

### Device trees

| File | Root `compatible` | Is |
|---|---|---|
| `kernel/dts/imx6q-xdj-xz.dts` | `pioneerdj,xdj-xz`, `fsl,imx6q` | the XZ, on `imx6q.dtsi` |
| `kernel/dts/imx6q-xdj-xz-emu.dts` | the same | the XZ tree as the emulator's machine runs it (see [emulator](../../emulator/spec/README.md)). Never for a deck |

What the XZ tree describes, and the binding each part uses:

| Part | Node | Binding and properties that are ours to choose |
|---|---|---|
| Console | `&uart1`, `stdout-path` | 115200 |
| Memory | `memory@10000000` | 1 GiB |
| Microcontrollers | one `mcu@N` per microcontroller under `&ecspi2` to `&ecspi5` | the binding is [mculink's](../../mculink/spec/README.md): a compatible per kind, `label`, and `ready-gpios` or `request-gpios`. ECSPI4 has `cs-gpios` for its two devices; the other three buses have no chip select |
| Sound | `sound`, two `linux,spdif-dit` nodes, `&audmux`, `&ssi1`, `&ssi2` | `simple-audio-card` named `ALPHATHETA,D810` (card id `ALPHATHETAD810`), two links: I2S, the codec end is bit-clock and frame master, no slot properties on the cpu end (`fsl_ssi` is two words a frame in I2S mode, takes its word length from the stream and refuses a slot width over 24; the DSP's 32 bit clocks a slot need no saying to a clock slave). Playback only. PCM device 0 is deck 1 (SSI1 through AUD3), device 1 is deck 2 (SSI2 through AUD5) |
| Display | `panel` (`panel-lvds`), `&ldb`, `backlight` (`pwm-backlight` on PWM1) | 800x480, 30 MHz over 928 x 525 total: 61.58 frames a second (16.24 ms a frame), as the stock system on the unit reports it, 18-bit; brightness 0 to 248, default 159. The LVDS clock's selector is assigned to the video PLL on `&clks` ([board values](../notes/board-values.md), `clk.ldb_di0_parent`): the kernel registers that selector read-only and moves it only while it sets the clocks up, from this assignment, so the tree is the one place it can be chosen. The LVDS driver then asks the selector for seven times the pixel clock, and the request passes up to the PLL |
| Touch | `touchscreen@48` under `&i2c3` | `ti,tsc2007`, the part the unit runs; interrupt `gpio4_14`. Disabled in the emulator's tree, which has no model of it |
| Storage | `&gpmi` with fixed partitions | the stock table's fourteen partitions, writable as on the stock kernel; no `nand-on-flash-bbt` |
| Ethernet | `&fec` | RMII, `fixed-link` at 100 Mbit full duplex, the 50 MHz reference clock from the SoC |
| PMIC | `pmic@8` under `&i2c2` | `fsl,pfuze100`; every rail `regulator-always-on` |
| USB | `&usbh1` host, `&usbotg` peripheral; two GPIO hogs hold the hub and redriver resets high; the USB-A hub is a node at 0x44 on `&i2c1` (`ti,tusb4020b`), released onto host 1 by patch `0005`'s driver. The emulator's tree disables that node: the machine has no such hub | |
| LEDs | `leds` (`gpio-leds`) | twelve key LEDs and two debug LEDs, `xz:<name>`, off at boot |
| Pins | `&iomuxc` | generated from the stock pad table (below) |
| SD | `&usdhc3` | disabled: the board has no socket |

Where each line and polarity comes from is in the tree's comments and in
[the board's hardware reference](../../../boards/xdj-xz/hardware.md). Three marks are used
in the tree: `stock:` (the vendor's board file or driver), `manual:` (the service
manual), `ASSUMED` (neither; a choice to settle on a unit).

### `kernel/dts/pads.py`

Translates a pad table of the stock 3.0.101 board header into mainline pin entries,
matching by register offsets, mux mode and input select, never by name.

```
uv run kernel/dts/pads.py <stock kernel tree> <mainline kernel tree> [array]
uv run kernel/dts/pads.py <stock kernel tree> <mainline kernel tree> [array] --check <file.dts>
```

`array` defaults to `mx6q_xdj_pads_rev8` (the XZ). Without `--check` it prints
`MX6QDL_PAD_... 0x<config>` lines grouped under the stock comments; a pad the stock table
leaves without pad control comes out as `0x80000000`, a place to fill with the unit's value:
the deck's tree states every pad. With `--check` it exits non-zero unless every pad of the
stock table is in the `.dts` with the same macro and:

| The stock table | The tree |
|---|---|
| gives a value | has the same value, unless the pad is in the tool's `FROM_UNIT` table, where the tree has that value |
| gives none | states a value, with the forced-input bit as the stock table has it. The value is the unit's register, which `unit_capture/registers/compare_dts.py` holds the built tree against ([board values](../notes/board-values.md#pads-and-gpio)) |

A pad the tree names that is in no stock table also has to state a value.

### `kernel/dts/drivers.py`

```
uv run kernel/dts/drivers.py [--check] [<tree.dtb> <Image>]
```

Compares a compiled tree with a kernel image without booting either: every enabled node
with a `compatible` must have one of its compatible strings in the uncompressed image, or
in one of our modules built beside it, or be in the tool's `NO_DRIVER` table with the
reason it needs none. By default it takes the deck's tree and the release kernel from
`build/`. `--check` exits 1 on a device without a driver or a table entry that is no
longer needed.

It proves a driver is present, not that it binds; binding is what the emulator check's
`bound` case shows on the utility kernel. It exists because the release kernel cannot be
booted before the unit.

### The slot image

`make package VARIANT=release FORMAT=legacy` delegates the stock-loader envelope
to sibling xzii-services. Its `docs/packaging.md` owns the format, decompression
padding, read limit, component validation and identity rules. Modern U-Boot uses
`FORMAT=fit`; both formats share the same input specification. Output lives under
`build/packages/`; this repository supplies stamped components, not a second packer.

### Recovery device tree

Recovery retains the complete board tree and adds `xz-recovery.dtsi`: only the
power MCU remains enabled among the five controllers. The SRC is exposed as a
syscon with a standard `syscon-reboot-mode` child. A named `secondary` RESTART2
request masks GPR10 bit 30 at offset 0x44; it does not write NAND. Config and DT
presence do not qualify the physical warm restart. A recovery arming command and
a complete install/select/reset test remain separate work; do not use a cold
power-off as a substitute. The running hardware utility predates this interface.

### The command line

Each tree's `/chosen/bootargs` is the whole command line. Loader B passes it as it is and adds
only `xzii.source=`; the package (`make package`) carries the tree's words unchanged. A
variant stock loader A starts is built with `ARM_ATAG_DTB_COMPAT_CMDLINE_EXTEND`: its command
line is the tree's words, then the line loader A passes.

| Words | From | For |
|---|---|---|
| `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 rdinit=/init`, with `dev` before `rdinit=` in the utility variant | the deck's tree | the audio core kept clear. No `ubi.mtd=`: nothing attaches UBI to a NAND partition, since on a deck the settings partition holds the stock volume, which leaves no room for UBI's bad-block reserve, and an attach may erase or scrub blocks. Where saved state lives is not decided |
| the same with `emu` before `rdinit=` | the emulator's tree | the supervisor's [arguments](../../supervisor/spec/README.md#arguments) on the emulator; the check boots it with no `-append`, so the machine starts on these words |
| `console=ttymxc0,115200 earlycon loglevel=7 recovery rdinit=/init`, with `emu` in the emulator's | the recovery trees | the supervisor's recovery plan and the early console |
| `console=ttymxc0,115200 fec_mac=… mtdparts=… consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 …` | the unit's U-Boot, from its environment | the stock kernel. Ours takes the console from it. `mtdparts=` is not read (`MTD_CMDLINE_PARTS` is off, so the tree's partitions and their read-only marks stand); `fec_mac=`, `ti_tsc=` and `jtag=` are not options of this kernel and reach init's environment, unused |

U-Boot's `isolcpus=3` arrives after the tree's and cannot be removed without writing the
unit's environment. The kernel accepts the first `isolcpus=` and turns a later one away
with `Housekeeping: nohz_full= must match isolcpus=` on the console, whether it repeats
the tree's list or not. So the tree decides which cores are isolated, and the warning line
is expected on every start by U-Boot.

So nothing the deck needs depends on the unit's environment, and nothing has to be written
to the unit's environment for our kernel to start. When QEMU places the kernel itself
(`launch.py deck`, `launch.py recovery`) there are no tags and no `-append`: the tree's words stand.

## Behaviour

| Topic | What the kernel does |
|---|---|
| Boot on the unit | started by U-Boot from [the slot image](#the-slot-image); the memory size and the root image's place come from U-Boot's tags, and [the command line](#the-command-line) is the tree's words followed by U-Boot's |
| NAND | detected and partitioned; bad blocks found by scanning, no table written |
| Modules | none built in the image are ours; the supervisor loads ours from `/lib/modules/deck/` |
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
| Image the unit's U-Boot loads from a NAND slot | 7 MiB read of a 10 MiB slot | the stock environment's `nand read` length ([boot and storage](../../../boards/xdj-xz/boot-and-storage.md)) |
| Release slot image | the release kernel, its tree and the release root image together within the 7 MiB the stock environment reads of a bank | the factory boot path reads that much ([boot and storage](../../../boards/xdj-xz/boot-and-storage.md)) |
| Release kernel | 2,734,176 bytes (`zImage`, xz); 6.5 MB unpacked | `build/kernel/release/` |
| Utility kernel | 3,946,376 bytes; 10.2 MB unpacked (the probing) | `build/kernel/utility/` |
| Release slot image size | about 3.9 MB of the 7 MiB: no padding needed | `make package VARIANT=release FORMAT=legacy` |
| Full build, both variants | about 5 minutes on 8 cores with a warm compiler cache | observed |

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
| The build's own report | every fragment option is in the final configuration, or the build stops; every patch applies |
| `kernel/dts/drivers.py --check`, run by the emulator check's `bound` case | the release kernel holds a driver for each of the 99 devices the deck's tree enables, or the device is listed with why it needs none |
| `kernel/dts/pads.py --check` | all 182 pads of the XZ table and the 15 NAND pads are in the tree: 48 with the stock table's value, 2 with the unit's where it differs, and 147 that the stock table leaves to the boot loader stated |
| `unit_capture/registers/compare_dts.py`, with the registers read off a unit | the built tree's mux mode, input select and pad value equal the unit's on all 189 pins of enabled devices; none is left alone |
| `tests/e2e/emulator/check.py` | the utility image and the emulator tree boot on the XZ machine: console, PMIC driver, ECSPI controllers, the microcontroller nodes binding to mculink, GPIO interrupts, our modules loading |
| sibling services `tests/unit/xs/test_legacy.py` | the slot image's header and checksums as `bootm` checks them, the two parts and their padding, the root image kept clear of the `zImage`, an image longer than U-Boot reads refused |
| On the unit, by probes run from RAM | SDMA on its ROM scripts (patches `0002`, `0003`): no warning or error line; SDMA holds transmit and receive for each SSI and no ECSPI holds a channel; both DSP links take silence, alone and together from two real-time threads, with no underrun and one SDMA interrupt a period. Every enabled device has its driver, with no line at warning level or above and no deferred device. With the tree's policy words, core 3 is isolated and without a tick and every device interrupt is on cores 0 and 1. The twelve key LEDs are the keys the tree names. The touch controller reports raw X, Y and pressure 0 to 4095, X running right to left and Y top to bottom, about every 7 ms while touched, matching the stock program's reads. Patch `0005` releases the USB-A hub at start, and the hub and a stick behind it appear with nothing run. Patch `0004`: the flip event's sequence rises by one a flip, and a refresh is 16.24 ms with the LVDS clock from the video PLL |

Not covered anywhere: the release kernel (it is built, and nothing boots it: the emulator
needs the utility fragment's stand-ins). The deck tree's display, sound, Ethernet, USB and
PMIC nodes have no QEMU model, so the emulator tree turns them off: what covers them is the
unit's row above.

## Decisions

Those that apply across the system are in
[decisions.md](../../../design/decisions.md): the submodule and patch files, the appended tree, the NAND table, the PMIC on the first boot, no codec module for
the DSP. Specific to this component:

| Decision | Because |
|---|---|
| The tree takes no size, inversion or fuzz properties for touch: raw values out, calibration in the program | what a program reads is the `tsc2007` driver's event node as measured on the unit ([How it is checked](#how-it-is-checked)): `ABS_X`, `ABS_Y` and `ABS_PRESSURE` raw, 0 to 4095, X running right to left and Y top to bottom, `BTN_TOUCH` around each touch, a report about every 7 ms while touched and none otherwise. A second place for the panel's geometry would be a second place for it to be wrong |
| Objects in `build/kobj/`, none in the source | the source is an upstream checkout; anything written into it would show as a change of ours |
| Device trees are compiled outside the kernel build | adding a tree to the kernel's Makefile is an edit to the source, and every edit must be a patch |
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
| On the unit: none of the four variants has been started through loader B as a FIT, nor `recovery-stock` through loader A; the recovery boot, the trees' own command lines and the watchdog hand-over are shown on the emulator only (QEMU places the kernel; no loader runs) | |
| `ASSUMED` in the tree: the glass size, the backlight enable pulse (`kernel.backlight`), `PNL_REQ` polarity (it read low throughout on the unit and was never seen asserted), PMIC rail use. The touch plate's values are stock's, and the raw readings match stock's ([How it is checked](#how-it-is-checked)) | `kernel.dts-assumptions` |
| Master clock ratio and clock roles on the DSP links: **to measure** | `kernel.dsp-clocking` |
| The sound card binds on the unit ([How it is checked](#how-it-is-checked)) and never in the emulator, which has no SSI model. That anything written reaches the DSP's master output is **unverified** | `kernel.first-sound` |
| The SDMA interrupt lands on core 0 on the unit (343 of 343); stock keeps its audio SDMA interrupt on core 3, the audio core here too. No affinity is stated for it | `supervisor.rt-policy` |
| The twelve key LEDs are on or off: the tree gives each line to `leds-gpio` (brightness 0 or 1), as stock drives them (it rewrites every line about every 20 ms with its present value; USB 1 and MIDI blink at about 247 ms). A key that is off still glows faintly. The program will want three levels a key (off, dim, full), each on its own and changed within a frame, as a brightness range on each LED class device | `kernel.key-led-levels` |
| Enabled in the tree and never exercised on the unit: the USB device side (no gadget configured, never plugged into a computer under our kernel), the second USB-A port and both ports' over-current lines, the watchdog (present; opening it starts it) | |
| The Ethernet switch is set up by the stock boot loader before our kernel starts, and our kernel does not talk to it, drive its reset or use its interrupt; whether a kernel started by kexec finds it still set up has not been looked at as a question (the network has worked after each kexec so far) | |
| The PMIC's rails under stock are the settings this kernel reads, except the two core rails, which stock moves with the CPU's speed (1.25 V at one reading against 1.375 V here); whether to scale them with the frequency here is open ([hardware](../../../boards/xdj-xz/hardware.md#power-reset-and-the-power-switch)). The authentication chip at 0x10 on the PMIC's bus is not needed and has no driver | `kernel.dts-assumptions` |
| No clock device: `RTC_CLASS` is not configured, so the SoC's RTC node has no driver; the board keeps no time while off, so a clock would only count from each start | `kernel.cmdline` |
| The USB-A hub: not looked at are what the six other registers stock writes at start are for (they are not needed for the hub to appear; port charging is one guess), the hub across a stick pulled and replaced, over-current on a port, and resume, which the kernel does not do yet | |
| Both DSP links have carried silence on the unit, alone and together; neither has carried a tone, and nothing has been heard at the master output | `kernel.first-sound` |
| No capture stream for the DSP's record output: `simple-audio-card` takes one codec per link and the generic transmitter is playback only | `kernel.dsp-record-input` |
| The service manual's MAIN sheets for the connectors (1/15) and audio (6/15, 15/15) are not read | `kernel.schematic-sheets` |
| Under the fully pre-emptible kernel every interrupt handler is a thread at the kernel's default real-time priority (50), on any core: none of ours has a stated priority or core yet | `supervisor.rt-policy` |
| UBI's reserve for bad blocks is the kernel's default, 20 blocks in every 1024 of the whole chip: 40 of the 80 in the settings partition, which leaves a new volume 34 (seen on the emulator). The stock volume uses 74 | `kernel.ubi-reserve` |
| The release configuration carries the gadget's audio function (`USB_CONFIGFS_F_UAC2`), which the unit shows the SoC never presents: MIDI and HID only. It goes when the gadget is configured | `supervisor.gadget` |
| The deck has no clock that survives power-off (the unit's SNVS clock starts at 1970), and the kernel has no driver for it. The time must be set at run time from a source that is not chosen: files the deck writes to a stick are misdated until then | `kernel.cmdline` |
