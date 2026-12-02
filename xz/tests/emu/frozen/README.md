# xzii's whole emulator check, frozen at bfd982e7

xzii's emulator check (`tests/e2e/emulator/` in xzii) as it was when xzii was archived, its
main final at `bfd982e7`. It boots xzii's deck software on the XZ machine (xz-emu) and walks
47 cases, then the recovery case on a machine of its own; one PASS or FAIL line per assertion,
its exit status the verdict.

Copied here on the owner's decision of 2026-11-30: this check stands in for the kernel's own
emulator cases (`kernel.emu-cases`, not built yet) when a key is handed over, until those
exist, and nothing relies on the archived xzii checkout. It replaces nothing of ours and is
removed with the task that builds `kernel.emu-cases`.

## Running it

    XZII_HOLDER=linux uv run --project xz xz/tests/emu/frozen/check.py KEY [--wait SECONDS] [--only CASE[,CASE...]] [--list] [--keep] [--sole] [--port N]

- `KEY`: a key of the kernel store. Every variant the check reads comes from `xzk path KEY
  VARIANT`, after the store's checks: `utility` (the machine's kernel and the emulator's tree),
  `recovery` (the recovery case's machine) and `release` (the `bound` case reads its
  `drivers.json`).
- The machine is xz-emu's (`xz-emu direct`, the checkout beside this one or `XZ_EMU`). It takes a
  place of the `emulator` lease itself, under `XZII_HOLDER`; refused, the check stops with the
  holders named, or queues for `--wait SECONDS`. `--sole` takes both places (the timing cases
  beside a second machine are unmeasured). The start line gives the host's load averages.
- What a run makes goes under `xz/.cache/frozen/` (ignored by git): its run directory (removed
  when it passes; a failed run keeps its logs for two days), the stick image, the host's
  `nandpack` (compiled from xz-emu's committed `machine/bch.c`). The stick cases make their
  images in a privileged container from `stick.Dockerfile`, built once by `docker build`.
- Needs: `zig` (the guest helpers in `guest/`, `nandpack`), Docker, xz-emu's QEMU build,
  xzii-services' `xs`.

## What it boots: the frozen store

`/Volumes/PMD/build/frozen-xzii/bfd982e7/` (read only; `XZ_FROZEN_STORE` names another),
copied once out of xzii on 2026-11-30. Its `manifest.json` gives every file's SHA-256 and
where it came from; the check verifies every file against it before a machine starts and
stops if one differs.

| In the store | What | From |
|---|---|---|
| `rootfs/utility/initramfs.cpio.gz` | the deck's root the machine boots (the program, the probes, the supervisor's development image) | xzii `build/`, rootfs step built from xzii `164b3f43`, SHA-256 `913bee23…`, as its stamp says |
| `rootfs/recovery/initramfs.cpio.gz` | the recovery root | xzii `build/`, built from xzii `d717dca4`, SHA-256 `c88d169e…` |
| `app/bin/*`, `app/sbin/*` | the program and tools inside those roots, kept for the record (not booted on their own) | xzii `build/`, app step built from xzii `72dfefec`; `deck` SHA-256 `4c897b38…` |
| `stamps/*.json` | xzii's build stamps for those three steps | xzii `build/stamps/` |
| `fixtures/*.json` | the bench records the cases take frames from (stock's start and session frames, the power press) | xzii `bfd982e7:docs/components/bench/reference/` |
| `deck/board.zig`, `deck/config.zig`, `deck/ui/layout.zig`, `deck/library/sqlite.zig` | the program's figures the cases read (the touch line, configuration values, the layout, SQLite's version) | xzii `bfd982e7:deck/` |

The bench records and the program's figures are kept in the store, not in this repository:
the records are frames of the deck's stock software on its links, which no commit here
carries.

How the copies were checked: each stamped output's SHA-256 matches its xzii stamp; each
program file inside both roots matches the stamp's input and the copy in `app/`
(`manifest.json`, `roots_hold`).

