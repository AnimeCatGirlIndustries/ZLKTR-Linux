# The XDJ-XZ kernel: how its pieces fit

This is the map of the kernel for the Pioneer DJ XDJ-XZ: what each piece is, where it lives,
and how the main mechanisms work. The specs hold the contracts and the measurements; this
document links to them rather than repeating them. They are the
[kernel spec](kernel/spec/README.md), the [mculink spec](mculink/spec/README.md), the
[audio spec](audio/spec/README.md) and the notes in [kernel/notes/](kernel/notes/). How to build
and the store's commands are in [xz/README.md](../README.md). The rules for working here are in
[AGENTS.md](../../AGENTS.md). State and open tasks are in each component's `status.toml`.

## Terms

| Term | Meaning |
|---|---|
| SoC | system on chip: the deck's i.MX6 Quad processor and its built-in controllers |
| device tree | the file that describes the board to the kernel; compiled, a DTB |
| FIT | U-Boot's image format: the kernel, its tree and, for an image with its root in RAM, that root, each hashed, in one file |
| SPI, ECSPI | Serial Peripheral Interface, a clocked serial bus; ECSPI is the SoC's SPI controller |
| GPIO | a general-purpose input or output line of the SoC |
| NAND, MTD | the deck's raw flash chip; MTD is Linux's layer for raw flash |
| UBI, UBIFS | Linux's volume layer for raw flash (wear levelling, bad blocks) and the file system on it |
| IPU, LDB, LVDS | the SoC's display controller; its display bridge; the low-voltage serial link to the panel |
| PWM | pulse-width modulation, here the backlight's brightness signal |
| PMIC | the power management chip that makes the board's supply rails |
| SSI, AUDMUX, SDMA | the SoC's serial audio ports; the audio mux that routes them to pins; its DMA engine |
| DSP | the mixer's digital signal processor, at the far end of the audio links |
| ALSA | Linux's sound system; a card has PCM (sample stream) devices |
| I2S, TDM | two framings of an audio link: two channels a frame, or many time slots a frame |
| CRC | a check value computed over a frame's bytes |
| hrtimer, work queue | a high-resolution kernel timer; a kernel thread pool that runs queued work |
| debugfs | a kernel file system for inspection, mounted at `/sys/kernel/debug` |
| kexec | starting a new kernel from a running one, without the boot ROM or the loader |
| simpledrm | a display driver that shows a framebuffer the loader left running |
| GPMI, RMII, OTG | the SoC's NAND controller; the Ethernet interface to the board's switch; the USB port that can be host or device |
| TFTP | the simple network file fetch the loader can boot from |
| virtio | generic virtual devices, used only by the emulator |
| cgroups | Linux's groups of processes with their own limits and cores |
| ramoops, pstore | a reserved RAM region and the file system that shows the previous boot's console from it |
| QEMU | the machine emulator xz-emu is built on |

## What the project is

This repository is a fork of Linux. Its branch `xdj-xz/7.3` is the upstream stable release
v7.3.4 with each change of ours as a commit on top. It adds the deck's device trees, its
configuration fragments, the microcontroller link driver and the build tools in `xz/`. The
deck's software project, zlktr-xz, consumes it: it pins one build by its key and commit in its
`kernel.lock` and reads the files through `xzk path`.

Our commits to upstream code are few and each says why. By subject they cover: quieter DMA
set-up (the SDMA engine on its ROM scripts, SPI buses that name no DMA channel); the LVDS
driver's missing Kconfig `select`; display vblank counting once per enable; a flip's event
ordered against the frames' ends, and none taken from while the interrupt was off; the planes'
blend mode; an interrupt thread of a chained domain on its interrupt's processors; a small driver
that releases the USB-A hub over I2C, and no autosuspend for that hub; the GPU driver's hang
check skipped when the job had finished; the display hand-over from the loader (clock, IPU,
LDB, imx-drm and backlight changes); the D810 codec driver and its stopped-clock signal; and a
reboot-mode fix. The deck's own files sit in their upstream places, so the tree builds the way
upstream does.

