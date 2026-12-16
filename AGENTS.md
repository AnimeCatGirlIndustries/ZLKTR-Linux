# xz-linux: instructions for every session working here

The Linux kernel of the Pioneer DJ XDJ-XZ: this fork, branch `xdj-xz/7.3`, is upstream v7.3.4
with each change of ours as a commit, the deck's device trees, configuration fragments and the
microcontroller link driver. What it is and how it is built: [xz/README.md](xz/README.md); the
specs, notes and tasks: [xz/docs/](xz/docs/kernel/README.md).

This file is first for the kernel position, the session that holds the kernel position, in the umbrella's xz-linux submodule,
which owns this branch, its builds and what it hands over. Any other session working in this
repository (in a worktree, for a part of the kernel or its documents) follows it too. Another
session may add to this file after agreeing the addition with `linux`; it is not changed
around it.

## The stack, to confirm before acting

| Question | Claim | How to confirm |
|---|---|---|
| Who am I, who else runs | the kernel position is `linux`. The other projects' sessions: `zlktr-xz` (the coordinator of zlktr-xz, the kernel's consumer) and its streams; `uboot` (xz-uboot), `emu` (xz-emu), `xzii-services`; sessions working in a worktree of this repository for a part of the kernel. Names can change across a restart: confirm them | `ListAgents` |
| Repository and checkout | `ZLKTR/xz-linux`, a submodule of the ZLKTR umbrella (shallow), on `xdj-xz/7.3`; its `origin` is the published repository `git@github.com:AnimeCatGirlIndustries/ZLKTR-Linux.git` (public), where `xdj-xz/7.3`, the default branch, is pushed (never force); upstream stable is fetched only as `upstream` (`https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git`), never pushed to | `git rev-parse --show-toplevel --abbrev-ref HEAD --show-superproject-working-tree`; `git remote -v` |
| Python | uv only | `uv run --project xz ...` |
| A build | one at a time, in the container, into the store `$ZLKTR_BUILD_DIR/kernel` | `uv run --project xz xzk build`; it takes the `kernel-build` lease itself |
| What is running | up to two emulated machines on this host (the emulator lease has two places; `--sole` takes both, for timing); the unit is one device shared by every session | `xs lease status` |

## Resources only one holder can have

Leases are xzii-services' (the umbrella's `xzii-services/AGENTS.md`, "Resources only one
holder can have"). `XS=../xzii-services/.venv/bin/xs` from this submodule's root, called directly, with
`ZLKTR_HOLDER` set to the session's own name (`linux` for the kernel position).

| Resource | Lease | Covers |
|---|---|---|
| A kernel build | `kernel-build` | taken by `xzk build` |
| The emulator | `emulator` | any emulated machine |
| The unit | `unit` | anything that changes it or runs on it; reading it over SSH needs none |

Held by another: exit status 75 and the holder's name. Wait or do something else; never work
around a refusal and never ask another session to. Release before going idle.

`xs unit ssh` does not look at the lease. A script that runs on the unit checks, before every
on-unit line, that `xs lease status unit` still names its holder, and stops if it does not: a
lease released or lost in the middle of a script must not let its remaining lines run on
another holder's unit.

A lease is not a permission. These need the owner's word for that action: any write to the unit's
storage or boot environment; a load or boot of something unstable that may need a reset;
anything lasting on a router.

## Who sets the kernel's requirements, and who consumes it

zlktr-xz states what the kernel must provide: its programs' requirements of the kernel, and the
system's general technical requirements, are zlktr-xz's documents (its `AGENTS.md` and `docs/`).
A requirement reaches this repository as a message from zlktr-xz's coordinator, and lands as a
task here (`xz/docs/*/status.toml`) before any code. xzii is archived (its main is final at
`bfd982e7`): its documents stay as the read-only record of what was measured there, and are
cited as such, but it asks nothing of the kernel.

Files and commands only; nothing is imported. A change to a seam is agreed with the other side
first and lands on both sides together.

| Party | Seam |
|---|---|
| zlktr-xz (the deck's programs, the supervisor, roots; the requirements) | one build pinned by key and commit in its `kernel.lock`, read through `xzk path`; the command line's plan words `dev`, `emu`, `recovery` and `rdinit=/init`; the `/dev/mcu-*` record format and ioctls, the power switch's attribute and key (the mculink spec); `CONFIG_IO_URING` and `CONFIG_SIGNALFD` in every variant |
| xz-uboot (the loader, U-Boot 2026.10, both copies on the unit) | what the loader hands over: the kernel spec's "What loader B hands over" |
| xzii-services (packaging, delivery, leases, the store's `xzk`) | a variant's files by key; `xz/src/xzk/` is its code |
| xz-emu (the machine) | the emulator trees and the devices they enable |

When two of them ask for things that pull against each other, say so to both and to the owner, with a
proposal that meets each requirement and the system's.

## How a kernel change lands

1. Commit on `xdj-xz/7.3` (the kernel position) or hand a range to `linux` from a worktree:
   `linux` alone moves the branch, and pushes it to `origin` (never force) before a key built
   from it is handed over, so every commit a `kernel.lock` names is public. The tree is clean before a build: `xzk build` refuses
   changes.
2. `xzk build`: a new key in the store, unless only `xz/docs/`, this tool's files,
   `xz/README.md` or this file changed (those keep the key). A key in the store is not yet
   handed over: trial keys live there too.
3. The kernel's own emulator cases on the new key: `ZLKTR_HOLDER=linux uv run --project xz
   xzemu KEY --wait 600`, which takes the emulator lease itself
   ([notes/emu-cases.md](xz/docs/kernel/notes/emu-cases.md)). Every case passes, or the
   hand-over names each failure and its reason; it names too the properties no case covers
   (that note's "Not built").
4. Publish the key as a release, `xzk publish KEY` (the owner's word, 2026-12-03): zlktr-xz's CI
   takes it with `xzk fetch KEY` and fails on a `kernel.lock` naming a key with no release. Then
   hand the key to zlktr-xz's coordinator by message: key and commit, what it holds, what ran
   with counts and exit statuses, what did not run, what is unproven on the unit. zlktr-xz
   moves its `kernel.lock` only to a key handed over this way, with its own `test-deck` passing
   on it. One kernel change, one key, one hand-over.

Never write into another checkout's working tree, and read another project's committed state
(`git show HEAD:path`), not its uncommitted files. Never `git stash pop`; stage by path.

## Never in a commit or a message

The unit's Ethernet address or serial number, any chip's serial read off the unit, or any host's
address. Anything taken from a deck's own software or storage. A model's name. Nothing is hidden
from the owner: show the owner the actual values when they have to decide about them.

What is kept but never checked in (vendor manuals and firmware, the unit's identity and flash backups, captures and logs from sittings) is in `../xz-vault`, organized and indexed by its own `README.md`. A document here points to a file there by path and says what it shows; it never quotes an identity value. Evidence for a finding goes there, the finding itself is written here.

## How work is done here

- Our changes to upstream code are few, one commit each, with the reason in the message.
- One current way to do each thing: what is replaced goes in the same change, with its
  fragments, tree nodes, documents and tests. Nothing is kept for compatibility without a
  task that names what removes it (today: none).
- The tree states the board. A loader fixes up only what a tree cannot know.
- A fact is written in one place; documents say what is true now. State is in the
  `status.toml` files.
- The emulator first: a change runs there before the unit sees it.
- Report only what was measured, in the turn it was measured.
