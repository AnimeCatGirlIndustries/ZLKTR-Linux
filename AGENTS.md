# xz-linux: instructions for every session working here

The Linux kernel of the Pioneer DJ XDJ-XZ: this fork, branch `xdj-xz/7.3`, is upstream v7.3.4
with each change of ours as a commit, the deck's device trees, configuration fragments and the
microcontroller link driver. What it is and how it is built: [xz/README.md](xz/README.md); the
specs, notes and tasks: [xz/docs/](xz/docs/kernel/README.md).

## Work and verification

Work on a topic based on origin/xdj-xz/7.3. Push tested changes to origin
without force. Never push to upstream. Keep upstream edits small and explain
each board-specific difference. Put static board facts in the device tree.
Use bounded, allocation-free interrupt paths and test timing assumptions.

Start with a failing focused case. Run `uv run --locked --project xz pytest xz/tests`
for tooling and `zig test drivers/misc/mculink/link.zig` for link logic.
Update the affected spec and its open constraints with the implementation.
Keep measurements reproducible and identities, captures and private paths out
of commits. Retire superseded code, configuration and instructions together.

## Resources only one holder can have

Leases are zlktr-services' (the umbrella's `zlktr-services/AGENTS.md`, "Leases and live
installations"). `XS=../zlktr-services/.venv/bin/xs` from this submodule's root, called directly, with
`ZLKTR_HOLDER` set to the session's own name.

| Resource | Lease | Covers |
|---|---|---|
| A kernel build | `kernel-build` | taken by `xzk build` |
| The emulator | `emulator` | any emulated machine |
| The unit | `unit` | anything that changes the shared unit: a load, a restart, standby, a write to its storage, lights or registers. Reading it needs neither the lease nor asking (below) |

Held by another: exit status 75 and the holder's name. Wait or do something else; never work
around a refusal and never ask another session to. Release before going idle.

Reading the unit is ssh to look at `dmesg`, `/proc`, `/sys`, logs and versions: what takes
nothing from a running program and clears nothing. Not reading, and so under the lease: opening
a `/dev/mcu-*` node, which has one reader and gives each record once; `dmesg -c` or `-C`; and
`/dev/mem`, where reading some registers changes them.

`xs unit ssh` does not look at the lease. A script that changes the unit checks, before every
on-unit line, that `xs lease status unit` still names its holder, and stops if it does not: a
lease released or lost in the middle of a script must not let its remaining lines run on
another holder's unit.

A lease is not a permission. Obtain explicit direction for everything in the unit's row above,
any write to its storage or boot environment and any load among them, for what is named there as
not reading, and for anything lasting on a router.

## Consumers

| Party | Seam |
|---|---|
| zlktr-xz (the deck's programs, the supervisor, roots; the requirements) | one build pinned by key and commit in its `kernel.lock`, read through `xzk path`; the command line's plan words `dev`, `emu`, `recovery` and `rdinit=/init`; the `/dev/mcu-*` record format and ioctls, the power switch's attribute and key (the mculink spec); `CONFIG_IO_URING` and `CONFIG_SIGNALFD` in every variant |
| xz-uboot (the loader, U-Boot 2026.10, both copies on the unit) | what the loader hands over: the kernel spec's "What loader B hands over" |
| zlktr-services (packaging, delivery, leases, the store's `xzk`) | a variant's files by key; `xz/src/xzk/` is its code |
| xz-emu (the machine) | the emulator trees and the devices they enable |

## Kernel changes

Build a clean commit with `uv run --project xz xzk build`, through the
umbrella's `tools/env`: the store is `kernel/` in the machine's build
directory (ZLKTR_BUILD_DIR, never defaulted), beside the shared XS_STORE. Tooling and docs alone do not
change the kernel key. For new inputs, run the relevant [machine cases](xz/docs/kernel/notes/emu-cases.md)
during development and all cases before qualifying a key. Record failed and
uncovered properties. Publish a qualified key with `xzk publish KEY` after
its commit is available on origin. Update XZ's kernel.lock only after the
release is fetchable and test-deck passes with the exact key and source.
Never infer hardware behavior from emulator results.
