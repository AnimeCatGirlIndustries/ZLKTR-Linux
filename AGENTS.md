# xz-linux: instructions for a session working here

The Linux kernel of the Pioneer DJ XDJ-XZ: this fork, branch `xdj-xz/7.3`, is upstream v7.3.4
with each change of ours as a commit, the deck's device trees, configuration fragments and the
microcontroller link driver. What it is and how it is built: [xz/README.md](xz/README.md); the
specs, notes and tasks: [xz/docs/](xz/docs/kernel/README.md). The session here is the kernel
position, named `linux`.

## The stack, to confirm before acting

| Question | Claim | How to confirm |
|---|---|---|
| Who am I, who else runs | `linux`; the other projects' sessions are `xzii - Orchestrator` and xzii's positions, `uboot`, `emu`, `xzii-services` | `ListAgents` |
| Repository and checkout | `/Volumes/PMD/Projects/xz-linux`, the main checkout, on `xdj-xz/7.3`; `origin` is upstream stable and is never pushed to | `git rev-parse --show-toplevel --abbrev-ref HEAD` |
| Python | uv only | `uv run --project xz ...` |
| A build | one at a time, in the container, into the store `/Volumes/PMD/build/kernel` | `uv run --project xz xzk build`; it takes the `kernel-build` lease itself |
| What is running | one emulated machine on this host at a time; the unit is one device shared by every session | `xs lease status` |

## Resources only one holder can have

Leases are xzii-services' (`/Volumes/PMD/Projects/xzii-services/AGENTS.md`, "Resources only one
holder can have"). `XS=/Volumes/PMD/Projects/xzii-services/.venv/bin/xs`, called directly, with
`XZII_HOLDER=linux`.

| Resource | Lease | Covers |
|---|---|---|
| A kernel build | `kernel-build` | taken by `xzk build` |
| The emulator | `emulator` | any emulated machine, the whole check included |
| The unit | `unit` | anything that changes it or runs on it; reading it over SSH needs none |

Held by another: exit status 75 and the holder's name. Wait or do something else; never work
around a refusal and never ask another session to. Release before going idle.

`xs unit ssh` does not look at the lease. A script that runs on the unit checks, before every
on-unit line, that `xs lease status unit` still names its holder, and stops if it does not: a
lease released or lost in the middle of a script must not let its remaining lines run on
another holder's unit.

A lease is not a permission. These need Colin's word for that action: any write to the unit's
storage or boot environment; a load or boot of something unstable that may need a reset;
anything lasting on a router.

## Who consumes the kernel, and what each seam is

Files and commands only; nothing is imported. A change to a seam is agreed with the other side
first and lands on both sides together.

| Consumer | Seam |
|---|---|
| xzii (supervisor, deck program, roots) | one build pinned by key in its `kernel.lock`; the command line's plan words `dev`, `emu`, `recovery` and `rdinit=/init`; the `/dev/mcu-*` record format |
| xz-uboot (loader B, U-Boot 2026.10) | what the loader hands over: the kernel spec's "What loader B hands over" |
| xzii-services (packaging, delivery, the store's `xzk`) | a variant's files by key; `xz/src/xzk/` is its code |
| xz-emu (the machine) | the emulator trees and the devices they enable |

When two of them ask for things that pull against each other, say so to both and to Colin, with a
proposal that meets each requirement and the system's.

## How a kernel change lands

1. Commit here. The tree is clean before a build: `xzk build` refuses changes.
2. `xzk build`: a new key in the store, unless only `xz/docs/`, this tool's files or
   `xz/README.md` changed (those keep the key).
3. In a worktree of xzii, a branch that sets `kernel.lock` to the new key and commit; one
   passing whole emulator check on that head, run by this session under the emulator lease.
4. Hand the branch to `xzii - Orchestrator` by message: what it holds, what ran with counts and
   exit statuses, what did not run, what is unproven on the unit. One kernel change, one key,
   one lock bump.

Never write into another checkout's working tree, and read another project's committed state
(`git show HEAD:path`), not its uncommitted files. Never `git stash pop`; stage by path.

## Never in a commit or a message

The unit's Ethernet address or serial number, or any host's address. Anything taken from a
deck's own software or storage. A model's name. Nothing is hidden from Colin: show him the
actual values when he has to decide about them.

## How work is done here

- Our changes to upstream code are few, one commit each, with the reason in the message.
- One current way to do each thing: what is replaced goes in the same change, with its
  fragments, tree nodes, documents and tests. Nothing is kept for compatibility without a
  task that names what removes it (today: stock loader A, `kernel.stock-loader-removal`).
- The tree states the board. A loader fixes up only what a tree cannot know.
- A fact is written in one place; documents say what is true now. State is in the
  `status.toml` files.
- The emulator first: a change runs there before the unit sees it.
- Report only what was measured, in the turn it was measured.
