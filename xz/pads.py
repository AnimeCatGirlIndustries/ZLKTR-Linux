#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Translate a pad table from the stock 3.0.101 board header into mainline pinctrl entries.

The stock kernel has no device tree: the pin multiplexing is an array of MX6Q_PAD_* macros
in board-mx6q_sabresd.h. This resolves each macro to its register offsets, mux mode, input
select and pad control value from the stock iomux-mx6q.h, finds the mainline macro with the
same numbers in imx6q-pinfunc.h (matching on numbers, never on names), and prints
`MX6QDL_PAD_... 0x<config>` lines grouped under the stock comments. A pad the stock table
leaves at NO_PAD_CTRL comes out as 0x80000000, mainline's "do not touch the pad register":
a place to fill with the running unit's value, since the deck's tree states every pad.

    uv run kernel/dts/pads.py <linux-3.0.101> <mainline linux> [array]
    uv run kernel/dts/pads.py <linux-3.0.101> <mainline linux> --check file.dts

The array defaults to mx6q_xdj_pads_rev8 (the XDJ-XZ). With --check, every pad of the stock
table has to appear in the .dts with the same macro. Where the stock table gives a value the
tree's has to equal it, unless the pad is listed in FROM_UNIT. Where the stock table gives
none the tree has to state one (never 0x80000000) and keep the forced-input bit as the stock
table has it; those values are the unit's, held against its registers by
unit_capture/registers/compare_dts.py. The exit status says whether all of that holds.
"""
import re, sys

# Pads where the running unit's register is not what the stock table says, and the tree
# follows the unit: docs/components/kernel/notes/board-values.md#pads-and-gpio.
# By stock array.
FROM_UNIT = {
    "mx6q_xdj_pads_rev8": {
        "MX6QDL_PAD_GPIO_3__I2C3_SCL": 0x4001F8B1,
        "MX6QDL_PAD_GPIO_6__I2C3_SDA": 0x4001F8B1,
    },
}


# In a tree's pin entry: "leave the pad register alone", and the forced input path.
NO_PAD_TREE = 0x80000000
SION = 0x40000000


def read(path):
    return open(path, errors="replace").read().replace("\\\n", " ")

def defines(text):
    """name -> body for object-like macros, first definition wins (the i.MX6 branch comes first)."""
    out = {}
    for m in re.finditer(r"^#define\s+(\w+)\s+(.+)$", text, re.M):
        out.setdefault(m.group(1), m.group(2).strip())
    return out

def evaluate(expr, macros, depth=0):
    if depth > 20:
        raise ValueError(expr)
    expr = re.sub(r"\(iomux_v3_cfg_t\)", "", expr)
    def sub(m):
        name = m.group(0)
        if name in macros:
            return "(" + str(evaluate(macros[name], macros, depth + 1)) + ")"
        raise KeyError(name)
    return eval(re.sub(r"\b[A-Za-z_]\w*\b", sub, expr), {"__builtins__": {}})

def stock_array(header, name):
    """(comment, macro) for each entry of the array, honouring #if 0 and the touch options."""
    body = re.search(r"%s\[\][^{]*\{(.*?)^\};" % re.escape(name), header, re.S | re.M).group(1)
    on = {"CONFIG_PDJ_AK4187_TS"}
    stack, comment, out = [], "", []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("#if"):
            stack.append(any(o in s for o in on) and not s.startswith("#if 0"))
        elif s.startswith("#endif"):
            stack.pop()
        elif all(stack):
            m = re.match(r"/\*\s*(.*?)\s*\*/$", s)
            if m:
                comment = m.group(1)
            m = re.match(r"(MX6Q_PAD_\w+),\s*(?:/\*\s*(.*?)\s*\*/)?", s)
            if m:
                out.append((comment, m.group(2) or "", m.group(1)))
    return out

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    check = sys.argv[sys.argv.index("--check") + 1] if "--check" in sys.argv else None
    if check:
        args.remove(check)
    stock, mainline = args[0], args[1]
    array = args[2] if len(args) > 2 else "mx6q_xdj_pads_rev8"
    inc = stock + "/arch/arm/plat-mxc/include/mach/"
    v3 = defines(read(inc + "iomux-v3.h"))
    mx6 = defines(read(inc + "iomux-mx6q.h"))
    macros = {k: v for k, v in v3.items() if k.startswith(("PAD_CTL_", "NO_PAD_", "IOMUX_CONFIG_"))}
    macros.update({k: v for k, v in mx6.items() if "PAD_CTRL" in k or k in ("MX6Q_HIGH_DRV", "MX6Q_DISP_PAD_CLT")})
    NO_PAD = evaluate("NO_PAD_CTRL", macros)

    # mainline: (mux_reg, conf_reg, input_reg, mux_mode, input_val) -> name
    by_numbers = {}
    for m in re.finditer(r"^#define\s+(MX6QDL_PAD_\w+)\s+((?:0x[0-9a-fA-F]+\s*){5})$",
                         read(mainline + "/arch/arm/boot/dts/nxp/imx/imx6q-pinfunc.h"), re.M):
        by_numbers.setdefault(tuple(int(x, 16) for x in m.group(2).split()), m.group(1))

    rows, failed = [], 0
    for group, note, name in stock_array(read(stock + "/arch/arm/mach-mx6/board-mx6q_sabresd.h"), array):
        m = re.match(r"\(\s*(_MX6Q_PAD_\w+)\s*\|\s*MUX_PAD_CTRL\((.+)\)\s*\)$", mx6[name])
        base, ctrl = m.group(1), evaluate(m.group(2), macros)
        pad_ofs, mux_ofs, mode, sel_ofs, sel_in, _ = [
            evaluate(x, macros) for x in re.match(r"IOMUX_PAD\((.+)\)$", mx6[base]).group(1).split(",")]
        sion = SION if mode & 0x10 else 0
        key = (mux_ofs, pad_ofs, sel_ofs, mode & 0xF, sel_in)
        ml = by_numbers.get(key)
        if ml is None:
            print(f"/* NO MAINLINE MATCH: {name} {key} */"); failed += 1; continue
        value = (NO_PAD_TREE if ctrl & NO_PAD else ctrl) | sion
        rows.append((group, note, ml, value))

    if check:
        dts = read(check)
        have = {m.group(1): int(m.group(2), 16) for m in re.finditer(r"(MX6QDL_PAD_\w+)\s+(0x[0-9a-fA-F]+)", dts)}
        unit = dict(FROM_UNIT.get(array, {}))
        from_unit = len(unit)
        stated = 0
        for group, note, ml, value in rows:
            where = f"({group} {note})"
            if ml not in have:
                print(f"{ml}: missing from the tree   {where}"); failed += 1
            elif ml in unit:
                if have[ml] != unit[ml]:
                    print(f"{ml}: unit {unit[ml]:#x}, tree {have[ml]:#x}   {where}"); failed += 1
            elif value & NO_PAD_TREE:
                stated += 1
                if have[ml] & NO_PAD_TREE:
                    print(f"{ml}: the tree states no pad value   {where}"); failed += 1
                elif (have[ml] ^ value) & SION:
                    print(f"{ml}: forced input {'on' if value & SION else 'off'} in the stock table, tree {have[ml]:#x}   {where}"); failed += 1
            elif have[ml] != value:
                print(f"{ml}: stock {value:#x}, tree {have[ml]:#x}   {where}"); failed += 1
            unit.pop(ml, None)
        for ml in unit:
            print(f"{ml}: listed in FROM_UNIT and not in the stock table"); failed += 1
        for ml in sorted(set(have) - {r[2] for r in rows}):
            if have[ml] & NO_PAD_TREE:
                print(f"{ml}: not in the stock table, and the tree states no pad value"); failed += 1
        print(f"{len(rows)} stock pads: {len(rows) - stated - from_unit} equal to the stock table's value, "
              f"{stated} where the stock table gives none and the tree states the unit's, "
              f"{from_unit} taken from the unit's registers instead; {failed} differ")
    else:
        last = None
        for group, note, ml, value in rows:
            if group != last:
                print(f"\n\t/* {group} */"); last = group
            print(f"\t{ml:<44}{value:#x}" + (f"\t/* {note} */" if note else ""))
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