**What the roots were built from.** No root built from `bfd982e7` exists: xzii's last builds
are from earlier commits (above). The app step was built from `72dfefec`; between it and
`bfd982e7`, fifteen of its inputs changed (the Ableton Link SDK linked in, 8 s held ahead of a
playhead, the stick's write path). The cases changed in that range are `abl_link` (new),
`timing` (one counter's name), `ring_probe` (how the longest stream is chosen) and `recovery`
(two checks added); those may fail on the frozen roots whatever the kernel. The configuration
values the cases read are the same at both commits.

## What changed against xzii's copy

The first commit that adds this directory is xzii's files byte for byte; the second makes them
run here: the modules sit side by side and import as plain modules; the kernel comes from the
store by key; xzii's roots, figures and fixtures come from the frozen store in place of its
build directory and stamps; what a run makes goes under `xz/.cache/frozen/`; the stick image is
made in the container `stick.Dockerfile` describes. No case's assertion was changed. The NAND
image it writes is byte for byte xzii's.

## Known failures

Measured 2026-11-30 on xz-emu's QEMU `8dee9dd5cebc`, with the controls named; the counts are
assertions (PASS and FAIL lines), not cases.

| Key | Commit | Whole run | Exit |
|---|---|---|---|
| `8088cc78…` | `10f4c827` | 384 passed, 16 failed (host load 7.0 at start, 52.4 at one reading during the deck's cases) | 1 |
| `510055db…` | `ad4cebc4` (the flash root, UBI table) | 363 passed, 14 failed (host load 12.3 at start) | 1 |

Then `--only frames,audio,ring_probe,clock_stopped,timing,midi_clock,abl_link,nand_faults` at a
host load of 2.5 to 4.4 on each key, and on xzii's own kernel key `560f20c5…` (`f16f469c`, the
one xzii's kernel.lock named at its freeze) as the control.

### Fail on every kernel, xzii's own included: not the kernel

- `timing`, "the counters' text has room": the case at `bfd982e7` looks for the counter
  `timing.link_clock_slip_us`, which came with the Ableton Link work after the frozen program
  was built (`72dfefec`). The frozen program predates the frozen check.
- `abl_link`, all five assertions: the case came with the Link SDK (xzii `6da0a910`), after the
  frozen program was built; the program has no Link. The same cause.
- `nand_faults`, "with the environment gone the supervisor's record says so and it makes
  nothing up": the record is right (`missing no-environment`) and eth0 still has the
  emulator's identity address after the power cut resets the machine. It fails the same way on
  `560f20c5`, so no kernel change since the freeze causes it; the supervisor sets no address on
  that boot, so the address is the one the machine's Ethernet kept across the reset.

### Fail because the kernel changed on purpose since xzii froze

- `midi_clock`, all five assertions: since `d798e81d` the emulator's tree has the deck's USB-A
  hub on, as the machine now has it, so a USB-A device is `1-1.1` or `1-1.2`. The frozen
  program's test table still says the emulator's one socket is the host port `1-1`
  (`deck/board.zig`, `usb_a`), and says so: "midi: snd/midiC1D0 is on USB device 1-1.1, which
  is in no USB-A socket of the board's: left alone". On `560f20c5` (hub off in the tree) the
  current machine holds its hub off the port and the device is never seen at all.

### Changed in the copy, for the kernel's table of 2026-11-30

The release line's table (`359b6195`) has one `ubi` partition from 25 MiB to 255 MiB in place of
stock's partitions there. Two things in the copy followed stock's table and are changed for it,
the only changes to what the cases assert on: `nand_ecc`'s UBI partition is `ubi` at 0x1900000
(was `quickboot` at 0x9400000), and the check's NAND image no longer holds stock's `settings` UBI
volume at 55 MiB, which is inside the new partition (`ubiimg.py`, which made it, is gone). On
`510055db` after the change, `startup`, `nand`, `nand_ecc` and `nand_faults`: 53 passed, 1
failed, the `nand_faults` identity assertion listed above.

### Changed in the copy, for the utility image's attach (kernel `5a9f3a9d`, 2026-12-01)

The utility image attaches the `ubi` partition at boot. `startup`'s assertion that no UBI device
is attached now checks that the attached devices are the ones the command line names, and
`nand_ecc` and `nand_faults` detach what the boot attached before their own attach.

### Fails since the boot attach, not a kernel fault: `nand_faults`, a block marked bad under UBI

On `667da933` (twice, at host loads 7.6 and 6.3): "a program and then an erase fail under UBI:
the file is whole and one more block is bad (0 to 0)". The guest's log shows the program fault
fire, UBI move the data (`recover PEB 529, move data to PEB 535`, `data was successfully
recovered`) and torture the block; the one-shot erase fault lands on the torture's first erase,
UBI retries it (`error -5 while erasing PEB 529, retry`), and the block passes (`PEB 529 passed
torture test, do not mark it as bad`): right for a fault that does not repeat. Measured on `510055db` the same day (rerun,
passed, 0 to 1): there UBI still had erase work pending from the case's own fresh attach when the
faults were armed, so the faults met its erase worker (`error -5 while erasing PEB 414, retry`,
then the program fault on the erase counter header of PEB 420, `__erase_worker: failed to erase
PEB 420`, `mark PEB 420 as bad`). Under the utility image the partition was attached and
formatted at boot, nothing is pending, and the faults meet a UBIFS write and a torture instead.
Both are UBI handling a one-shot fault correctly; which path is met depends on pending work. The
kernel's own NAND cases should arm faults that persist.

### Timing on a loaded host: pass on the same key in another run

- `frames` (a late flip): failed in the whole run on `8088cc78` and in the rerun on `510055db`;
  passed in the whole run on `510055db` and in the rerun on `8088cc78`.
- `ring_probe`, both links at once on cores 1,1 and 0,1 (streams suspended and prepared again,
  errno 86): failed only in the whole run on `8088cc78` (a load of 52.4 read during it); passed in every other run.
- `clock_stopped`, "deck 2 the one it had": failed only in the whole run on `8088cc78`.
- `audio`, the pointer and stamp moving together: failed only in the whole run on `510055db`
  (streams 4 and 6, the pointer going back); passed in every other run.

### Neither a broken copy nor a kernel regression was found

Every failure above fails the same way on xzii's own kernel, or follows from a change the
kernel made on purpose, or passed on the same key in another run.
