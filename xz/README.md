# xz: the Pioneer DJ XDJ-XZ on this tree

This branch, `xdj-xz/7.3`, is Linux v7.3.4 with what the XDJ-XZ needs: our changes to the
kernel as commits, the deck's device trees in `arch/arm/boot/dts/nxp/imx/` (`imx6q-xdj-xz*`,
`xz-recovery.dtsi`), its configuration fragments in `arch/arm/configs/xz-*.config`, and in
this directory the build and the tools around it.

| File | What it is |
|---|---|
| `build.sh` | builds the variants into `$OUT`, in `kbuild.Dockerfile`'s container (its header says how) |
| `kbuild.Dockerfile` | the container: Debian 13.7 from a dated snapshot, the ARM cross compiler, Zig, Python |
| (`drivers/misc/mculink/`) | the microcontroller link driver, built in (`CONFIG_XZ_MCULINK`); `build.sh` runs `link.zig`'s host tests first |
| `drivers.py` | whether every device a tree enables has a driver; `drivers.json` per variant |
| `pads.py` | the pin settings of the stock kernel's board file, as a tree's |
| `tests/emu/` | the kernel's own emulator cases, `uv run --project xz xzemu KEY`: the runner and cases (`xzemu/`) and the test root's sources (`guest/`); what each case checks is `docs/kernel/notes/emu-cases.md` |

## The variants

| Variant | Fragments | Started by |
|---|---|---|
| `release` | `xz-common`, `xz` | the loader |
| `utility` | `xz-common`, `xz`, `xz-utility` | the loader, or by kexec |
| `recovery` | `xz-common`, `xz-recovery` | the loader, or by kexec |

Each tree's `/chosen/bootargs` is the whole command line. Its words `dev`, `emu` and
`recovery` are the plan words of the deck's supervisor, and `rdinit=/init` names its init:
a change to them is made here and in the deck's project together.

## Building

A build is named by a key over the committed build inputs, the container's image ID and the
variants, and is kept once in the store; `xzk build` runs `build.sh` in
the build's container. The same inputs give the same bytes: no host, user, time or build count goes into the
image, and `LOCALVERSION` is set, empty, so the release stays `7.3.4` past the tag.

