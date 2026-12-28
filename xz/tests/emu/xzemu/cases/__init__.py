# SPDX-License-Identifier: GPL-2.0-only
"""The cases. Each is a function of the run's Context that checks one property and returns
(passed, what it read); its docstring is the property. `case(name, boot)` registers it: boot
"none" (read from the store, no machine), "utility" (the utility variant's machine, cases run in
the order registered on one boot) or "recovery" (the recovery variant's machine, after). A case
leaves the machine as it found it, or says in its docstring what it changes."""
from dataclasses import dataclass, field
from pathlib import Path

from xzk import source

BOOTS = ("utility", "recovery")
CASES = {}


@dataclass
class Case:
    name: str
    boot: str
    doc: str
    fn: object
    late: bool = False


def case(name, boot="utility", late=False):
    def register(fn):
        CASES[name] = Case(name, boot, " ".join((fn.__doc__ or "").split()), fn, late)
        return fn
    return register


def ordered(modules):
    """The table in the order cases run on a boot: by module, as listed, then as written; a
    `late` one after the others that share the boot, before the last module's, which end it."""
    rank = {m.__name__: i for i, m in enumerate(modules)}
    table = sorted(CASES.values(), key=lambda c: len(modules) - 1.5 if c.late else rank[c.fn.__module__])
    CASES.clear()
    CASES.update((c.name, c) for c in table)


@dataclass
class Context:
    key: str
    record: dict
    variants: dict
    repo: Path
    cache: Path
    emu: Path = None
    initrd: Path = None
    machine: object = None
    boot: str = ""
    counted: bool = True
    facts: dict = field(default_factory=dict)

    @property
    def m(self):
        return self.machine

    def booted(self):
        """After every start of the machine: what the cases share of it is read again, and the
        polled microcontrollers given their replies at rest."""
        links.at_rest(self)

    def source(self, path):
        """A file of this repository as the key's commit has it."""
        # from the store of commits, which has the whole tree (a checkout may be sparse); the
        # run put the commit there before any machine was started
        return source.show(self.record["source"]["commit"], path)

    def tree(self, variant="utility", name="imx6q-xdj-xz-emu.dtb"):
        """The flattened tree's nodes, as (path, {property: bytes}), by xz/drivers.py's reader."""
        from ..tree import nodes
        return nodes((self.variants[variant] / name).read_bytes())


from . import build, devices, links, nand, power, resets, soc  # noqa: E402

# the order the modules' cases run in on a boot: the resets last, since each restarts the machine
ordered([build, links, power, nand, soc, devices, resets])
