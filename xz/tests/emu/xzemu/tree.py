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


def enabled(props):
    return props.get("status", b"okay\0").rstrip(b"\0") in (b"okay", b"ok")
