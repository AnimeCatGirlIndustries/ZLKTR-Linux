> [!WARNING]
> **Here be dragons.** ZLKTR replaces the software on a Pioneer DJ XDJ-XZ. Using it
> means building and flashing your own boot images, kernels and root filesystems, and
> writing to the unit's NAND flash. **You need to know what you are doing: a mistake can
> brick your controller.** Back up the stock flash before you touch it, and keep a way
> to restore it.
>
> This is **very much a work in progress**. Interfaces, formats and procedures change
> without notice, much is unfinished or unproven on hardware, and nothing here is
> supported by or affiliated with Pioneer DJ / AlphaTheta.

# ZLKTR-Linux

The Linux kernel for the Pioneer DJ XDJ-XZ, for ZLKTR. The branch `xdj-xz/7.3` is upstream
Linux v7.3.4 with each change of ours as a commit on top. It adds the board's device trees,
the configuration of each kernel we build, and the drivers the deck needs: the link to its
microcontrollers, the sound card's codec, the USB-A hub's release, and changes to the display
drivers so the picture the boot loader leaves stays up until the kernel's first mode set.
Every driver is built into the kernel; there are no modules. Upstream's own `README` beside this file is Linux's.

## Where things are

| Path | What it is |
|---|---|
| [`xz/README.md`](xz/README.md) | the build, the variants and the kernel store, in detail |
| [`xz/docs/architecture.md`](xz/docs/architecture.md) | how the pieces fit and how the main mechanisms work |
| [`xz/docs/kernel/`](xz/docs/kernel/README.md) | the kernel's spec, notes and tasks: the board, the boot, the root on flash |
| [`xz/docs/mculink/`](xz/docs/mculink/README.md) | the microcontroller link driver's spec and tasks |
| [`xz/docs/audio/`](xz/docs/audio/README.md) | the sound card's spec, notes and tasks |
| `arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz*.dts`, `xz-recovery.dtsi` | the device trees: the deck, the emulator, recovery, diagnostics |
| `arch/arm/configs/xz-*.config` | the configuration fragments each variant is built from |
| `drivers/misc/mculink/` | the microcontroller link driver: `link.zig` is its logic, `dev.c` its kernel side |
| `sound/soc/codecs/d810.c` | the codec driver for the mixer's DSP |
| `drivers/usb/misc/tusb4020-smbus.c` | releases the USB-A hub onto its port |
| `xz/build.sh`, `xz/kbuild.Dockerfile` | the build and the container it runs in |
| `xz/tests/` | the build store's tests, and the kernel's own emulator cases and their test root (`xz/tests/emu/`, run by `xzemu`) |
| [`AGENTS.md`](AGENTS.md) | how work is done in this repository, for everyone working in it |

Tasks and their state are in each component's `status.toml` under `xz/docs/`.

## Building

There are three kernels, the variants: `release` (the deck's own, its root on the NAND
flash), `utility` (for development, its root in RAM) and `recovery` (the fallback, which also
lays the flash out). `xz/README.md` says what each holds.

The build runs in a container, so it gives the same bytes on any host. With Docker:

```sh
docker build -q -t xz-kbuild -f xz/kbuild.Dockerfile xz
docker run --rm -v "$PWD":/src:ro -v "$PWD/out":/out -v "$PWD/build/kobj":/kobj \
  -e VARIANTS="release utility recovery" -e OUT=/out -e KOBJ=/kobj xz-kbuild sh /src/xz/build.sh
```

Each variant's kernel, trees and configuration land in `out/<variant>/`. Before any kernel is
built, `build.sh` runs the link driver's logic tests (`zig test drivers/misc/mculink/link.zig`).

The project builds through `xzk` (`uv run --project xz xzk build`), which names each build by a
key over its inputs and keeps it once in a kernel store, so the programs that use the kernel
pin one build by its key. It takes a build lease from ZLKTR-Services' `xs` tool first.

## Testing

- The link driver's logic: `zig test drivers/misc/mculink/link.zig` (also run by every build).
- The build store and the harness's own tests: `uv run --project xz pytest -q xz/tests`.
- On the emulator (ZLKTR-Emulation): `uv run --project xz xzemu KEY`, the kernel's own cases,
  one property each, on a test root built in this repository (BusyBox and a small Zig program);
  it boots a stored build's utility and recovery kernels and drives the machine's far ends
  itself. What each case checks: `xz/docs/kernel/notes/emu-cases.md`.
- On GitHub, on every push (`.github/workflows/ci.yml`): the store's tests and lint, then the
  three kernels built in the pinned container (with the link driver's tests first), and every
  file compared with the published release of the same inputs (`xzk reproduce`), so a release
  is shown to be what this source builds.
- On the unit: by hand, as each spec records. Much is proven only on the emulator so far.

## Related projects

| Repository | What it is |
|---|---|
| [ZLKTR-XZ](https://github.com/AnimeCatGirlIndustries/ZLKTR-XZ) | The primary ZLKTR runtime on the XDJ-XZ: the deck program, the supervisor (PID 1), and the root images they live in (the utility image, the recovery image with its flash tools, and the system volume for the root on flash) |
| [ZLKTR-Core](https://github.com/AnimeCatGirlIndustries/ZLKTR-Core) | The core library shared across targets: the data model and its codecs, real-time primitives, 9P with pairing and encryption, mDNS discovery, settings, the library's database |
| [ZLKTR-Linux](https://github.com/AnimeCatGirlIndustries/ZLKTR-Linux) | The Linux kernel for the XDJ-XZ, with its drivers: the microcontroller links, the audio card, the display |
| [ZLKTR-UBoot](https://github.com/AnimeCatGirlIndustries/ZLKTR-UBoot) | The U-Boot loader and boot tooling for the XDJ-XZ: network boot by TFTP and the NAND slots |
| [ZLKTR-Emulation](https://github.com/AnimeCatGirlIndustries/ZLKTR-Emulation) | QEMU, its extensions and tooling for emulating the XDJ-XZ, used to test without the hardware |
| [ZLKTR-Services](https://github.com/AnimeCatGirlIndustries/ZLKTR-Services) | Development tools for the project's resources: image packaging, the TFTP server, unit and emulator leases, NAND writers |