The build's source is the commit, never the working files. `xzk build` first has the commit
in the machine's store of kernel commits (`kernel-source.git` in the build directory, beside
the builds; each held commit under `refs/commits/<commit>`, at depth 1), taking it from this
checkout, so a commit need not be pushed. Every build, on any host and from any kind of
checkout, then reads the store's archive of that commit; none of the checkout's source is
mounted (the one file the container is given from a checkout is this tooling's `kept.py`).

A build keeps its source directory and its object directories for the next one, so a
build compiles what changed and not the whole kernel. Inside the container, before
`build.sh`, `xzk/kept.py` brings the kept source to the archive by content: a file whose
bytes are unchanged keeps its time, a changed or new one is written with the present time,
and what the archive does not hold is removed. The kept source says which commit it was last
brought to (`.xzk-commit`), and the store remembers which it was last sent (`refs/xzk/kept-N`):
the next build sends only what differs from that commit and the names no longer there, which
`kept.py` takes only if the directory says that same commit. Otherwise (another host's
directory, a bringing that died, a volume removed, more than 2,000 files changed) the build is
run again at once with the whole archive, as with `--fresh`. A tree that held a file or directory whose name ends `.xzk-new`,
or `.xzk-commit` at its top, would be refused: those names are the tool's. A part takes away only the
names the commit dropped: a file that is not the tree's, should anything ever write one into
the kept source (`build.sh` writes none), stays until the next whole archive.
A build starts at once, whatever else builds, but for a wait while another writes its commit to
the store of commits; it refuses with under 8 GB free. The kept directories are numbered pairs, each used
by one container, `xz-kbuild-N`: Docker gives a name to one container only, and a build takes the
first number whose name it gets. A pair costs about 2.5 GB, and the first build in a new one
compiles everything. On macOS a pair is the Docker volumes `xz-kbuild-src-N` and
`xz-kbuild-obj-N`, where the compiler's file traffic stays inside the virtual machine; on Linux it
is two directories of those names in `kernel-work` in the build directory, written by the
container's user: with a Docker that runs as root they are root's, and `xzk build --fresh` is what
empties them. The container has an init, so a signal that ends the build ends the container; one
that a killed `xzk` left all the same is removed by the next build, which knows it by the process
and its start in the label `xzk.builder`; that build's archive and output go with it. Two builds of one key both finish, and the first makes the entry.
`docker volume rm xz-kbuild-src-N xz-kbuild-obj-N` gives a pair's room back while no build uses
it; `xz-kbuild-src` and `xz-kbuild-obj`, without a number, are those of an `xzk` from before 2027
and go, with `src`, `kobj` and any `staging-*` in `kernel-work` and the ref `refs/xzk/kept` in `kernel-source.git`,
when no checkout that old builds any more. The kept objects
are another build's only while this build image made them and none is later than the
present time; otherwise they are emptied and everything is built (make does not see a
changed compiler or Zig behind an unchanged command line, nor a source written by a clock
behind the one its object was made under). `xzk build --fresh` empties both directories
first. `ZLKTR_BUILD_JOBS=N` holds the container to N processors (the umbrella's `tools/wide`
sets it beside other use of the host). The published bytes do not depend on what was kept:
[status](docs/kernel/status.toml) records the check. Only the requested artifacts cross
back. All builds use the same container, input key and manifest checks.

A worktree's checkout is made from that store by the umbrella's `tools/kernel-checkout`:
sparse, its objects borrowed from the store (git's alternates), fetching from the store and
pushing to the published repository. The store has one writer at a time (a lock directory
beside it, naming its holder's process; the others wait). It is published, not cache: nothing
prunes it, and it is not removed while a checkout stands, whose objects are in it. Whoever then
removes it holds that lock, with no build running. An emulator run puts its built commit
there before it starts a machine, and its cases read the driver's source there.
`git grep PATTERN HEAD` in a checkout searches the whole tree, files outside the sparse set too.

## The store and `xzk`

`xzk` (`src/xzk/`, a uv project in this directory) builds this branch's commit into the kernel
store and gives consumers its files only after checking them.

```sh
uv run --project xz xzk build [--variants release utility recovery]
uv run --project xz xzk key [COMMIT]                         # the key a build would have; builds nothing
uv run --project xz xzk path KEY|COMMIT VARIANT              # the variant's directory, after the checks
uv run --project xz xzk require KEY|COMMIT VARIANT [FILE ...]  # the checks alone: exit 0, or 1 and why
uv run --project xz xzk publish KEY|COMMIT                    # the build as a GitHub release (tag kernel-<key12>)
uv run --project xz xzk fetch KEY                             # a published build into the store, every file checked
uv run --project xz xzk reproduce OUT                         # build.sh's OUT against the published build of the same inputs
```

A build handed over to zlktr-xz is published as a release of ZLKTR-Linux: its `manifest.json`
and one `<variant>.tar.gz` a variant, on a tag `kernel-<first 12 hex digits of the key>` at the
build's commit. `xzk fetch` reads them by plain HTTPS, needing no login, so a machine that never
built a kernel (a CI runner) gets the same checked store entry and `xzk path` works there too.

The store is `kernel/` in the machine's build directory, `ZLKTR_BUILD_DIR`: an absolute directory that is there, never defaulted. The umbrella's `tools/env` names it from the machine's setting (`git config zlktr.build`); `xzk` reads the environment only and refuses without it. `xzk key`, `xzk reproduce` and the host tests need none. The kernel version comes from the committed Makefile even in shallow clones. Store layout

- `<key>/manifest.json` and `<key>/<variant>/...`, with the files `build.sh` leaves: the seven every variant has
  (`store.KINDS`), and the further trees of utility (two) and recovery (two) (`store.VARIANT_KINDS`);
- `by-commit/<commit> -> <key>`.

The key is the SHA-256 of the build's inputs, the image ID and the variant list, all known
before anything is built. The inputs are the commit's tree without xzk's own files (`xz/src/`,
`xz/tests/`, `xz/pyproject.toml`, `xz/uv.lock`, `xz/.gitignore`, this README, `xz/docs/`, the root `AGENTS.md`, `CLAUDE.md` and `README.md`, and `.github/`). So a change to the
tool or the documentation keeps the key, and any other change makes a new one. A key, or a commit,
can be given by a prefix of at least 7 hex digits that fits exactly one build. The manifest (`schema` 1, `kind` `kernel`) records:

- the source: commit, input digest, branch, upstream tag, `modified: false`;
- the image and the compiler, which must be the same in every variant's config;
- each variant's release and its files, with kind, bytes and SHA-256.

`xzk build` refuses a tree with changes and does nothing when the key is already in the store.
Otherwise it runs `build.sh` in the container, into a
temporary directory in the store. That directory becomes `<key>` once the manifest is written; an
entry is never changed afterwards. A consumer names a key or a commit. It is refused unless the
manifest is that entry's, the source was not modified, and every file it uses has the manifest's
hash. Nothing is found by "latest".

Tests use a stand-in build (no Docker, no kernel): `uv run --project xz pytest -q xz/tests`. A stored
build's kernels are checked on the emulator by `uv run --project xz xzemu KEY`.
