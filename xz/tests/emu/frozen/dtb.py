# SPDX-License-Identifier: GPL-3.0-only
"""Read a flattened device tree: the nodes and their properties. The trees are the kernel
project's outputs; this reads the file."""
import struct


def nodes(dtb):
    """Every node of a flattened tree as (path, {property: bytes})."""
    magic, _, off_struct, off_strings = struct.unpack(">4I", dtb[:16])
    if magic != 0xD00DFEED:
        raise ValueError("not a device tree blob")
    pos, path, props, out = off_struct, [], [], []
    while True:
        (tag,) = struct.unpack(">I", dtb[pos:pos + 4])
        pos += 4
        if tag == 1:        # begin node
            end = dtb.index(b"\0", pos)
            path.append(dtb[pos:end].decode())
            props.append({})
            pos = (end + 4) & ~3
        elif tag == 2:      # end node
            out.append(("/".join(path) or "/", props.pop()))
            path.pop()
        elif tag == 3:      # property
            length, name = struct.unpack(">2I", dtb[pos:pos + 8])
            end = dtb.index(b"\0", off_strings + name)
            props[-1][dtb[off_strings + name:end].decode()] = dtb[pos + 8:pos + 8 + length]
            pos = (pos + 8 + length + 3) & ~3
        elif tag == 9:      # end
            return out
        elif tag != 4:      # nop
            raise ValueError(f"unexpected tag {tag} in the tree")