## The board's device tree

The tree is `arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts`, on top of upstream's `imx6q.dtsi`.
The rule is that the tree states the board; a loader fixes up only what a tree cannot know.

The stock kernel had no device tree. The tree is transcribed from the stock board file of the
vendor's GPL package, and each line says where it came from with a mark: `stock:` (the board
file or a stock driver), `manual:` (the service manual's schematics, by sheet), `firmware:` (a
microcontroller's firmware) or `unit:` (read or seen on the unit); nothing in it is marked
assumed. The pin settings are generated from the stock pad table by `xz/pads.py`, which matches
pads by register offset and mux mode, never by name. `pads.py --check` holds the tree to that
table. Where the stock table left a pad to the boot loader, the tree states the value read off
the running unit, so the tree does not depend on which loader ran
([board values](kernel/notes/board-values.md)). Where the stock value or the unit's pull works
against the board's own pull or the line's meaning, the tree sets the pull the board asks for,
and `pads.py` lists each such pad (`FROM_BOARD`).

What the tree describes:

| Part | In the tree |
|---|---|
| Memory | 1 GiB at 0x10000000 |
| Console | UART1 at 115200 |
| Microcontrollers | one `mcu@N` node each under ECSPI2 to ECSPI5 (next section): `jog-r` on ECSPI2, `jog-l` on ECSPI3, `erp` and `panel-update` on ECSPI4 (two chip selects), `mixer` on ECSPI5. No bus takes a DMA channel |
| NAND | the GPMI controller with fixed partitions: `boot`, `bb1`, `env`, `kernel_a`, `kernel_b` where the loader reads them (0 to 25 MiB), `ubi` from 25 MiB to 255 MiB, `bbt` the last megabyte. No bad-block table on flash |
| Sound | a `simple-audio-card` with two links to the DSP, the audio mux and both SSIs ([Audio](#audio)) |
| Display | IPU1, the LDB's channel 0, an LVDS panel and a PWM backlight ([The display](#the-display)) |
| Touch | a TSC2007 touch controller at 0x48 on I2C3 |
| USB | host 1 with the USB-A hub, released over I2C1 at 0x44; one of the tree's two GPIO hogs holds the hub's reset high (the redrivers are not fitted); the OTG port as a USB device only |
| Ethernet | RMII with a fixed 100 Mbit full-duplex link to the board's switch, which has no driver; the third GPIO hog holds the switch's reset high |
| LEDs | the twelve key LEDs as `gpio-leds`, named `xz:<name>`, off at boot; the two debug LEDs are not fitted and not described |
| PMIC | a PF0100 on I2C2; by the schematic, the eight rails that feed something are always-on and the six that feed nothing (SW4, VGEN1 to VGEN4, VGEN6) are not |
| SD | disabled: the board has no socket |

The command line is the tree's `/chosen/bootargs`, and the tree is the one place it is written.
The words `dev`, `emu` and `recovery` are the supervisor's plan words. `rdinit=/init` names init
in a RAM root, and `init=/sbin/supervisor` names it on the root in flash. A change to them is
made here and in zlktr-xz together. Each tree's line:

| Tree | The whole line |
|---|---|
| deck, release | `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 dev ubi.mtd=ubi root=ubi0:system rootfstype=ubifs ro rootwait init=/sbin/supervisor` |
| deck, utility (compiled with `XZ_UTILITY`) | `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 dev ubi.mtd=ubi rdinit=/init` |
| emulator | the same two, with `emu` before `ubi.mtd=` |
| diagnostic (utility only) | `console=ttymxc0,115200 loglevel=7 isolcpus=3 nohz_full=3 irqaffinity=0-1 dev rdinit=/bin/sh`, and `dev emu` in the emulator's: a shell instead of the supervisor |
| recovery | `console=ttymxc0,115200 earlycon loglevel=7 recovery rdinit=/init`, and `recovery emu` in the emulator's |
| recovery diagnostic | `console=ttymxc0,115200 earlycon loglevel=7 dev rdinit=/bin/sh`, and `dev emu` in the emulator's |

Core 3 is kept clear for audio: no scheduler tick and no device interrupts there. Every bare
word stands before `rdinit=` or `init=`, because the kernel hands a bare word after those to
init as an argument.

What the loader adds is set out in the kernel spec's [What loader B hands
over](kernel/spec/README.md#what-loader-b-hands-over). In short: the root image's range, when
there is a RAM root; the Ethernet address; the same `/memory` the tree states; a running
watchdog; the framebuffer node when its picture is on the panel (its hand-over build only); its
boot-stage records; and one command-line word, `zlktr.source=` (where the image came from).

The recovery trees are the deck's tree or the emulator's with `xz-recovery.dtsi`. It turns off
every microcontroller but the power controller: ECSPI2, 3 and 5, and the panel's node on ECSPI4.
The deck's tree, and so every tree, reserves a 1 MiB RAM region at 0x4d000000 for the console of
the boot before and a panic's record (ramoops), read from /sys/fs/pstore after the next boot. The
recovery trees also expose the reset controller with a `secondary` restart mode, which asks the boot ROM for
the second loader copy and writes nothing to NAND.

The emulator's tree, `imx6q-xdj-xz-emu.dts`, is the deck's tree for xz-emu's machine and is
never for a deck. It turns off the blocks the machine does not model: the vector graphics core,
the second IPU and the video codec. It adds eight virtio-mmio transports, of which the machine
fills one, with its entropy source; its network is the deck's own Ethernet (the FEC).
Everything else stays the deck's: the display path, the sound card, the touch controller, the
USB-A hub and the five microcontrollers.

## The microcontroller link driver (mculink)

The deck has five microcontrollers on SPI. The driver, `drivers/misc/mculink/`, gives each one a
device node, `/dev/mcu-<label>`, that carries its frames both ways with the time each arrived.
It moves frames and does not interpret them, apart from the check and the power switch. It is
built in (`CONFIG_XZ_MCULINK`, in every variant) and has two halves:

- [`link.zig`](../../drivers/misc/mculink/link.zig) is the logic, as plain state: when to
  transfer, what to send, what a read returns. It never sleeps, allocates or calls the kernel.
  It is built as a freestanding Thumb-2 object for the kernel, and `xz/build.sh` runs its
  host tests (`zig test`) before any kernel is built.
- [`dev.c`](../../drivers/misc/mculink/dev.c) makes every kernel call: the SPI device, the
  ready line's interrupt, the timer, the device node, the input device, the power-off handler
  and debugfs. It holds the one table of kinds. Each device has a mutex held around every call
  into the Zig half, so that half is single-threaded per device. The mutex is not held across a
  SPI transfer.

The five links and their kinds, each chosen by the node's `compatible`:

| Kind | Labels | Reply, written frame | When it transfers |
|---|---|---|---|
| erp | `erp` | 36, 116 bytes | polled: every 2 ms, start to start, and at least 1 ms after a transfer's end |
| panel | `panel-update` | 20, 20 bytes | once for each frame written, at least 2 ms after a transfer's end |
| mixer | `mixer` | 56, 96 bytes | gated: once each time its ready line is asserted |
| jog | `jog-l`, `jog-r` | 24, 148 bytes | gated, the same |

The request lines of `erp` and `panel-update` stay in the tree as wiring; the driver does not use them.

**The transfer path.** For a gated device the ready line's interrupt takes the time of the first
asserting edge since the last transfer and queues the device's work item. For a polled device an
hrtimer queues it. The work runs on the driver's own
high-priority work queue, the power controller's on a real-time worker of its own. It asks the Zig
half what to do, then makes one full-duplex SPI transfer of 8-bit words, with the mutex
released. Each transfer clocks the longer of the kind's two lengths. Before the program's first
write the mixer and the jogs are sent zeros and the panel's port nothing; after it, the last frame
written, on every transfer (the panel's port, once). The power controller is sent the frame the
driver composes, the unheld one from its first transfer. Then the Zig half checks the reply and decides whether
to queue it, and the work wakes any reader or writer. If the Zig half asks to be called again
later, the work arms the timer for that time. Under the fully pre-emptible kernel the interrupt
handler and the work are both threads. The path's departures from the real-time rules are listed
in the mculink spec's [Hot path](mculink/spec/README.md#hot-path), with the task that removes
them (`mculink.rt-path`).

**The check.** Every frame ends with a CRC-16/X-25 over the bytes before it, high byte first,
then two zero bytes. A reply that fails is counted (`bad-check`) and not queued. The first
exchange after binding is dropped like any other but not counted, because some links lose it.

**The queue.** Each device keeps 64 records. A record is a 16-byte header (time in
nanoseconds, a sequence number, the length and a kind) and the reply, exactly the read length.
When the queue is full the oldest record goes, and the gap shows in the sequence numbers. A
reply is queued only when it differs from the last one queued. One is always queued after an
open and after the device was not answering, so a reader starts with the present reply. A state
record tells the reader whether the device answers: "not answering" means a transfer failed. A node has one reader; a second open for reading
gets `EBUSY`. A write must be exactly the write length. It is taken only while no earlier frame
waits to go out, so each frame goes out once and in order, and the node polls writable exactly
then.

**Realigning a slipped polled device.** The power controller frames a transfer by
the chip select, and it runs on the standby supply. It was still seen some bits out of step,
across our boots, every reply then failing its check; the cause is not established. The
panel controller has slipped the same way after restarts. When a polled device's reply fails,
the driver tries it moved by 1 to 7 bits. When three replies in a row pass at the same slip, the
next transfer clocks that many bits alone: one short word of zeros, its reply thrown away. That
puts the device's frame back onto ours. After the first one, a realignment happens at most every
100 ms. Each one is logged at warning level and counted as `realigned` in the device's
counts (`/sys/class/misc/mcu-<label>/stats`, in every variant: transfers, errors, dropped,
bad-check, realigned, stalled).

**Stopping at a frame's end.** When the system goes down (a restart, a kexec, a halt) each link
stops after the transfer on the bus ends, so no frame is cut by the reset or the next kernel.
At a power-off the power controller's link keeps running to carry the last frame, and so do
the links that carry a standby request.

**The mute call.** The power controller holds the machine's analogue mute. Five `ioctl`s on
`/dev/mcu-erp` only let the program ask for the outputs up (stock's settled frame becomes what
is sent) or down (the unheld frame, with the request taken back), wait until a frame has gone or
the mute is open, read back how far the request has come, and set the lights and the other fields.
When the last file open for writing is closed the unheld frame goes out again. The driver asks for
nothing of its own accord, so a kernel with no program, recovery included, never releases the
mute. The numbers and errors are in
[the mute call](mculink/spec/README.md#the-power-controllers-calls).

**The power switch.** Byte 27 of every good power reply is the switch. A change is logged and
shown in the node's attribute `/sys/class/misc/mcu-erp/switch` (`on`, `off`, or `unknown`
before the first good reply). Switching off is one press and release of `KEY_POWER` on the
driver's input device, `xdj-xz power switch`.

**Power-off.** The driver registers a power-off handler. From the prepare step on, every
transfer to the power controller carries the last frame: all zeros except byte 109 = 1 and
byte 111 = 0x53, then its check. The step then waits 3 s for the supply to go. The power
controller obeys that frame whatever its switch says. If the supply is still there after the
wait, the driver logs `power-off: the supply is still on after 3000 ms: the power controller has not
taken the last frame; it is still being sent` and stays there, the last frame still going out.

With debugfs (all three variants enable it today), the driver also keeps each link's first 16,384
transfers from binding in `/sys/kernel/debug/mculink/<label>.first`, to show how a
microcontroller starts.

## Audio

The deck's sound card is one ALSA card, `ALPHATHETA,D810` (id `ALPHATHETAD810`): a `simple-audio-card` in `arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts` joining the SoC's two SSIs, through the audio mux, to the mixer DSP. Device 0 is deck 1 (playback, SSI1); device 1 is deck 2 (playback, SSI2) and the DSP's record output (capture). SDMA moves the samples.

The DSP is the clock provider on both links. It gives each link its bit clock (2.8224 MHz) and frame clock (44,100 Hz); the SoC is a clock consumer, its audio PLL unused, and no master clock crosses to it. So a link carries 64 bit clocks a frame, framed as I2S: two 32-bit slots, a 24-bit sample at the head of each. The DSP's own setup belongs to the mixer microcontroller, and Linux cannot see or change it.

`sound/soc/codecs/d810.c` (`CONFIG_SND_SOC_D810`) is the DSP's codec driver. It touches no hardware. It states what the links carry (44,100 Hz, `S24_LE`, two channels, and nothing else), so any other request is refused at `hw_params`. It also tells a program when a link's clock has stopped: a running stream whose pointer has not moved for 8 periods is made `SUSPENDED`; a write or read then returns `ESTRPIPE`, and `PREPARE` brings the stream back. An underrun stays `EPIPE`.

Measured on the unit: by the SoC's clock the links run about 10 parts per million fast (44,100.34 to 44,100.50 Hz), and the rate rises about 0.2 parts per million per degree of the SoC's temperature. Unknown: which of the two clocks moves; the master clock's frequency (22.5792 MHz on the service manual's sheet, not measured); and whether the DSP can read any frame other than I2S. TDM is not supported on this branch.

The emulator's tree (`imx6q-xdj-xz-emu.dts`) has the same card. xz-emu models the SSIs, the audio mux and SDMA to the contract in [audio/notes/ssi-model.md](audio/notes/ssi-model.md), including stopping a link's clock.

The card's contract, every measurement and its source: [audio/spec/README.md](audio/spec/README.md). Why the stopped-clock signal is what it is: [audio/notes/clock-stopped.md](audio/notes/clock-stopped.md). Tasks and state: [audio/status.toml](audio/status.toml).

## The display

The panel is 800 x 480, 18 bits a pixel, behind an LVDS receiver. IPU1's display interface 0
scans out through the LDB's channel 0. The panel's timing in the tree is a 30 MHz pixel clock
over 928 x 525 total, which is 61.58 frames a second, as the stock system on the unit reported
it. The tree assigns the LVDS clock's selector to the video PLL on the clock controller,
because the kernel lets that selector be chosen only from the tree, while it sets the clocks
up. The LVDS driver then asks for seven times the pixel clock, and the request passes up to the
PLL. The backlight is `pwm-backlight` on PWM1 at 20 kHz with its enable line on a GPIO. The PWM
is the LED driver's current trim, so the light falls as the duty rises; the tree's levels, 0 to
3,300, rise with the light, and the default, 1,184, is stock's middle setting. The GPU driver (etnaviv) is built in, with 64 MB of contiguous memory
for buffers.

**The hand-over from the loader.** Loader B can leave its own picture on the panel; the build
committed in xz-uboot still blanks the panel before the jump, and only its hand-over build
leaves the picture. It then enables and fills in the tree's `/chosen/framebuffer` node (disabled
in the tree, with the four clocks the scanout needs) and reserves its memory. The kernel keeps
that picture until the program's first mode set. At clock set-up the video PLL is left running
when it already feeds the LVDS clock. simpledrm shows the loader's framebuffer as a display
device. The IPU and the LDB keep a display they find running instead of resetting it. When
imx-drm binds it removes simpledrm, and at the program's first mode set the IPU is taken over
and reset. Each step acts only on what it finds running, so a kernel started with the display
off starts it from nothing, as before. The sequence, and what was measured on the unit and seen
by eye, is in [The display from loader B](kernel/spec/README.md#the-display-from-loader-b).

**Page flips.** A flip's event goes out at the first frame's end after its commit: the
end-of-frame interrupt counts each frame's end in interrupt context, and the thread that sends
events compares that count with the one the commit noted. The unit's IPU takes the new buffer
0.48 ms after that interrupt, in the blanking. Measured on the unit with and without the
change: [Page flips](kernel/spec/README.md#page-flips).

On the emulator the display path is the deck's too: xz-emu's machine models IPU1, the LDB and
the backlight, and takes a flipped buffer 0.48 ms after the frame's end, as the unit does.

## Storage and the root on flash

The NAND's partition table is the tree's alone; no command line names partitions. The first five
partitions stay where the loader reads them. Everything from 25 MiB to 255 MiB is one partition,
`ubi`. UBI and UBIFS (with zstd) are built into every variant, without fastmap, so every attach
scans the partition. The variants differ in what they attach at boot:

| Variant | At boot |
|---|---|
| release | attaches `ubi` (`ubi.mtd=ubi`), mounts the `system` volume read-only as the root (`root=ubi0:system rootfstype=ubifs ro rootwait`) and runs `/sbin/supervisor` on it as init. No RAM root |
| utility | attaches `ubi` the same way, but keeps its root in RAM (`rdinit=/init`), so development uses the same writable volumes as release |
| recovery | attaches nothing; it has UBI built in so that it can format, attach and lay out the partition by hand |

The volumes proposed, and laid out on the emulator, are `system` (64 MiB, the read-only root),
`config` (8 MiB, the system's configuration) and `data` (the rest). The kernel does not create
them. Laying out a unit's partition is a verb of zlktr-services (`xs flashroot`), which starts by
erasing the whole partition, because stock's data is in it. The supervisor, which zlktr-xz owns,
mounts `config` and `data`. The utility image's boot attach over the unit's stock flash,
measured on the emulator, was refused by UBI and left the chip unchanged.
The plan, the volumes, the boots on the emulator and what is still to decide are in
[the flash root note](kernel/notes/flash-root.md).

Sticks and SD: SCSI disk, USB storage and SDHCI, MS-DOS and GPT partition tables, and exFAT as
the only file system for a stick.

## The build and the key store

`xz/build.sh` builds the variants inside the container described by `xz/kbuild.Dockerfile`:
Debian 13.7 with every package from one dated snapshot of Debian's archive, the ARM cross
compiler and Zig. It never runs on the host directly. `xzk`, a uv project in `xz/src/xzk/`,
drives it:

```sh
uv run --project xz xzk build [--variants release utility recovery]
uv run --project xz xzk key [COMMIT]            # the key a build would have; builds nothing
uv run --project xz xzk path KEY|COMMIT VARIANT # the variant's directory, after the checks
```

`xzk build` refuses a checkout with changes. It builds the container image and computes the key:
the SHA-256 of three things known before anything is built. They are the commit's file listing
(each file with its content hash) without the tooling, the container image's ID, and the sorted
list of variants. If the key is already in the store, nothing is built. Otherwise it runs
`build.sh` at once, whatever else builds (but for the store of commits' one writer), on the commit's archive brought into a
kept source directory ([README](../README.md), Building), into a temporary directory in the store. That directory becomes `<key>` once the manifest is written,
and an entry is never changed afterwards.

The tooling that keeps the key when it changes is `store.TOOLING`: `xz/src/`, `xz/tests/`,
`xz/pyproject.toml`, `xz/uv.lock`, `xz/.gitignore`, `xz/README.md`, `xz/docs/`, and the root
`AGENTS.md` and `CLAUDE.md`. Any other change makes a new key, including `xz/build.sh`,
`xz/pads.py` and `xz/drivers.py`.

The store is `$ZLKTR_BUILD_DIR/kernel`, in the build store every component shares. It holds
`<key>/manifest.json`, `<key>/<variant>/...` and `by-commit/<commit>`, a link to the key. Every
variant has seven files: `zImage`, `config`, `System.map`, `version.txt`, the deck's tree
`imx6q-xdj-xz.dtb`, the emulator's tree `imx6q-xdj-xz-emu.dtb`, and `drivers.json`. Utility and
recovery each add their two diagnostic trees. The manifest records the source (commit, input
digest, branch, upstream tag, not modified), the image and the compiler, and each variant's
release and files with their sizes and SHA-256. `xzk path` and `xzk require` refuse an entry
whose manifest is not its own, whose source was modified, or whose files differ from the
manifest. Nothing is found by "latest".

For each variant `build.sh` runs `allnoconfig` with the variant's fragments as its answers, so
every option not named is off. It then checks that every value asked for is in the final
configuration, and stops if one is not. It builds `zImage`, compiles the trees with the
kernel's own `dtc`, and runs `xz/drivers.py`. That tool checks that every device the deck's
tree enables has a driver in the image, without booting it, and writes `drivers.json`. Last,
the compiler must be the same in every variant.

The same inputs give the same bytes. `build.sh` fixes the build user and host (`zlktr`), the
build count (1) and the timestamp (the epoch), and sets `LOCALVERSION` empty so the release
stays `7.3.4`. The common fragment turns off `LOCALVERSION_AUTO`. No build path reaches the
image.

## The variants

| Variant | Fragments | Trees built | Started by |
|---|---|---|---|
| release | `xz-common`, `xz` | the deck's and the emulator's | the loader, from a FIT |
| utility | `xz-common`, `xz`, `xz-utility` | the same with `XZ_UTILITY`, and the two diagnostic trees | the loader, or by kexec from a running kernel (zlktr-services' `xs load`) |
| recovery | `xz-common`, `xz-recovery`, `xz-recovery-fit` | the two recovery trees, under the same output names, and the two recovery diagnostic trees | loader B |

`xz-common` is what every variant has. It covers the SoC and its timers, the watchdog kept
alive for at most 30 s until init opens it, and a reset 10 s after a panic or an oops. It
covers what user space needs (`IO_URING` and `SIGNALFD` among it), the microcontroller link
driver, NAND with UBI and UBIFS, Ethernet, and the input layer. It also has no module support
and no tag support (the loader passes the tree, not tags). The cgroups the supervisor uses are
here too.

`xz` adds the deck: the fully pre-emptible kernel (`PREEMPT_RT`) with a 1000 Hz tick, no tick
on an isolated core, and core isolation. It adds the display, the GPU, touch, the sound card,
USB audio and MIDI, the key LEDs, sticks and SD, USB host and gadget, and IPv6.

`xz-utility` adds only development and inspection on top of release: virtio for the emulator's
entropy source (its network driver is built too, and the machine gives it no device), spidev and the GPIO character device for the emulator check, debugfs, symbol names,
tracing and probes, kexec (with suspend and CPU hotplug only as its dependencies), I2C from user
space and `/dev/mem` limited to device pages. So the utility image is the release image plus
one fragment.

`xz-recovery` shares only the common fragment with the others. It has no display, audio, touch
or stick drivers, and no real-time kernel (a 100 Hz tick). It adds kexec, the reset mode,
debugfs, I2C and GPIO from user space, and virtio for the emulator's entropy source. `xz-recovery-fit` adds the early console; the RAM
console kept across a reset (pstore on the ramoops region) is `xz-common`'s, in every variant.
The full option lists, and why each is there, are in the kernel spec's
[Configuration](kernel/spec/README.md#configuration).

## Testing

| Check | What it covers | Where |
|---|---|---|
| `link.zig`'s host tests | the link driver's logic: pacing, the check, the queue, writes, the power switch, the last frame, the outputs frames, realignment, state records | `zig test drivers/misc/mculink/link.zig`, run by `build.sh` before any kernel |
| the build's own checks | every fragment option in the final configuration; the same compiler in every variant | `xz/build.sh` |
| `xz/tests/` | the tooling on the host, no container and no kernel: the store with a stand-in build (`test_store.py`: publishing once, the consumer's checks, refusing a dirty tree, the per-variant trees, a tooling change keeping the key), the store of commits, the kept build directories, the reading of a first-transfers record (`test_pace.py`) | `uv run --project xz pytest -q xz/tests` |
| `xz/pads.py --check` | the tree's pins against the stock pad table | by hand |
| the kernel's emulator cases | one property each: the machine's own clock and rounds, the boot and the tree, every device bound, the release variant's drivers and every variant's configuration (without booting), the microcontroller links and the power controller, NAND with its correction and the chip's faults, the SoC's fuses, temperature, power domain, timers and tracing, the watchdog, a panic, both power-offs, the recovery kernel's console kept, the display, touch, LEDs, sound, the USB-A hub with a stick and a MIDI device, the Ethernet. A key's utility and recovery kernels on xz-emu's machine with a test root built here (BusyBox and `xz/tests/emu/guest/xzt.zig`), the far ends driven by the cases ([emu-cases](kernel/notes/emu-cases.md)) | `uv run --project xz xzemu KEY`, before every hand-over |

Before a key is handed over its emulator cases pass, or the hand-over names each failure and
its reason ([AGENTS.md](../../AGENTS.md), "How a kernel change lands").

The emulator is xz-emu, a separate project: a QEMU machine of the XDJ-XZ with models of the
microcontrollers' buses, NAND, display, sound, touch and the USB-A hub. zlktr-xz's own
`test-deck` runs its programs on a key there before it moves its `kernel.lock`.

## What is unknown or unproven on the unit

Collected from the specs' Gaps sections, the notes and the `status.toml` files. Each source has
the detail and the task.

- **The root on flash** has run only on the emulator, through the loader by TFTP and from
  `kernel_a` included. The unit's NAND still holds stock's layout; laying it out needs the
  owner's word for that write. UBI's scan time on the unit and its bad-block reserve
  (`kernel.ubi-reserve`) are not settled ([flash root](kernel/notes/flash-root.md)).
- **The release variant** has not started on the unit, as a FIT or otherwise. How long the xz
  image takes to unpack there, and whether `-Os` costs anything that matters, are to measure.
- **The link driver on the unit:** the power and panel links have run there with the driver,
  through restarts, a kexec and a realignment ([mculink spec](mculink/spec/README.md)). All
  five links have been read there with the driver, and its counts are readable in every
  variant (`mculink.on-unit` and `mculink.counters`, done). Still open: the first exchange
  lost on the jog and power links, and the jitter of the transfer path (`mculink.rt-path`).
- **The power switch and power-off** with the driver are shown on the emulator. On the unit the
  key on a press and the supply going at a power-off are still to show
  (`kernel.power-controller-driver`). Which bytes of the last frame matter is not known.
- **The outputs:** which bytes of the settled frame the power controller reads, and so which
  byte is the mute, is not known. Released in the first seconds after start, the outputs opened
  onto a transient that clips; what a clean release needs is not known. The program now waits
  10 s after the kernel starts (`mculink.power-running`).
- **The standby key:** the machine's second key and its light are at the power controller, but
  the key was never pressed in a capture. Its byte in the reply, and stock's standby sequence,
  are unknown (`mculink.standby`).
- **Audio:** the unknowns are in the [Audio](#audio) section and the audio spec's Gaps.
- **The kernel's log:** six lines at warning level or above on the unit, none of them the
  display's; the task is to clear them (`kernel.log-warnings`).
- **The tree against the unit:** nothing in the tree is marked assumed any more; the panel
  controller's request line and the PMIC's rail use are settled from the firmware and the
  schematic. Seen on the unit: the five unused LDOs switched off, and the first USB-A redriver not
  fitted (2026-12-05). Whether to scale the core rails with the
  CPU's speed is open.
- **Never exercised on the unit:** the USB device side, the second USB-A port, both ports'
  over-current lines, and opening the watchdog. Whether the ramoops region survives the warm and
  watchdog resets is measured by the first read on the unit.
- **Time:** the deck has no clock that survives power-off, and the kernel sets no time; the
  realtime clock starts at zero (`kernel.cmdline`).
