# SPDX-License-Identifier: GPL-2.0-only
"""The device tree as the cases read it: xz/drivers.py's reader of a flattened tree (one reader
in this repository), and what the cases look up in it."""
import importlib.util
import struct
from pathlib import Path

_spec = importlib.util.spec_from_file_location("xz_drivers", Path(__file__).resolve().parents[3] / "drivers.py")
_drivers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_drivers)
nodes = _drivers.nodes
devices = _drivers.devices


def text(props, name):
    return props[name].rstrip(b"\0").decode() if name in props else None


def strings(props, name):
    return [s.decode() for s in props.get(name, b"").rstrip(b"\0").split(b"\0") if s]


def cells(props, name):
    raw = props.get(name, b"")
    return list(struct.unpack(f">{len(raw) // 4}I", raw))


def by_phandle(all_nodes):
    return {cells(p, "phandle")[0]: (path, p) for path, p in all_nodes if "phandle" in p}


def with_initrd(blob, start, end):
    """The flattened tree with the root image's place in /chosen, as a loader writes it there."""
    head = list(struct.unpack_from(">10I", blob))
    TOTAL, WORDS, NAMES, NAMES_LEN, WORDS_LEN = 1, 2, 3, 8, 9
    if head[NAMES] < head[WORDS] or head[NAMES] + head[NAMES_LEN] != len(blob):
        raise ValueError("the tree's names are not its last block")
    at = blob.index(b"\0\0\0\1chosen\0\0", head[WORDS]) + 12      # the node's first property
    first, second = b"linux,initrd-start\0", b"linux,initrd-end\0"
    added = struct.pack(">8I", 3, 4, head[NAMES_LEN], start, 3, 4, head[NAMES_LEN] + len(first), end)
    head[TOTAL] += len(added + first + second)
    head[NAMES] += len(added)
    head[NAMES_LEN] += len(first + second)
    head[WORDS_LEN] += len(added)
    return struct.pack(">10I", *head) + blob[40:at] + added + blob[at:] + first + second


def enabled(props):
    return props.get("status", b"okay\0").rstrip(b"\0") in (b"okay", b"ok")
