# kernel

Linux v7.3.4 with what the XDJ-XZ needs, as this branch (`xdj-xz/7.3`): our changes as commits,
the deck's device trees in `arch/arm/boot/dts/nxp/imx/`, the configuration fragments in
`arch/arm/configs/xz-*.config`, the build in `xz/` ([xz/README.md](../../README.md)).

| | |
|---|---|
| Spec | [spec/README.md](spec/README.md) |
| Notes | [notes/](notes/) |
| Tasks and state | [status.toml](status.toml) |

Links to the other projects' documents (zlktr-xz, xz-emu, xz-uboot, zlktr-services, and the archived deck project's
as the record) are relative to their checkouts beside this one.

## Tasks

Each component's `status.toml` (kernel, [audio](../audio/status.toml),
[mculink](../mculink/status.toml)) holds its `owner`, a one-line `summary` and its tasks:

| Field | Is |
|---|---|
| `id` | `<component>.<short-name>`, unique |
| `title` | what the task is; done when what it says is built and checked |
| `state` | `done`; `active` (someone works on it now); `todo` (can be started: nothing outside our control is in the way); `blocked` (cannot go on until `blocked_by` changes) |
| `phase` | `before-unit` (needs no hardware); `first-contact` (on the unit with the stock software, nothing written to it: over, and its tasks done); `bring-up` (our kernel and software running on the unit); `instrument` (what makes it a deck) |
| `needs` | task ids that must be done first |
| `blocked_by` | why, when the state is `blocked`, and only then |
| `session` | who works on it, when the state is `active`, and only then |
| `estimate` | working days, 1 when not given |

A task id of another component (`bench.`, `supervisor.`, `emulator.`, `deck.`) names one of
the archived deck project's tasks, archived with it at `bfd982e7`: the record of what was planned there. zlktr-xz
keeps no task ids; what is open there is a row of its `docs/board.md`.
