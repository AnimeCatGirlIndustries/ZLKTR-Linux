# kernel: spec

## Purpose

The Linux kernel the deck runs: this fork of Linux, branch `xdj-xz/7.3`, which is the upstream
release v7.3.4 with each change of ours as a commit, the XZ's device trees, the configuration
fragments, and the microcontroller link driver ([mculink](../../mculink/README.md)) built in.
It produces, for each variant, the kernel image and the device tree blobs, kept by key in the
kernel store ([xz/README.md](../../../README.md)). Its consumers are the deck's project
(zlktr-xz: the supervisor, the deck program and their roots), which pins one build in its
`kernel.lock`; the packager and delivery (zlktr-services); the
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
| `drm/imx: ipuv3-crtc: turn vblank on only at the enabling commit` | the display controller's driver switches vblanks on in the commit that enables the CRTC, not in every commit | upstream calls `drm_crtc_vblank_on` at every commit, and each call adds one to the vblank count: with a flip a frame the flip event's sequence rose by two a frame on the unit (924 flips, 1846 counts, the interrupt once a frame), so a gap in it no longer meant a frame shown again, which is what the deck program reads from it (zlktr-xz's [screen spec](../../../../../zlktr-xz/docs/components/deck/spec/screen.md#the-units-display): refreshes skipped between two flips are counted in `repeated`). The emulator's display is another driver and never showed it. With the change the sequence rises by one a flip on the unit ([how it is checked](#how-it-is-checked)) |
| `usb: misc: a driver that releases a TUSB4020B hub configured over SMBus` | a new small I2C driver, `USB_HUB_TUSB4020_SMBUS`, matching `ti,tusb4020b`: at probe and on resume it writes 1 to the hub's Device Status and Command register (0xf8), which clears `cfgActive` | the deck's USB-A hub is strapped for configuration over I2C1 and, by its data sheet, does not connect on its upstream port while `cfgActive` is set; stock clears it from a start-up script, upstream has no driver that does. The hub's reset defaults are kept: the six other registers stock writes are not needed for it to appear |
| `usb: hub: no autosuspend for the TI TUSB4020B (0451:8027)` | the deck's USB-A hub joins TI's TUSB8041 in the hub driver's `HUB_QUIRK_DISABLE_AUTOSUSPEND` list: it stays active with its ports empty | upstream autosuspends an empty hub at once (delay 0) and relies on it signalling remote wakeup for a connect; whether this part does is not shown, and on the emulator's model a stick plugged within 50 ms of the other port's being pulled was never seen. Its TI sibling is already listed for the same reason; the deck runs from the mains, so an idle hub's few milliwatts are nothing to save. Checked by zlktr-xz's test-deck on key `9f68b230790d`: the hub reads `active` with both ports empty, and a stick plugged tens of milliseconds after the other's pull is seen every time (both failed on the key before); not shown on the unit |
| `drm/imx: ipuv3-crtc: a flip's event goes out at a frame's end that followed its commit` | the end-of-frame interrupt gets a handler in interrupt context (`IRQF_NO_THREAD`, not `IRQF_ONESHOT`) that counts each frame's end; a commit notes the count as it arms its event; the handler that does the work, now that interrupt's thread, sends the event only once the count has moved | upstream sends an armed event whenever the handler runs. Under `PREEMPT_RT` the handler is a thread: run late, after a commit that followed its frame's end, it sent that commit's event a refresh before the IPU took the buffer ([Page flips](#page-flips): 20 of 20 made on the unit, none with the change). The program takes the event's time for the refresh's and draws into the buffer the event frees |
| `drm/imx: ipuv3-crtc: a frame's end from while the interrupt was off is not delivered when it is switched on` | the end-of-frame interrupt is masked at once when vblanks are switched off (`IRQ_DISABLE_UNLAZY`), and what the IPU's status register latched meanwhile is dropped before it is unmasked (`ipu_idmac_clear_channel_irq()`, new in the IPU's core) | a commit switches the interrupt on as it arms its event; a frame's end from the time it was off, re-sent by the interrupt core or still latched in the IPU, arrived right after and sent the event at once: the first flip after the display was left alone went a refresh early (10 of 10 on the unit, none with the change) |
| `genirq: the thread of an interrupt with no effective affinity takes the interrupt's affinity` | when an interrupt's effective affinity is empty, its thread is put on the interrupt's own affinity mask | no chip sets an effective affinity for an interrupt of a chained domain (a GPIO bank's lines, the IPU's interrupts): the empty mask was refused and the thread left on every CPU, the isolated one included, whatever `irqaffinity=` said. Six threads on the deck: the IPU's two, the touch controller's, three link buses' |
| `drm/imx: ipuv3-plane: say how a plane's alpha is blended` | each IPU plane gets DRM's "pixel blend mode" property with its one mode: `Coverage` on a plane the display processor combines (its equation takes colours not multiplied by their alpha: the SoC's reference manual, 37.4.9.3), `None` on a plane with no display processor | upstream's planes offer formats with alpha and no such property, and the DRM core warns once a plane at every boot; without the property a program takes the pixels for pre-multiplied, which the hardware does not do |
| `drm/imx: the picture stays when its program goes` | a new setting of DRM's mode configuration, `keep_fb_on_close`, which imx-drm sets: a closed file gives up its framebuffers as `DRM_IOCTL_MODE_CLOSEFB` does, and one that a plane shows stays there | upstream takes a closed file's framebuffers off the planes, which switches the controller and with it the panel and the backlight off at every end of the program: [Between programs](#between-programs). The case `display.kept` |
| `net: fec: stop the controller at shutdown` | the Ethernet driver gets a shutdown hook that closes the interface | upstream leaves the controller receiving when the kernel shuts its devices down, so after a kexec it writes the next packet into a page the new kernel uses. Seen on the unit (2026-12-31, a load from the system on flash: a panic 0.64 s in) and on the emulator (2027-01-01, a load from a kernel without this: one 11.65 s in), both in sysfs, a live object overwritten. On the emulator the object's word at 0x110 of its page, where the old kernel's receive buffers put an IP header, was one: `45 00 00 2c`, IPv4, 44 bytes. On the unit the word at 0x124 reads as the end of an IPv6 sender's address, `::1`, as the routers there have. The case `net.fec-stopped` holds the receive ring inactive after a halt. A kernel without this hands the risk to whatever it starts; the one written to the unit's flash on 2027-01-01, key `6820ceec`, has it |
| `dmaengine: imx-sdma: stop every channel at shutdown` | the SDMA driver gets a shutdown hook: its interrupt off, every channel but the context loader's stopped, and none started after it | upstream leaves a cyclic channel running when the kernel shuts its devices down, so a sound stream still open at a kexec goes on writing its descriptors' status, and a recording its samples, into memory the next kernel uses. Found by reading the source, not seen as a fault: the deck's supervisor ends the programs before a restart. The case `sound.dma-stopped` holds every channel stopped after a halt. That a program which starts its stream again after the hook is refused is by the driver's lock and no case shows it: a halt leaves no time for one. No SPI controller of the tree uses the SDMA, so the links' last frames at a power-off, sent after the hooks, do not need it |
| `ASoC: imx-audmux: take the pads off the ports at shutdown` | the audio mux's driver gets a shutdown hook that selects its device's `init` pin state, if it has one | a warm reset keeps the pads' muxing and not the mux's ports, whose defaults drive the lines: the deck's then drove the DSP's clocks and deck 1's data until the next kernel's probe ([audio spec](../../audio/spec/README.md#starting-and-stopping-against-stock)). Read on the unit. The case `sound.pads-off-at-shutdown` reads the pads after a halt and after a reset that follows one or a panic |
| `ASoC: fsl_ssi: a panic turns the transmitter off` | the SSI's driver registers a panic notifier that clears the transmitter's enable while a playback stream is started | a panicked kernel stays up for 10 s before its reset with interrupts off and the DMA still cycling: the last buffer was repeated at the outputs until then. The case `sound.panic-silent` |
| `ALSA: pcm: silence after the last written frame can begin with a ramp` | a driver can set `silence_ramp` in a stream's runtime: the silence ALSA fills behind the last written frame then begins with that many frames from it down to zero, and a stream closed while it runs plays to its stop. No driver that leaves it 0 sees a change | a program killed while it plays ended its stream in a step from the last sample ([audio spec](../../audio/spec/README.md#starting-and-stopping-against-stock)); nothing but the kernel runs then. ALSA's own silence filling gives the place and the time; it has no ramp upstream. The case `sound.ends-in-silence` |
| `drm/etnaviv: skip the hang check when the hardware finished the job` | the GPU driver's job-timeout handler bails out, before reading any register, when the job's hardware fence is signalled | a job's runtime PM reference is dropped at its completion interrupt, before the scheduler's worker signals the job's own fence; a worker late by more than the 200 ms autosuspend let the handler read the front end of a core whose power domain was off. The evidence is the emulator model's log of two such reads, from `etnaviv_sched_timedout_job`, and the source; no check forces the race (`emulator.gpu-power-order`). On a deck such a read is an access to an unpowered block |

### Configuration

The configuration is built up, not cut down: `make allnoconfig` with our fragments as its
answers, so every option not named in them, or selected by one that is, is off. A fragment
option that does not reach the final configuration stops the build.

| Variant | Fragments | Started by | For |
|---|---|---|---|
| `release` | `xz-common`, `xz` | the loader | the deck in use |
| `utility` | `xz-common`, `xz`, `xz-utility` | the loader, or by kexec from a running kernel | the development image: the emulator, and the unit in development. Its trees also carry the supervisor's `dev` word (`XZ_UTILITY` when they are compiled), so the image runs the development plan with SSH |
| `recovery` | `xz-common`, `xz-recovery` | the loader, or by kexec from a running kernel | recovery, an update from a USB stick, and debugging, with an early console; it drives the display, the touch and USB sticks as every variant does, and has the mixer's link for the browse encoder and its keys, and the jogs' and the key lights for the maintenance program's self test (`usb.stick-recovery`; `kexec.recovery-stick`: started by kexec from the utility kernel with the stick left in; on the emulator, with no deck program running); like every variant it keeps the console of the boot before and a panic's record in the trees' ramoops region (`PSTORE_RAM`, `xz-common`); the region is fixed at 0x4d000000, 1 MiB, the same in every tree and reserved in loader B's own tree too, about 23 MiB below what B occupies (its page table, framebuffer, code, heap and stack, from about 0x4e700000 up, rewritten every boot) and above where B places a Linux payload (below 0x20000000), so a loader run between a crash and the read leaves it whole. On the unit RAM keeps it across a warm restart through the loader: the console of the run before, from its first line to the watchdog driver's `Device shutdown` (2027-01-01, key `01f713c1`). The kernel's own `Restarting system`, printed after that, is not in it: the last lines before a reset can be lost (`kernel.console-lag`). After a panic's restart it is shown on the emulator (`panic.restart`); across a watchdog's reset it is not shown. The recovery root is produced by zlktr-xz. |

Both loader copies on the unit are the same U-Boot 2026.10 build (xz-uboot `ebf48928`, 2026-11-22): it starts a FIT and passes its tree in `r2`, with no tags, no legacy image and no appended tree, so `xz-common.config` turns the tag support off (`ATAGS`, `ARM_APPENDED_DTB`, `ARM_ATAG_DTB_COMPAT` as `=n`). Stock loader A, which passed tags, is no longer on the unit (its bytes are kept in xz-uboot's captures for a restore); what was kept for it left with `kernel.stock-loader-removal`. Every variant
resets 10 s after a panic or an oops, and keeps a watchdog the loader started alive until init
opens it, for at most 30 s (`WATCHDOG_HANDLE_BOOT_ENABLED`, `WATCHDOG_OPEN_TIMEOUT`): loader B
starts it before it jumps, so a boot that hangs before the supervisor's open is reset and
comes back to the loader.

Every variant has kexec, for starting the next kernel from a running one (zlktr-services' `xs load`: [replacement-start.md](../../../../../zlktr-services/docs/contracts/replacement-start.md)). A kexec is not a power-on: the boot ROM and the loader do not run, and the devices are handed over as the previous kernel left them. A watchdog that runs is set to its longest time, 128 s, and serviced once by the previous kernel's shutdown (`imx2_wdt_shutdown`), so the next kernel starts with that and not with the loader's 60 s. On an SMP ARM kernel Kconfig allows kexec only with suspend support (`SUSPEND`, which brings `PM_SLEEP_SMP` and `HOTPLUG_CPU`), so every variant builds with it only as kexec's dependency (`xz-common.config`). A release image on the flash therefore takes a trial image over SSH, with no use of the network's boot path. Nothing uses suspend: the deck does not suspend (zlktr-xz's [supervisor, How a run ends](../../../../../zlktr-xz/docs/components/supervisor/spec/README.md#how-a-run-ends): with the power switch off the power controller takes the supply).

What kexec brought into the release variant, by its configuration compared whole against the
build before it (store keys `2f0e990a…` and `5673a1b1…`): thirteen symbols added, none removed
or changed (`KEXEC`, `KEXEC_CORE`, `ARCH_SUPPORTS_KEXEC`, `HOTPLUG_CPU`, `HOTPLUG_CORE_SYNC`,
`HOTPLUG_CORE_SYNC_DEAD`, `GENERIC_IRQ_MIGRATION`, `SUSPEND`, `SUSPEND_FREEZER`, `PM_SLEEP`,
`PM_SLEEP_SMP`, `PM_GENERIC_DOMAINS_SLEEP`, `CPU_PM`). No idle, frequency, tick, RCU, isolation
or scheduler symbol differs. The utility variant has had all thirteen throughout, and every
timing figure in these documents, on the emulator and on the unit, was taken on a utility
image. Two things follow for the release variant:

| | |
|---|---|
| Not measured | the audio period's wake on the isolated core on the unit under a release kernel with these symbols. It is read when that kernel is first in a unit's slot, as the audio spec measures it |
| Present and unguarded | `/sys/power/state` and each CPU's `online` file. Nothing in the deck's root writes them; a write by hand suspends the SoC or takes a core offline, and neither the kernel nor the supervisor refuses it |

The two cannot drift apart: the utility image is the release image plus the utility fragment,
and the utility fragment adds drivers and inspection only.

What the release fragment holds, by purpose:

| Purpose | Options (prefix `CONFIG_` left off) |
|---|---|
| The image | `THUMB2_KERNEL`, `CC_OPTIMIZE_FOR_SIZE`, `KERNEL_XZ`, `LD_DEAD_CODE_DATA_ELIMINATION`; `ATAGS`, `ARM_APPENDED_DTB` and `ARM_ATAG_DTB_COMPAT` off (the loader passes the tree) |
| The SoC | `ARCH_MXC`, `SOC_IMX6Q`, `SMP` with 4 CPUs, `VFP`, `NEON`, `HIGHMEM` (1 GB), the L2 cache and the Cortex-A9 errata, the GPT and TWD timers, CPU frequency (performance governor), thermal, OCOTP, power domains, pin control, GPIO, the UART console, I2C, the PF0100 and the SoC's own regulators, the watchdog, SDMA and the APBH DMA, PWM, the panel's LEDs on GPIO |
| What user space runs on | `ARM_THUMB` (user programs are Thumb-2), `COMPAT_32BIT_TIME` (Zig's standard library and older musl binaries make the 32-bit time calls), `FUTEX`, `EPOLL`, `SIGNALFD`, `TIMERFD`, `EVENTFD`, `SHMEM`, `INOTIFY_USER`, `IO_URING` (in every variant: the supervisor's loop is one ring wherever it is PID 1, recovery included; and the program's ring), ELF and script loaders, an initramfs (gzip), devtmpfs, tmpfs, proc, sysfs |
| Real time and isolation | `PREEMPT_RT` (fully pre-emptible), `HZ_1000`, `HIGH_RES_TIMERS`, `NO_HZ_FULL`, `RCU_NOCB_CPU`, `CPU_ISOLATION`, cgroups: memory, cpusets, CPU, I/O, pids, freezer. `RT_GROUP_SCHED` stays off. CPU hotplug is built in every variant, as kexec's dependency alone (above), and nothing takes a core offline before a kexec: the program's real-time threads and its pinned cores rely on that (zlktr-xz's [supervisor, The cgroups and the cores](../../../../../zlktr-xz/docs/components/supervisor/spec/README.md#the-cgroups-and-the-cores)). A run with a core offline is not a valid check |
| Modules | none: `MODULES` is off in every variant (`xz-common.config`), and the build checks it stayed off. Every driver, the link driver included, is built in |
| Display | `DRM`, `DRM_IMX` with the IPUv3 core, `DRM_IMX_LDB`, `DRM_PANEL_LVDS`, the PWM backlight, built-in `DRM_ETNAVIV` (Vivante, including the GC2000 3D core), 64 MB of CMA. The hardware tree exposes all three cores; the emulator tree disables 3D and vector graphics because those models are absent. No HDMI, TV encoder, parallel display, DSI, frame-buffer emulation or media subsystem |
| Touch | `INPUT_EVDEV`, `TOUCHSCREEN_TSC2007`, in every variant (`xz-common.config`) |
| Sound | `SND_SOC_FSL_SSI`, `SND_SOC_IMX_AUDMUX`, `SND_SIMPLE_CARD`, `SND_SOC_D810` (the sound card: [audio](../../audio/spec/README.md)); `SND_USB_AUDIO` |
| Control protocols | MIDI: `SND_RAWMIDI`, on which sit the USB audio driver's MIDI part (controllers plugged into the deck) and the gadget's MIDI function (the deck as a MIDI device to a computer). Open Sound Control needs no driver: it is UDP, so `INET` with `IP_MULTICAST`, and `IPV6` |
| The microcontroller buses | `SPI_IMX` and the link driver on it, `XZ_MCULINK` ([mculink](../../mculink/spec/README.md)), built in, in `xz-common.config`: every variant has the power controller's link and the mixer's |
| Storage | raw NAND: `MTD_NAND_GPMI_NAND`, `MTD_OF_PARTS` (the tree's `fixed-partitions`; without it the chip is one unpartitioned device, as the emulator's NAND model showed), UBI without fastmap (every attach scans the partition: a read-only root never writes one, [flash root](../notes/flash-root.md)), UBIFS with zstd; `MTD_CMDLINE_PARTS` off (the partitions are the tree's alone; no command line names them); UBI and UBIFS in every variant, recovery included. USB sticks, in every variant too: SCSI disk, USB storage; MS-DOS and GPT partition tables; exFAT and no other file system for a stick (the owner's decision: one format, with its check tool in the root; a stick in another format is not mounted). SD: SDHCI, in `xz.config` |
| USB | in every variant the ChipIdea host with its i.MX attachment (`USB_CHIPIDEA_IMX`), the MXS PHY and the USB-A hub's driver; in `xz.config` the device side; keyboards and mice (`USB_HID`, read through evdev); the gadget through configfs with the HID, MIDI and UAC2 functions |
| Network | `FEC` with a fixed link, IPv4 and IPv6, UNIX and packet sockets. No wireless, no Bluetooth, no CAN |

What the utility fragment adds:

| Purpose | Options |
|---|---|
| The emulator's stand-ins | `VIRTIO_MMIO` with the random-number driver: the machine fills one of the emulator tree's transports with its entropy source. The virtio network driver is built too, and the machine gives it no device: its network is the deck's own Ethernet, the FEC (no input driver: the machine has the deck's own touch controller; no display driver: the machine has the deck's own display path; no loopback card: it has the deck's own sound card, on its SSIs: [audio](../../audio/spec/README.md)). No block driver and no ext4: the emulator's storage is its NAND model, through the release image's drivers |
| The emulator check's tools | `SPI_SPIDEV`, `GPIO_CDEV` (its wire-level part) |
| Looking inside | `DEBUG_FS` (the link counters), `KALLSYMS` with `KALLSYMS_ALL` and `DEBUG_BUGVERBOSE` (names in an oops and for probes), `IKCONFIG_PROC` |
| Probing without a rebuild | `FTRACE` with the function tracer and dynamic ftrace, `KPROBE_EVENTS` and `UPROBE_EVENTS` (kprobes and uprobes placed at run time through tracefs), `PERF_EVENTS`, and the real-time latency tracers `OSNOISE_TRACER` and `TIMERLAT_TRACER`. Development never needs a kernel build to look at a function, an event or a latency. One caution, seen on the emulator: a kprobe on a function's first instruction panics the kernel when that instruction is a 16-bit push of some register lists (`do_sys_openat2`'s), in kprobes' emulation of it; the entries of `ksys_read` and `vfs_read`, and `do_sys_openat2+4`, take a probe. Place a probe past such a push, or use the function tracer |
| Sound, looking inside | `SND_PROC_FS` and `SND_VERBOSE_PROCFS`: a running stream's negotiated format, rate, period, buffer and position in `/proc/asound` |
| Development on the unit | `I2C_CHARDEV`, for probing a device on an I2C bus that no driver of ours holds; `NVMEM_SYSFS` (the fuse words as a file, read back by the emulator check's `fuses` case) |

Not in either: the BPF system call, debug information, the device mapper. The probing costs
the utility kernel 1.2 MB compressed and 3.7 MB unpacked over the release kernel's 2.7 MB and
6.5 MB, which is why the release kernel has none of it: an oops there prints addresses, and
the release variant's `System.map` from the same build turns them back into names.

### The build

`xz/build.sh`, run in `xz/kbuild.Dockerfile`'s container by `xzk build`
([xz/README.md](../../../README.md) has the commands, the store, the key and the kept source
and object directories). The source is the commit's archive; objects go to `$KOBJ/arm-<variant>/` and outputs to `$OUT/<variant>/`.

A build carries nothing of when, where or by whom it was made, so the same inputs give the same
bytes. Three things hold that, and a change to any of them is a change of key:

| What | Where | Why |
|---|---|---|
| The kernel's build user and host (`zlktr`), build count (1) and timestamp (the epoch) are fixed | `xz/build.sh` | the version line reads the same from every build |
| `LOCALVERSION` is set, empty | `xz/build.sh` | past the `v7.3.4` tag the kernel would add `+` to the release; it stays `7.3.4` |
| The container is Debian 13.7 with packages from a dated snapshot (`SNAPSHOT` in the Dockerfile): gcc 14.2.0-19, binutils 2.44-3, Zig 0.17.1 | `xz/kbuild.Dockerfile` | another snapshot is another compiler. The compiler's version line is recorded in the manifest and must be the same in every variant |

No build path reaches the image, so where the object directory is mounted does not matter.

For each variant in `VARIANTS`:

| Step | Output |
|---|---|
| `link.zig`'s host tests, once, before any kernel | the build stops on a failure |
| `allnoconfig` with the variant's fragments as its answers, then the value check: every `CONFIG_X=value` asked for is so in the final configuration, and a `=n` was not selected back on | the build stops on a miss. It has caught `HOTPLUG_CPU` returning through kexec, `PSTORE` needing `MISC_FILESYSTEMS`, and `SERIAL_EARLYCON` reachable only through `SERIAL_IMX_EARLYCON` |
| `zImage` built | `zImage`, `config`, `System.map`, `version.txt` |
| The unit's and the emulator's trees compiled with the kernel's headers and its `dtc`; the utility variant's with `XZ_UTILITY` defined, the recovery variant's from the recovery sources under the same output names | `imx6q-xdj-xz.dtb`, `imx6q-xdj-xz-emu.dtb` |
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
| Microcontrollers | one `mcu@N` per microcontroller under `&ecspi2` to `&ecspi5` | the binding is [mculink's](../../mculink/spec/README.md): a compatible per kind, `label`, and `ready-gpios` on the three whose line gates a transfer. `request-gpios` on `erp` and `panel-update` states their `REQ` line as wiring: an output their firmware holds low as the deck runs, which no driver takes. ECSPI4 has `cs-gpios` for its two devices; the other three buses have no chip select. The lines beside the buses (`CONT`, `ERP_WRITE`) are named in `gpio-line-names` and belong to no node |
| Sound | `sound`, `audio-codec` (`pioneerdj,d810`), `&audmux`, `&ssi1`, `&ssi2` | `simple-audio-card` named `ALPHATHETA,D810` (card id `ALPHATHETAD810`), two I2S links with the DSP's end as bit-clock and frame master. PCM device 0 is deck 1 (SSI1 through AUD3), device 1 is deck 2 and the DSP's record output (SSI2 through AUD5). The card's contract, the codec driver and the links on the wire: [audio](../../audio/spec/README.md) |
| Display | `panel` (`panel-lvds`), `&ldb`, `backlight` (`pwm-backlight` on PWM1) | 800x480, 30 MHz over 928 x 525 total: 61.58 frames a second (16.24 ms a frame), as the stock system on the unit reports it, 18-bit; the backlight's levels 0 to 3,300 rise with the light, default 1,184, stock's setting 3 ([The backlight](#the-backlight)). The LVDS clock's selector is assigned to the video PLL on `&clks` ([board values](../notes/board-values.md), `clk.ldb_di0_parent`): the kernel registers that selector read-only and moves it only while it sets the clocks up, from this assignment, so the tree is the one place it can be chosen. The LVDS driver then asks the selector for seven times the pixel clock, and the request passes up to the PLL |
| Touch | `touchscreen@48` under `&i2c3` | `ti,tsc2007`, the part the unit runs; interrupt `gpio4_14`. On in the emulator's tree too: the machine models the part (xz-emu `eeb815e`), set over QMP; with the pen line as `gpios` the driver reports a reading of Z1 = 0 as its greatest pressure, so a release between its look at the line and its readings gives one report at full pressure before `BTN_TOUCH` 0 (emu, 6 of 10 releases on the model; the unit's event stream around a release is not recorded) |
| Storage | `&gpmi` with fixed partitions | stock's `boot`, `bb1`, `env`, `kernel_a` and `kernel_b` where the loader reads them (0 to 25 MiB); `ubi`, 25 MiB to 255 MiB, the root and the deck's volumes ([flash root](../notes/flash-root.md)); `bbt`, the last megabyte, untouched; no `nand-on-flash-bbt` |
| Ethernet | `&fec` | RMII, `fixed-link` at 100 Mbit full duplex, the 50 MHz reference clock from the SoC |
| PMIC | `pmic@8` under `&i2c2` | `fsl,pfuze100`. The eight rails the schematic shows feeding the SoC, the memory, the board's 3.3 V and the USB VBUS pins are `regulator-always-on`, each with what it feeds; the six that feed nothing (SW4, VGEN1 to VGEN4, VGEN6) are not, and the regulator core switches the LDOs among them off after start ([board values](../notes/board-values.md), `pmic.rails`) |
| GPIO lines | `gpio-line-names` in `&gpio1` to `&gpio7` | each line that carries a net has the schematic's name for it (`ERP_REQ`, `PNL_CONT`, `LANHUB_xRST`, `USB1_OCS`, the boot straps and so on); names only |
| USB | `&usbh1` host, `&usbotg` peripheral; one of the tree's two GPIO hogs holds the hub's reset high (the other, the LAN switch's reset, is with the Ethernet); the redrivers are not fitted and their lines are not driven; the USB-A hub is a node at 0x44 on `&i2c1` (`ti,tusb4020b`), released onto host 1 by the TUSB4020B driver (above). The emulator's tree has it too: the machine models the hub, held off the port until the driver's write, with the unit's descriptors (xz-emu `b47d73f`) | |
| LEDs | `leds` (`gpio-leds`) | the twelve key LEDs, `xz:<name>`, off at boot. The two debug LEDs are drawn not fitted and are not described; their pads are parked |
| Pins | `&iomuxc` | generated from the stock pad table (below) |
| SD | `&usdhc3` | disabled: the board has no socket; the lines end at a debug header that is not fitted |

Where each line and polarity comes from is in the tree's comments and in
[board measurements](../notes/board-values.md). Four marks are used
in the tree: `stock:` (the vendor's board file or driver), `manual:` (the service manual's
schematics, by sheet), `firmware:` (a microcontroller's firmware, as
[mculink's documents](../../mculink/spec/README.md) have it) and `unit:` (read or seen on the
unit). Nothing in the tree is marked assumed: the last two such entries, `PNL_REQ`'s polarity
and the PMIC's rail use, were settled from the firmware and the schematic on 2026-12-05
([board values](../notes/board-values.md), `mcu.side_lines`, `pmic.rails`). Every MAIN sheet that carries a pin the tree describes has
been read, by the kernel position on 2026-12-05.

### `xz/pads.py`

Translates a pad table of the stock 3.0.101 board header into mainline pin entries,
matching by register offsets, mux mode and input select, never by name.

```
uv run --project xz python xz/pads.py <stock kernel tree> <mainline kernel tree> [array]
uv run --project xz python xz/pads.py <stock kernel tree> <mainline kernel tree> [array] --check <file.dts>
```

The stock kernel tree is the one in the vendor's GPL release for the XDJ-XZ (under
`pioneerdj_xdj_xz/BUILD/linux-3.0.101/`); the tool reads three headers of it. `--check` follows
no `#include`, so it is given the deck's tree, `imx6q-xdj-xz.dts`.

`array` defaults to `mx6q_xdj_pads_rev8` (the XZ). Without `--check` it prints
`MX6QDL_PAD_... 0x<config>` lines grouped under the stock comments; a pad the stock table
leaves without pad control comes out as `0x80000000`, a place to fill with the unit's value:
the deck's tree states every pad. With `--check` it exits non-zero unless every pad of the
stock table is in the `.dts` with the same macro and:

| The stock table | The tree |
|---|---|
| gives a value | has the same value, unless the pad is in the tool's `FROM_UNIT` or `FROM_BOARD` table, where the tree has the value listed there |
| gives none | states a value, with the forced-input bit as the stock table has it. The value is the unit's register, unless the pad is in `FROM_BOARD` (a pull set to agree with the board's own pull or the line's meaning, or no output driver on a pad that only receives; the tree has the value listed there). The unit's values are those the archived deck project's archived `unit_capture/registers/compare_dts.py` held the built tree against (to come here with its reader: `kernel.register-reader`) ([board values](../notes/board-values.md#pads-and-gpio)) |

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
`bound` case shows on the utility kernel. It exists because the release kernel is booted before
the unit by one case alone (`kexec.round`), which looks at few of its devices.

### Packages

This project packs nothing. zlktr-services' `xs package` makes the one envelope, a FIT (the kernel,
the tree and, where the image has one, the root, each hashed), from a variant's files in the store and
a root from zlktr-xz (its `zig build root-publish`). Its
[image-package.md](../../../../../zlktr-services/docs/contracts/image-package.md) owns the format and
the identity rules; the memory layout is the loader's
([xz-uboot's packaging.md](../../../../../xz-uboot/docs/packaging.md)).

### Recovery device tree

Recovery retains the complete board tree and adds `xz-recovery.dtsi`: of the five
controllers only the panel's is off (the browse encoder, its push, MENU and BACK are in the mixer's
replies; the jogs and the twelve key lights are there for the maintenance program's self test, the
cases `link.recovery` and `leds.recovery`), and the USB-B port (`&usbotg`) is off, for the
variant has no USB device side to give it. The touch controller is there as in every variant. The
audio links' eight pads rest as inputs, by the pin controller's hog: no driver of the audio mux is
there to take them over from a kernel or a reset before (the case `touch.recovery`). The USB-A host and its hub stay on, the host's
controller numbered 0 where the deck's tree has it as 1; a socket's own path (`1-1/1-1.2`, USB 1;
`1-1/1-1.1`, USB 2) is the same. Every tree reserves the ramoops region
([What loader B hands over](#what-loader-b-hands-over)).

### The restart words

A program says how the deck is to come back by restarting with a word (`reboot(2)` with
`LINUX_REBOOT_CMD_RESTART2`). Every variant's tree has the SRC as a syscon with the standard
`syscon-reboot-mode` child, which writes the word's bits into `SRC_GPR10` (offset 0x44, mask
0x4000001c) before any device is shut down. A warm reset keeps the register and only a power-on
clears it; no flash is written. The loader is to read the bits, clear them and choose by them its
picture, the kernel it starts and the words it adds to the command line. The one on the unit does this
for bit 30 alone: with it `maintenance`, `update` and `failed` start the deck as always, and their
bits stand.

| Word | Bits 4:2 | Bit 30 | Asks for |
|---|---|---|---|
| `normal`, or a restart with no word | 1 | 0 | the deck as always |
| `maintenance` | 2 | 0 | the maintenance program |
| `update` | 3 | 0 | the update under way to go on |
| `failed` | 4 | 0 | the maintenance program, because the deck's program would not stay up |
| `secondary`, `secondary-maintenance`, `secondary-update` | 1, 2, 3 | 1 | the same through the loader's second copy, which the boot ROM starts for bit 30 |
| a power-on | 0 | 0 | |

A word that is none of these writes nothing, so what stood before stands. The words a kernel
knows are listed in `/sys/class/reboot-mode/syscon-reboot-mode/reboot_modes`. Bits 0 and 1 are the link
driver's ([mculink](../../mculink/spec/README.md)) and outside the mask. A panic's restart, the
watchdog's and a kexec write nothing either: the register holds what the restart before them left, less what the
loader cleared. The case `restart.modes` reads the register after each restart; that the loader takes it
is xz-uboot's to show, and a warm restart into the second copy on the unit zlktr-services' and
xz-uboot's (`xs bootloader restart --mode secondary`, step 5a of xz-uboot's
[cutover.md](../../../../../xz-uboot/docs/cutover.md#the-steps)).

### One kernel started by another

Every variant has `KEXEC` and can start every other. The kernel that ends shuts its devices down as
for a restart: the links stop at a frame's end, the sound's and the network's DMA are stopped, the
audio pads rest, the display and its backlight go off. What the next one is given is the loader's, by
way of the tree and command line that its starter loads with it: a word for the root's place, and no
picture (the `/chosen/framebuffer` node stays disabled). A UBIFS volume left mounted is replayed from
its journal. The case `kexec.round` goes from utility to recovery and back, to recovery, to release and
to recovery with no reset between, and in each finds the volume the one before wrote, the display, the
touch controller, the links, the restart words and, but for recovery, the sound card.

### The command line

Each tree's `/chosen/bootargs` is the whole command line, and the one place it is written:
zlktr-services' packager takes it from the packaged tree alone, refuses a spec that names a
command line of its own, and refuses a line with a bare word after `rdinit=` or `init=`. It
passes the tree's words through unchanged and adds `zlktr.image=`; loader B adds only
`zlktr.source=`, as zlktr-services' kexec does. The loader on the unit until its next write
(build 97c90f7b) still adds the word under its old prefix.
These words are the supervisor's.
The words `dev`, `emu` and `recovery` are the supervisor's plan words, and `rdinit=/init` (a RAM
root) or `init=/sbin/supervisor` (the release root on flash) name zlktr-xz's init: a change to
them is made here and in zlktr-xz together. Every bare word stands before `rdinit=` or `init=`:
the kernel hands a word with no `=` that it does not know to init as an argument, and either
word discards those collected before it, so a bare word after it changes what init is run with
(a shell given `dev` runs the directory `/dev` as a script and exits).

| Words | From | For |
|---|---|---|
| `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 dev ubi.mtd=ubi rdinit=/init` | the deck's tree, utility variant | the audio core kept clear; the RAM root the loader brings; UBI attached to the `ubi` partition as in release, so development uses the same writable volumes (`config`, `data`) the release image does |
| `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 dev ubi.mtd=ubi root=ubi0:system rootfstype=ubifs ro rootwait init=/sbin/supervisor` (`dev` while the deck is developed: the supervisor's development plan, SSH by key, the owner 2026-12-06) | the deck's tree, release variant | UBI attached to the `ubi` partition (no fastmap: every attach scans the partition), the `system` volume mounted read-only as the root, the supervisor run on it as init ([flash root](../notes/flash-root.md)) |
| each of the two with `emu` before `rdinit=` or `ubi.mtd=` | the emulator's tree | the supervisor's plan word on the emulator; the machine is started with no `-append`, so it starts on these words |
| `console=ttymxc0,115200 earlycon loglevel=7 recovery rdinit=/init`, with `emu` in the emulator's | the recovery trees | the supervisor's recovery plan and the early console; UBI is built in but not attached at boot: recovery formats, attaches by hand and lays out the `ubi` partition (`xs flashroot`) |
| `zlktr.source=tftp`, `nand-b` or `nand-a` (`kexec` after a kexec) | the loader, after the tree's words (a kexec: zlktr-services' `xs load`) | where the image came from, for the supervisor |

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
| The Ethernet address, on the node the `ethernet0` alias names (`&fec`), from the factory environment block after its checksum | the FEC driver takes the tree's address | the one owner: the supervisor reads the environment's only to compare, and sets none |
| `/memory` | the tree's own: 1 GiB at 0x10000000 | B writes the same value, and refuses to boot unless the memory controller reports exactly 1 GiB |
| WDOG1 running, 60 s, started about 15 ms before entry (after the FIT is verified and the display is off) and not serviced by B again | `WATCHDOG_HANDLE_BOOT_ENABLED` keeps it alive until init opens it, for at most 30 s (`WATCHDOG_OPEN_TIMEOUT`); a boot that hangs before the supervisor's open is reset and comes back to the loader | xz-uboot `f16f9081` |
| The ramoops region, 0x4d000000, 1 MiB, reserved (`no-map`) in B's control tree; B's check fails if its stack comes within 1 MiB of the region's end | the same range in `xz-recovery.dtsi`; `PSTORE_RAM` in the `recovery` variant. Both move together | xz-uboot `f16f9081` |
| The LAN switch released from reset and its SoC port forced up over MDIO | none: the link is `fixed-link`, and the kernel does not talk to the switch | a kernel started by kexec relies on the loader that ran first |
| The panel lit with B's picture at stock's luminance setting 3 (a duty of 64 %, `PWMSAR` 2,115 of 3,300: the duty of the tree's default level, 1,184 of 3,300, from a loader built with this tree, which xz-uboot's `reference/device-tree.json` records), and the tree's `/chosen/framebuffer` node enabled and filled in | [The display from loader B](#the-display-from-loader-b) | shown on the unit (below): the installed loader (`386283b6`, both copies) leaves the panel lit, by an earlier tree's figure, 846 of 1,320 at 50 kHz, and the node enabled. A loader that blanks the panel and stops the IPU before the jump, as an earlier build of xz-uboot's did, leaves nothing running, and the kernel starts the display as before |
| `/chosen/u-boot,bootconf` | none; user space reads it | |
| `/bootstage`: B's boot-stage records, below | none: no driver binds it, and it stays readable under `/proc/device-tree`. The kernel must not reset the SNVS low-power counter the records are joined to: `RTC_CLASS` is off, so no driver touches it | a clock driver (`kernel.cmdline`'s gap) has to keep the counter running |
| `SRC_GPR10` bit 30 cleared early in B | every tree's `reboot-mode` sets it for a `secondary` restart, and bits 4:2 for how to come back: [The restart words](#the-restart-words) | the loader on the unit does not read bits 4:2 yet |

`/bootstage`, as xz-uboot states it (the archived deck project's boot-time probe, archived, read it and joined the
counter to `CLOCK_MONOTONIC`; zlktr-xz has no reader of it):

| Property | Is |
|---|---|
| `snvs-lpcr` | the SNVS `LPCR` register at fix-up time; bit 0 is the counter enabled |
| `snvs-srtc-enabled-by-loader` | 1 when B started the counter because it was stopped |
| `stage@0` to `stage@3` | in order `magenta visible`, `handover`, `ipu running`, `kernel jump` (with the display handed over; `backlight off` and `ipu stopped` in B as committed today); each has `name`, `mark` (B's timer in microseconds, wrapping at 2^32) and `snvs-lp-srtc` (two cells: `LPSRTCMR & 0x7fff`, then `LPSRTCLR`, a 32,768 Hz count). A stage not reached holds zeros |

### The display from loader B

B leaves the panel showing its picture: IPU1's interface 0 scanning out through the LDB's
channel 0, the LVDS clock from the video PLL at 210 MHz, the backlight on. The kernel keeps
that picture until the program's first mode set. Every step below acts only on what it finds
running, so a kernel started with the display off (the emulator placing the kernel itself, a loader that blanks it)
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
nothing: the path zlktr-xz's `test-deck` takes. Started through loader B, which lights its display, the
kernel takes the steps above: xz-uboot's standing case asserts them in order (the PLL kept,
simpledrm on B's framebuffer, the IPU kept at probe with no reset, imx-drm bound and
simpledrm's card gone, exactly one reset at the program's first mode set, frames counted
after it), first passed on key `af718bc9b3ab`.

On the unit (2026-11-20, B's hand-over build, the utility variant of key `dca9316cdad0`, read by
xz-uboot and the archived deck project's Display/GPU from the running kernel):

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

Observed on the unit on key `7c90ab82b7b8` (2026-11-20): B's picture holds through the
download and the kernel's start and goes straight to the program's view, with no blank and no
change of brightness, at the default level throughout.

On the unit again on 2026-12-05, a restart through the installed loader (`386283b6`) into the
utility variant of key `488803d9aad8`: the video PLL kept at 0.000 s, simpledrm on the
framebuffer at 0.294 s, the IPU's display kept at 0.296 s, imx-drm bound at 0.80 s, the
program's mode set at 1.682 s and the takeover at 1.768 s, its reset 8,419 us;
`/chosen/framebuffer`'s status read `okay`. By the owner's eye across that restart: no dark
interval and no change of brightness.

The backlight, as found on the way: pwm-backlight's probe applied a duty of zero to a PWM it
found running before applying the level (changed: a PWM found enabled keeps its duty through
the probe). The kernel's own clock starts 2.5 s after B's jump: the `zImage` unpacking itself
and the earliest boot.

### Between programs

The kernel holds the picture, the display controller, the backlight's power and its level across the
end of any program, by its closing the display, a crash or a kill. Nothing is written at the end: the closed file
gives up its framebuffers, the plane still holds the one it shows, and the controller goes on reading
that memory. A program does nothing for it, and the kernel draws nothing: the last picture stands.

| | |
|---|---|
| The next program's first commit | a page flip, with no mode set, if it asks for the same mode, pixel format and line length (the deck's: 800 x 480, XRGB8888, 3200 bytes); `ALLOW_MODESET` may be given and changes nothing (by reading: the case uses the older call, SETCRTC). Another format, size or line length is a mode set, and the display goes off and on (by reading) |
| The memory | the picture left on the screen, 1.5 MB, until that commit takes it off |
| Every plane | stays, not the first alone: a program that takes the display switches off a plane it does not use (by reading) |
| The light | as the program left it, a level half way through a rise included |
| A program killed with a flip waiting for the graphics core | the flip goes through with the drawing cancelled, so the picture left can be the buffer's one before, whole and some frames old. By reading |
| A flip whose frame's end never comes | does not hold the program's end, for the close makes no commit. The next commit waits for it, and so does the kernel's shutdown, 10 s for each object. By reading: no case loses one |
| To switch the display off | a commit that says so; or removing the framebuffer on the screen (`RMFB`), which a program therefore must not do at its stop. The light alone: the backlight's own files |
| A restart, a power-off, a kexec | switch the display off, at the kernel's shutdown: the picture's memory is the ending kernel's |

The case `display.kept` reads the controller, the picture, the light and the memory over a kill, a
program's own end and a kill again.

### The backlight

The LED driver is an IS31BL3555, IC303 on the main board (service manual, MAIN 2/15; the part's datasheet, ISSI's preliminary revision 0A and
the only one found).
It has two inputs from the SoC:

| Pin | Net | What it does |
|---|---|---|
| EN/PWM | `BL_EN`, `gpio5_19` | enables the driver; low shuts it down |
| APWM | `LCD_xPWM`, PWM1 at 20 kHz | trims the LED current down by the signal's duty: the full current (180 mA) at a duty of nothing, none at 100 %. The datasheet takes 20 kHz to 1 MHz here: the lower end of that is where we run it. It gives a delay of several milliseconds from a change of duty to the current |

So the light falls as the duty rises. The tree's table of levels falls with it: level n of
3,300 is a duty of (3,300 - n) / 3,300, about a count of the PWM's 66 MHz clock a level, and the levels
rise with the light. The same sheet prints stock's duty at each luminance setting:

| Stock's setting | Duty | Level |
|---|---|---|
| 5 | 0 % | 3,300 |
| 4 | 36 % | 2,116 |
| 3: stock's default (`PWMSAR` 282 of 440 counts on its 22 MHz clock), and what loader B built with this tree leaves (2,115 of 3,300 on the 66 MHz clock) | 64 % | 1,184, the tree's default |
| 2 | 83 % | 559 |
| 1 | 92 % | 266 |
| 0 | 96 % | 133 |
| off | 100 % | 0: `pwm-backlight` stops the PWM and lowers `BL_EN` |

After a loader B built with this tree, at the default level the kernel writes the PWM's registers as B left them, 2,115 of 3,300 counts, so the
hand-over changes nothing. After one that sets 846 of 1,320 at 50 kHz, as the
one on the unit does, the kernel changes the PWM's period as it takes the light over.
The emulator case `backlight.levels` holds the period, the samples of the default, the top and
stock's dimmest level as the driver rounds them, and the line at level 0.

Until 2026-12-04 the tree had the table the other way up: level n a duty of n / 248, default
159, which is the same waveform at the default and the wrong sense everywhere else. On the
unit on 2026-11-20, on key `7c90ab82b7b8`, visually confirmed, a write of 200 where 159 stood, by
the archived deck project's supervisor about a second into the boot, left the panel dimmer than at either level, with
the PWM's registers exactly as set, and it stayed so until the backlight was switched fully off
and on: that step was a rise of duty from 64 % to 81 %, near stock's setting 2. With the table
the right way up a step while lit shows nothing of the kind. That write went
with the archived deck project. The deck's program (zlktr-xz, `Backlight.zig`,
main 05fbbcc0f) writes two levels and no step between lit ones: 0 at its stop, and at a start
that finds 0 the default's share of the greatest level, 89/248.

Seen on the unit on 2026-12-05 by visual inspection, the tree then with 248 levels at 50 kHz: at levels 10,
20, 42, 89, 159 and 248 the light rises with the level, each step taking while lit; and from
off (level 0, the enable line low for 3 s) the light comes back at once at the level asked,
at 89 and at 248, with no flicker. So the enable line's single rising edge starts the LED
driver, and stock's pulse (high 2 ms, low 50 ms, high) is not needed. A start with the panel
dark at the jump has not occurred on the unit: the loader lights it.

### Page flips

A program flips by committing a new buffer to the plane and waiting for the flip's event.
What the unit's IPU does with the commit, measured on 2026-12-05 by reading channel 23's
buffer-ready bits and current-buffer bit through `/dev/mem` around each event (`xzt flips`,
`xz/tests/emu/guest/xzt.zig`, run by the kernel position on 2026-12-05):

| What | When |
|---|---|
| The end-of-frame interrupt | once the frame's last data has been read. The event's time is taken in its handler, tens of microseconds later |
| A ready buffer taken | 0.48 ms after that interrupt, in the blanking: the ready bit clears and the current buffer changes in one step, 468 to 485 us after the event's time for every flip committed in mid-frame. The reference manual does not give the delay |
| A commit inside those 0.48 ms | taken in that same blanking; its event still comes at the next frame's end. If the picture whose event has just come is not taken yet, the commit takes its buffer and that picture is never shown: a client that flips straight after each event (60 to 300 us) lost one or two of 61 that way (emulator, 2027-01-02, key `8c73fe3f`, three runs, by the buffers the IPU took). One is lost each time the client comes into this window from a commit made outside it; while it stays there every picture is taken. Not put right: the event would have to wait for the buffer's being taken |

A flip's event goes out at the first frame's end after its commit, and the driver orders the
two by counting. The interrupt has a handler of its own in interrupt context, never masked
for the thread, that counts each frame's end; the commit notes the count as it arms the
event, after the planes are written; the handler that does the work, a thread under
`PREEMPT_RT`, sends the event only once the count has moved. The interrupt is on only while
vblanks are wanted, and a frame's end from while it was off is dropped as it is switched on.
Upstream sends the event from whichever run of the handler finds it armed: a refresh early
when the thread runs late, or when a frame's end from before the commit is delivered after
it.

| On the unit, 2026-12-05 | Without the changes (key `667da93315fd`) | With them (keys `488803d9aad8` and `d69f3a776058`) |
|---|---|---|
| The deck's draw line | 61.5 frames a second, none repeated, commit to shown 15,998 us | 61.6 frames a second, none repeated, commit to shown 15,989 to 16,003 us |
| 200 flips one after another | none early | none early |
| 20 flips asked 1.6 ms after a frame's end whose thread was kept from running for 0.6 of a frame | 20 early: the event 8.2 to 8.4 ms after the flip was asked, the buffer taken 6.8 to 6.9 ms after the event | none: the event 14.6 ms after the flip was asked, the buffer taken 0.47 to 0.49 ms after it |
| 10 flips with the thread kept from running across two frames' ends | 10 early | none |
| 10 flips, each after 400 ms with the interrupt off | 10 early, the buffer taken 5.9 ms after the event | none |

A first change held the event while a ready bit stood (key `b430ae7172f1`, since reverted).
The handler always looks before the 0.48 ms have passed, so every event waited a frame more:
31 frames a second on the unit, every frame shown twice, commit to shown 32,250 us. xz-emu's
IPU then took the buffer with the interrupt, and every case passed on it; since xz-emu
`1a48cc9` it takes the buffer 0.48 ms later, and `display.vblank` fails on that key.

The display's interrupt threads may run where interrupts are sent (processors 0 and 1), not
on the isolated one. The interrupt core gave the thread of a chained domain's interrupt no
affinity at all (the `genirq` change above), which left the IPU's, the link buses' and the
touch controller's threads on every processor. On the unit on key `d69f3a776058`, of 31
interrupt threads: 22 on processor 0, 8 on 0-1 (those), and SDMA's on 3, where zlktr-xz's
supervisor puts the audio interrupt.

## Behaviour

| Topic | What the kernel does |
|---|---|
| Boot on the unit | by the loader from a FIT: the tree in `r2`, [what B hands over](#what-loader-b-hands-over). By kexec from a running kernel of ours |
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
| Release kernel | 2,470,768 bytes (`zImage`, xz) | key `77274ad75dd4`, 2027-01-01 |
| Utility kernel | 3,600,672 bytes (the probing) | the same key |
| Recovery kernel | 2,293,128 bytes (203,736 of them for USB sticks) | the same key |
| A NAND kernel slot | 10 MiB, and that is the stock NAND kernel partitions' size only: loader B's TFTP route takes a FIT to about 35 MB unchanged (uboot, 2026-11-21), so the size binds only when a kernel is kept in NAND, and repartitioning then is the owner's decision. The utility FIT on key `af718bc9b3ab` was 10,404,696 bytes (the kernel 3,750,056, the archived deck project's utility root 6,606,315, the tree and the FIT's own), 81 KB under; on key `781726468ef7` the utility kernel is 3,616,664 bytes (no FAT, HFS+, FUSE, loopback card or virtio display driver) and the FIT, with `fsck.exfat` in its root, is 83,268 bytes under (the Orchestrator's figure): less than one 128 KiB erase block, so no room for a bad block. Where the utility kernel has slack, measured on that key (utility zImage 3,616,664 bytes; release 2,374,784): without the function tracer and dynamic ftrace 3,263,160 (353,504 less); also without all symbols in kallsyms and the embedded configuration 3,111,224 (505,440 less). Neither is removed: the tracing positions decide when the size binds. The recovery FIT was 3,914,080 bytes with the 2,089,392-byte kernel of key `6820ceec` (root `0f33bab8`); the kernel of key `77274ad75dd4` is 203,736 bytes larger, so about 4.1 MB, well inside the slot. A utility or release image kept in NAND needs a smaller root, larger slots with a reserve, or both; a faster-unpacking kernel (LZ4, about 1.3 MB larger) makes it worse | xz-uboot's suites, 2026-11-20 |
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
| `xz/drivers.py` at the build, its `drivers.json` read by the emulator case `drivers.release` | the release kernel holds a driver for each of the 100 devices the deck's tree enables, or the device is listed with why it needs none |
| The kernel's emulator cases, `uv run --project xz xzemu KEY` ([emu-cases](../notes/emu-cases.md)): a key's utility and recovery kernels on xz-emu's machine with a test root built here | on key `d69f3a776058`, 2026-12-05, against xz-emu `1a48cc9`, 70 of 71 passed: the boot on the tree's own command line, every enabled device bound or listed, the PMIC's rails, every variant's configuration, NAND and its correction and faults (UBI marks a failing block bad and keeps the data), fuses, temperature, the graphics supply's domain, timers on the isolated core, every interrupt thread on the interrupts' processors, tracing, the watchdog's reset, a panic's restart in 10 s, both power-offs, the recovery kernel's console kept in ramoops, the display's mode set, a frame a refresh under a flipping client, a flip's event against the IPU's ready bits (at rest, with its thread kept from running, and after the interrupt was off), the backlight's levels, touch, LEDs, sound, the USB-A hub with a stick and a MIDI device, the Ethernet. Failed: `boot.log-clean`, five lines at warning or above (`kernel.log-warnings`) |
| `xz/pads.py --check`, run twice on `imx6q-xdj-xz.dts`: once for the XZ table (`mx6q_xdj_pads_rev8`, the default) and once for the NAND table (`mx6q_gpmi_nand_pads`) | each pad of both tables is in the tree. Its summary line, 2026-12-05: the XZ table's 182 pads are 31 with the stock table's value, 138 that the stock table leaves to the boot loader stated with the unit's, 2 with the unit's where it differs from the stock table (`FROM_UNIT`) and 11 with the pull the board asks for (`FROM_BOARD`), 0 differing; the NAND table's 15 pads all have the stock table's value |
| the archived deck project's archived `unit_capture/registers/compare_dts.py`, with the registers read off a unit (to come here: `kernel.register-reader`) | the built tree's mux mode, input select and pad value equal the unit's on all 189 pins of enabled devices; none is left alone |
| On the unit, by probes run from RAM | SDMA on its ROM scripts (the SDMA and SPI changes): no warning or error line; SDMA holds transmit and receive for each SSI and no ECSPI holds a channel; both DSP links take silence, alone and together from two real-time threads, with no underrun and one SDMA interrupt a period. Every enabled device has its driver, with no deferred device. The log is not free of lines at warning level or above, as an earlier reading with a `dmesg` option this busybox lacks had it: twelve were read on key `a897c633fe69` (`kernel.log-warnings`). With the tree's policy words, core 3 is isolated and without a tick and every device interrupt is on cores 0 and 1. The twelve key LEDs are the keys the tree names. The touch controller reports raw X, Y and pressure 0 to 4095, X running right to left and Y top to bottom, about every 7 ms while touched, matching the stock program's reads. The TUSB4020B driver releases the USB-A hub at start, and the hub and a stick behind it appear with nothing run. The vblank change: the flip event's sequence rises by one a flip, and a refresh is 16.24 ms with the LVDS clock from the video PLL |

The release kernel is booted by one case, `kexec.round`, which starts it from recovery and looks at
its flash volume, display, touch, links and sound card. Every other property above is shown on the
utility or the recovery kernel.

## Decisions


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
| A PMIC rail is always-on in the tree when the schematic shows it feeding something no node claims; a rail that feeds nothing is left to the regulator core | the core switches off a rail nobody claims: right for the six with nothing on them, fatal for the rest. The SoC's own regulators are not given the rails as `vin-supply` (mainline's SABRE SD tree does): every on-chip regulator, and what waits on them, would then wait for an I2C device at start |

## Gaps

| Gap | Task |
|---|---|
| The release kernel's unpack time with xz on the Cortex-A9, and whether `-Os` costs anything that matters, are **to measure** on the unit | |
| The logical volume manager (device mapper) was considered and is undecided; it is not in the configuration | |
| On the unit, by xz-uboot's record: the recovery FIT starts through the loader by TFTP and from kernel slot B (`ebf48928`); the `utility` FIT starts by TFTP. The release starts from the unit's flash (2026-12-06) | `kernel.loader-handoff` |
| Seen on the unit, 2026-12-05: the first USB-A redriver is not fitted, as drawn (a stick in jack 1 enumerated and read with its reset held low), so the tree no longer drives its line. Settled in the tree from the schematic and not yet seen on the unit: the pads' pulls set to the board's (`FROM_BOARD` in `xz/pads.py`). Seen on the unit: the five unused LDOs (VGEN1 to VGEN4, VGEN6) switched off after start, 2026-12-05 on key `c011bf6b`, by kexec and through the loader by a warm restart, with the links, sound, network, the hub and the flash volumes unchanged ([board values](../notes/board-values.md), `pmic.rails_unused`). The touch plate's values are stock's, and the raw readings match stock's ([How it is checked](#how-it-is-checked)) | `kernel.dts-unit-checks` |
| The sound card's gaps (the codec driver unseen on the unit, what the DSP receives, the links' clocking, first sound, the wake from the device, a stopped clock) are in [audio](../../audio/spec/README.md#gaps) | its `status.toml` |
| The SDMA interrupt lands on core 0 on the unit (343 of 343); stock keeps its audio SDMA interrupt on core 3, the audio core here too. zlktr-xz's supervisor now puts the audio interrupt at FIFO 85 on core 3 at its start (its supervisor spec, The start, step 8); not measured on the unit | zlktr-xz's supervisor |
| The twelve key LEDs are on or off: the tree gives each line to `leds-gpio` (brightness 0 or 1), as stock drives them (it rewrites every line about every 20 ms with its present value; USB 1 and MIDI blink at about 247 ms). A key that is off still glows faintly. The program will want three levels a key (off, dim, full), each on its own and changed within a frame, as a brightness range on each LED class device | `kernel.key-led-levels` |
| Enabled in the tree and never exercised on the unit: the USB device side (no gadget configured, never plugged into a computer under our kernel) and both USB-A ports' over-current lines | |
| Time and the network, as the session clock's spec needs them stated (read from the built configuration and the unit, 2026-11-20): no RTC and nothing in the kernel sets the time, so the realtime clock starts at zero and keeps a fixed offset from the monotonic one; the clocksource is the SoC's GPT (`mxc_timer1`), the only one; cpufreq has the performance governor alone and CPU idle is off. The FEC's 1588 part is not built (`PTP_1588_CLOCK` off): no hardware packet stamps, software stamps only. The FEC's data interrupt's thread runs at FIFO 50 on CPU 0 (the second, its PPS interrupt, is requested by its 1588 code even with the clock not built, and stays idle), threaded NAPI off: over its budget NAPI spills to ksoftirqd/0, an ordinary thread. None of this is measured against a budget yet | `kernel.net-rt`, `kernel.lan-switch`, `kernel.usb-midi` |
| The Ethernet switch is set up by the boot loader before our kernel starts, and our kernel does not talk to it or use its interrupt. Its reset has a pull-down, and the tree holds the line high by a hog, so the switch is out of reset whatever started the kernel ([board values](../notes/board-values.md), `gpio.lan_switch_reset`); a line the loader already raised does not move. Its registers are the loader's; whether a kernel started by kexec finds its registers still set up has not been looked at as a question (the network has worked after each kexec so far) | |
| The PMIC's voltages under stock are the settings this kernel reads, except the two core rails, which stock moves with the CPU's speed (1.25 V at one reading against 1.375 V here); whether to scale them with the frequency here is open (hardware). The authentication chip on the PMIC's bus is not needed and has no driver; its address is not established (the 0x10 this row gave before has no source on record, and is the PMIC's own device id in the archived deck project's reading) | none: no lower clock is planned, standby being the power controller's ([mculink](../../mculink/status.toml), `mculink.standby`) |
| No clock device: `RTC_CLASS` is not configured, so the SoC's RTC node has no driver; the board keeps no time while off, so a clock would only count from each start | `kernel.cmdline` |
| The USB-A hub: not looked at are what the six other registers stock writes at start are for (they are not needed for the hub to appear; port charging is one guess), the hub across a stick pulled and replaced, over-current on a port, and resume, which the kernel does not do yet | |
| Under the fully pre-emptible kernel every interrupt handler is a thread at the kernel's default real-time priority (50), on any core: zlktr-xz's supervisor states the audio interrupt's (FIFO 85, core 3); the others keep the default | zlktr-xz's supervisor |
| UBI's reserve for bad blocks is the kernel's default, 20 blocks in every 1024 of the whole chip: 40 of the 80 in the settings partition, which leaves a new volume 34 (seen on the emulator). The stock volume uses 74 | `kernel.ubi-reserve` |
| The release configuration carries the gadget's audio function (`USB_CONFIGFS_F_UAC2`), which the unit shows the SoC never presents: MIDI and HID only. It goes when the gadget is configured | `supervisor.gadget` |
| The deck has no clock that survives power-off (the unit's SNVS clock starts at 1970), and the kernel has no driver for it. The time must be set at run time from a source that is not chosen: files the deck writes to a stick are misdated until then | `kernel.cmdline` |
