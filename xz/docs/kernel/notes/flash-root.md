# The root on the deck's own flash (on the emulator)

The owner's ask, 2026-11-30: the space stock's software holds in NAND becomes our filesystem;
`/usr`, `/etc`, `/var` and the rest live there, so configuration and the program change without
a new kernel; the supervisor starts once that filesystem is mounted; what stays in RAM and what
stays in the kernel image is decided, and the image pared down. The owner's go, 2026-11-30: on the
emulator first (branch `trial/flash-root`); nothing is written to the unit's NAND without his word
for that write.

His decision on the `config` volume, the same day: it holds the system's configuration only; the
user's settings stay on the stick, where the application reads them (D63 stands).

## Why UBIFS, not F2FS

F2FS needs a block device whose controller does wear levelling and bad-block handling (eMMC,
SD, SSD). The deck has raw NAND on the SoC's GPMI controller (2 KiB pages, 128 KiB erase blocks,
BCH 8 over 512 bytes): no such controller. On raw NAND Linux's answer is UBI (wear levelling,
bad blocks, volumes) with UBIFS on it. The kernel already builds both in every variant: UBI, its bad-block reserve limit 20 per 1024 blocks, UBIFS
with zstd, LZO and zlib. F2FS is not built and would not help.

## The map today

The tree's partitions are stock's table (`imx6q-xdj-xz.dts`), 256 MiB:

| # | Name | Offset | Size | Holds now (snapshot 2026-11-30) |
|---|---|---|---|---|
| 0 | `boot` | 0 | 3 MiB | both loader copies, the modern U-Boot (the boot ROM's FCB and DBBT in its own ECC layout) |
| 1 | `bb1` | 3 MiB | 1 MiB | stock's bad-block reserve, empty |
| 2 | `env` | 4 MiB | 1 MiB | the loader's environment: the unit's Ethernet address and serial live here |
| 3 | `kernel_a` | 5 MiB | 10 MiB | stock's uImage (nothing boots it) |
| 4 | `kernel_b` | 15 MiB | 10 MiB | our recovery FIT, the loader's NAND fallback |
| 5 | `rootfs` | 25 MiB | 30 MiB | stock's cramfs root |
| 6 | `settings` | 55 MiB | 10 MiB | stock's settings, UBI |
| 7 | `pdj` | 65 MiB | 8 MiB | stock's program, a gzip'd tar |
| 8 | `bb2` | 73 MiB | 5 MiB | stock's bad-block reserve |
| 9 | `core` | 78 MiB | 30 MiB | stock data, a gzip'd tar |
| 10 | `gui` | 108 MiB | 40 MiB | stock's display resources, UBI |
| 11 | `quickboot` | 148 MiB | 102 MiB | erased (one bad block) |
| 12 | `bb2` | 250 MiB | 5 MiB | stock's bad-block reserve |
| 13 | `bbt` | 255 MiB | 1 MiB | the last megabyte; no bad-block table is written by our kernel |

Stock's flash was read whole on 2026-11-30 by the kernel position, under the unit lease, read
only (`nanddump` of every partition, twice, the two reads compared), and stitched into an image
to restore stock from: loader A, the original environment, both stock kernels, the stock root,
and settings and gui as stock last left them. Verified that day: every source read the same
twice and matched its hash; each stitched image cut back into partitions matched; the
environment's CRC good; both stock uImages passed their header and data CRCs; the cramfs root
passed its CRC; settings and gui carried UBI headers on every block; pdj and core unpacked
whole; quickboot erased; one bad block, in quickboot. The boot partition holds the boot ROM's
control blocks in the ROM's own ECC layout, so it is written back only with a loader-aware tool
(zlktr-services' `xs bootloader restore`), never with plain `nandwrite`. Against the stock backup
of 2026-11-15, the chip then differed in boot (the modern loaders), env (their variables),
kernel_b (the recovery image), and settings (17 of 80 blocks) and gui (27 of 320), the last two
by stock's own running; kernel_a, rootfs, pdj, core and quickboot were unchanged.

## The proposed map

The first four partitions keep their offsets and sizes: the loader reads `boot`, `env` and the
two kernel slots where they are, and nothing about the loader changes. Everything from 25 MiB to
255 MiB becomes one UBI partition; the last megabyte stays as it is.

| # | Name | Offset | Size | Holds |
|---|---|---|---|---|
| 0 | `boot` | 0 | 3 MiB | the loaders (unchanged) |
| 1 | `bb1` | 3 MiB | 1 MiB | unchanged |
| 2 | `env` | 4 MiB | 1 MiB | the loader's environment (unchanged) |
| 3 | `kernel_a` | 5 MiB | 10 MiB | the release kernel's FIT (kernel and tree; the root is no longer inside it) |
| 4 | `kernel_b` | 15 MiB | 10 MiB | the recovery FIT (unchanged) |
| 5 | `ubi` | 25 MiB | 230 MiB | UBI: the volumes below |
| 6 | `bbt` | 255 MiB | 1 MiB | unchanged |

UBI's volumes (sizes a first proposal; UBI keeps its bad-block reserve, 20 per 1024 blocks, and
wear-levels across the whole partition):

| Volume | Size | Mounted at | Holds |
|---|---|---|---|
| `system` | 64 MiB | `/` (read-only) | the root: `/usr` (the supervisor, the deck program, libraries), `/etc` defaults, the directory skeleton |
| `config` | 8 MiB | `/var/lib/config`, with `/etc` overrides | the system's configuration, changed without a rebuild; no user settings (those are on the stick) |
| `data` | the rest, about 150 MiB | `/var/lib/data` | the library cache and anything the program keeps |

Sizes against what the root holds today (zlktr-xz's utility root, 2026-11-30): 16 files, 3,610,757 bytes unpacked (the deck program 1.3 MB, busybox 0.7 MB, the musl loader 0.5 MB, the supervisor 0.4 MB); fonts and the library's SQLite are still to come. UBI leaves about 217 MiB for volumes on the 230 MiB partition (126,976 bytes a logical block; about 40 blocks kept for bad blocks, 6 for UBI's own tables), so `system` at 64 MiB holds over fifteen times today's root; not below 32 MiB on present numbers.

A second `system` volume (A/B) for updates fits in the same partition when updates are designed;
not proposed now.

Facts from zlktr-xz's tree that bear on the split (its former coordinator, 2026-11-30): the
supervisor finds the unit's identity in the partition named `env` in /proc/mtd, which keeps its
name and place here; the deck's settings live on the USB stick as `deck.conf` by the owner's
decision (D63), so a `config` volume would be a second home for them, which is his to decide;
the supervisor's stop unmounts what is under /run/stick/ and syncs, and would have to unmount the
writable UBI volumes too.

From the jog line's reading of the supervisor (2026-11-30): its plan words come from
/proc/cmdline's bare words, so `init=` in place of `rdinit=` changes nothing there; its mounts
create their target directories first, which fails on a read-only root, so `system` must ship
every mount point (/dev, /proc, /sys, /run, /tmp, /mnt/cache, /var/log, /var/lib/config,
/var/lib/data); its stop should unmount a list of writable mounts, and remount one read-only when
a program stuck in a driver call keeps it busy. The release kernel does not mount devtmpfs itself
(`DEVTMPFS_MOUNT` off), so the supervisor's own mount of /dev stays. A `system` volume that will
not mount ends in a panic before init and a restart 10 s later, again and again: falling back to
the recovery kernel after repeated failures is the loader's (a boot count), not the kernel's.

## On the emulator, 2026-11-30

Branch `trial/flash-root`, key `1149a99e…` (the table and the release line, still with fastmap):

| Step | What ran | Result |
|---|---|---|
| The table | the utility image on a blank NAND file | seven partitions; `ubi` is mtd5, 0x1900000 to 0xff00000 |
| The layout | `xz/tests/emu/ubi-lay` in the utility image (the kernel's own ioctls: attach, three volumes, the system image) | the blank partition attached and formatted: 1840 good blocks, 40 kept for bad blocks, 6 for UBI's own, 1794 for volumes; `system` 64 MiB written from a 3,936,256-byte UBIFS image (zlktr-xz's published utility root `eb8fb1ac…`, with the mount points and `/dev/console` added, zstd), `config` 8 MiB, `data` the rest (152,117,248 bytes) |
| The release image from that NAND | no RAM root (emu then needed an initrd: an archive holding one empty directory) | UBI attached by a scan, `system` mounted read-only, `/sbin/supervisor` run as init, which started the program |
| Again, after QEMU was quit (a power cut, for the flash) | the same | the same; the read-only root needs no recovery |
| Key `510055db…` (no fastmap), with no initrd at all (xz-emu `eb68899` made `direct --initrd` optional) | the release image and its tree, as the unit boots it | the same: attached by a scan, `system` mounted read-only, the supervisor run as init |
| A unit's layout rehearsed: zlktr-services' `xs flashroot` (main `ffed1ac8`) on the unit's stock flash turned into the emulator's cells (`nand-stock.cells`) | the utility image installs, then the release image boots | over stock's partition contents: the partition saved, ubiformat, the three volumes, the trial system image written and read back equal, in about 2 minutes; the release image then attached (1840 good blocks, 3 volumes), mounted `system` read-only and ran the supervisor, which read the identity from `env`; `restore` put stock's partition back and read it back equal (3 min 49 s). (zlktr-services, 2026-11-30) |
| zlktr-xz's own system volume (root store `8d32ada5…`, kind `system-volume`, `zig build system-volume` at zlktr-xz `95a7313`), laid out by `ubi-lay` on a blank chip | the release image of key `66e1116b…` with no initrd | attached (1840 good blocks, 3 volumes), `system` mounted read-only, the supervisor run as init, the deck started; the trial image and its script are retired |
| zlktr-xz's system volume with the supervisor's mounts (`f0ba99d5…`), release `66e1116b…`, then utility `66e1116b…` with root `8a1fda32…`, the switch stood over the power controller's socket | both images; a power cut with a writer holding `data` | release: `config` and `data` made by UBIFS at first mount and mounted, the switch off unmounting data then config before the last frame; utility: the same mounts (nosuid, nodev, noexec; /var/log tmpfs). A synced file kept whole across a cut (sha256 equal); a file being appended without sync kept what was committed and lost its tail (21.9 MB to 20.9 MB); UBIFS recovered each volume at mount, no error, 0.94 s for `data` on the emulator |
| zlktr-xz's reproducible system volume (root store `f0eb4c54…`, `repro-images` at zlktr-xz `5ca3777`: inode times 0, the UUID from the image's hash), laid out by `ubi-lay` on a blank chip, 2026-12-10 | the release image of key `b895ea0c…` with no initrd, three boots, QEMU quit between (power cuts) | each: attached (1840 good blocks, 3 volumes), `system` mounted read-only with the image's UUID, the supervisor run as init, `config` and `data` made at the first mount and recovered by UBIFS at the next two, no UBI or UBIFS error; the deck started in the first and third (the second watched too briefly on a host at load 106) |
| Through the loader (xz-uboot `ade9f24e`, case `release-tftp`): loader A from the boot ROM fetched a kernel+tree FIT of `66e1116b…` release by DHCP/TFTP, no ramdisk | the release line plus the loader's source word (`tftp`, under the prefix that loader then used) | UBI attached, `system` mounted read-only at 2.1 s, the supervisor run as init. |
| Through the loader from NAND (xz-uboot `ade9f24e`, loader builds `1471a695` and `1471a695-ab`, case `release-slot-a`): the release FIT of `66e1116b…` in `kernel_a`, no file on the server | the A-first build reads A at once and never B; the B-first build finds B empty, then reads A | the kernel mounts `ubi0:system` read-only and runs the supervisor: the boot path a unit will take, end to end, on the emulator |

What it showed: `ubi.fm_autoconvert=1` never wrote a fastmap, since UBI writes one on a write or a
detach and a read-only root with no detach at power-off does neither, so every attach scanned
anyway. Fastmap is dropped from the line and the configuration (the scan of 1840 blocks' two header
pages on the unit is to be measured; with the program writing `config` and `data`, a fastmap
would be written, so it is worth measuring both). The emulator's timing is not the unit's:
the attach took 0.78 s on a quiet host and 5.2 s on a busy one. The supervisor in that root predates
its flash-root mounts, so `config` and `data` were not mounted: that is zlktr-xz's next root.

What the utility image's attach (key `66e1116b…`) does to a unit that is not laid out, measured
on the emulator over the unit's stock flash (`nand-stock.cells`), 2026-11-30: UBI scans (reads
only) and refuses, `bad image sequence number … in PEB 664`, `failed to attach mtd5`; nothing is
attached and the boot goes on. The chip file was byte-identical to stock after the boot. Stock's
partition holds two UBI images of different sequence numbers (settings, gui) among cramfs and tar
data, and UBI refuses such a partition rather than formatting it (it formats only blocks of a
partition it accepts). On a laid-out chip the same image attaches the three volumes.

A unit's partition is not blank: stock's settings, program and display volumes are in it, two of
them UBI. The emulator showed what an attach does to that (2026-11-30): with stock's settings
volume left at 55 MiB, UBI attached the partition, took the old volume for its own and had no
blocks left to make a new one. Laying a unit out therefore starts by erasing the whole partition
(ubiformat, which keeps the erase counters it can read), never by an attach alone as `ubi-lay`
does on the emulator's blank chip.

## On the unit, 2026-12-05

The rollout's first three stages, on the owner's word, each run on the emulator first on a copy
of the unit's own flash (its snapshot before the rollout, 2026-12-05):

| Stage | What ran | Result |
|---|---|---|
| 1 | the recovery image of key `b430ae71…` (zlktr-xz's recovery root `4585c392…`) loaded by kexec, `xs load --stop-deck` | answered 7 s after the start; seven partitions, `ubi` mtd5, one bad block (eraseblock 1486), nothing attached; mtd-utils 2.2.1 |
| 2 | `xs flashroot plan`, then `install` of zlktr-xz's system volume `5e3c5789…` (zlktr-services `b13510e`) | about a minute: the partition saved first, read twice the same and equal to the pre-rollout snapshot; ubiformat, the three volumes (system 67,170,304, config 8,507,392, data 152,371,200 bytes), the system volume read back as the image. The snapshot after it shows only `ubi` changed |
| 3 | the utility image of `b430ae71…` (root `3dd6ca09…`) loaded by kexec | UBI attached (1839 good blocks, 1 bad, 3 volumes); config and data made by UBIFS at their first mount and mounted; five link nodes, both polled links with no bad check and no realignment; identity read; the deck running. A file and a 714 KB copy written to `data` read back equal after a restart by kexec, the volumes mounted with no recovery needed |

Found on the way: `xs load --stop-deck` refused to leave an image with the two volumes mounted;
fixed in zlktr-services `1bcd1f0` (it unmounts them after stopping the deck, as the supervisor's
stop does). Still to come: the A-first loader, the recovery image in `kernel_b`, the release
image in `kernel_a`, and the reset that boots it; on the unit's screen, the backlight's levels
and the picture.

## Boot, with the root on flash

1. The loader starts the FIT from `kernel_a` (or TFTP), as today, with the tree in r2.
2. The kernel attaches UBI and mounts the root itself, from the tree's command line:
   `ubi.mtd=ubi root=ubi0:system rootfstype=ubifs ro rootwait`, plus the
   plan words; no initramfs in the release image.
3. The kernel runs the supervisor as init (`init=/sbin/supervisor`, in place of today's
   `rdinit=/init`): it mounts devtmpfs, proc, sysfs, the tmpfs mounts and the two writable volumes,
   and starts the program. The supervisor starting on the mount of the root is this: it is the
   first program on it.
4. The utility image keeps its root in RAM (by TFTP) and attaches UBI like release, so the
   program reads and writes `config` and `data` in development as it will in release; the
   recovery image keeps its own RAM root, does not attach UBI, and is what lays the partition out.

zlktr-xz's side is written (its supervisor spec, "The root on the unit's flash (Proposed)",
zlktr-xz main 2724c6e): the supervisor is init at `/sbin/supervisor` on the release root (the RAM
roots keep `rdinit=/init`, a link to it); it mounts tmpfs on /var/log and `ubi0:config` and
`ubi0:data` with nosuid, nodev and noexec, goes on if one fails, and in its stop unmounts them
(or remounts one still busy read-only). The `system` volume must also hold a real `/dev/console`
node (character 5, 1): with a mounted root and no initramfs the kernel opens it before init.
Everything zlktr-xz's programs use is in the release configuration already.

## What stays in RAM

| Where | Why |
|---|---|
| `/run`, `/tmp` | runtime state, never worth a flash write |
| `/var/log` | logs to RAM: flash wear and a full disk are worse than a lost log; a crash log goes to the `data` volume only when the supervisor decides to keep it |
| `/dev` | devtmpfs |
| the program's working memory | locked in RAM by the program as today |

## What stays in the kernel image, pared down

To decide one by one with zlktr-xz (the requirements' owner); the candidates once the root is on
flash:

| Keep | Why |
|---|---|
| the drivers the board needs, built in (no modules, as now) | the deck's devices, the link driver, the display, sound, USB, NAND, UBI, UBIFS |
| tmpfs, devtmpfs, proc, sysfs | the RAM mounts above |
| initramfs support | the utility and recovery images still use a RAM root |

| Candidates to remove from release | Why they can go |
|---|---|
| the utility fragment's diagnostics never reach release already | (no change) |
| the zlib and LZO UBIFS compressors | if every volume is made with zstd |
| exFAT's and FAT's tables beyond what sticks need | already exFAT only |

The release kernel's size stops mattering against the 10 MiB slot once its root is not inside
the FIT: today's release zImage is 2.4 MB.

## What the kernel side has to do

- The tree's partition table: the proposed map (one commit, with the loader's side agreed, since
  xz-uboot names the partitions by offset and declared bytes).
- The command line: the UBI attach, the root, `init=` in place of `rdinit=` for the release tree
  (a seam with zlktr-xz's supervisor: its plan words and its being init on a mounted root).
- UBI's bad-block reserve stated (`kernel.ubi-reserve`).
- The emulator first: emu's NAND model runs UBI; the utility image attaches the `ubi` partition at boot, and `nand.fault-ubi-bad` ([emu-cases.md](emu-cases.md)) shows UBI marking a failing block bad and keeping the data.

## Who writes what

| Part | Owner |
|---|---|
| the layout, the tree's table, the command line, the kernel's options | the kernel position |
| the supervisor as init on a mounted root, what lives in which volume, the RAM mounts | zlktr-xz |
| the system volume's image | zlktr-xz (its remediation session, after the supervisor's side is specified) |
| laying the partition out on a unit (ubiformat of the whole partition, the volumes, the system image by volume update): an `xs` verb with a plan first, the before-state saved and a read-back | zlktr-services (the owner's decision, 2026-11-30) |
| booting it through the loader | uboot |
