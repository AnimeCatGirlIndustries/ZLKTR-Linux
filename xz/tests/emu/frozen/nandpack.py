# SPDX-License-Identifier: GPL-3.0-only
"""Error-corrected data into and out of a NAND image file (nandimg.py), through the machine's
own BCH code (the emulator project's machine/bch.c, bch.h and apbh.h as its HEAD commits them,
copied into this check's cache): nandpack.c built for the host and run. `pack` puts data where a partition
starts, as the deck's drivers would have written it; `unpack` reads a range back as they
would read it, and says what the code had to correct.

    uv run --project xz xz/tests/emu/frozen/nandpack.py pack <image> <offset> <file>
    uv run --project xz xz/tests/emu/frozen/nandpack.py unpack <image> <offset> <bytes> <file>
"""
import os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import frozen, xzemu  # noqa: E402

TOOLS = str(frozen.CACHE / "nand-tools")
TOOL = os.path.join(TOOLS, "nandpack")
MODELS = ("bch.c", "bch.h", "apbh.h")


def build():
    """Compile the tool, once a process: the emulator project's models as its HEAD commits them
    and nandpack.c, copied into the cache and compiled there with relative names (the
    checkout's path may hold a space, which zig's cache dislikes)."""
    if _built:
        return TOOL
    src = os.path.join(TOOLS, "src")
    os.makedirs(src, exist_ok=True)
    for name in MODELS:
        text = subprocess.run(["git", "-C", str(xzemu.project()), "show", f"HEAD:machine/{name}"],
                              capture_output=True, check=True).stdout
        with open(os.path.join(src, name), "wb") as f:
            f.write(text)
    shutil.copyfile(os.path.join(HERE, "nandpack.c"), os.path.join(src, "nandpack.c"))
    subprocess.run(["zig", "cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-DXZ_HOST_TEST", "-I", ".",
                    "bch.c", "nandpack.c", "-o", "../nandpack"], cwd=src, check=True)
    _built.append(TOOL)
    return TOOL


_built = []


def _counts(text):
    words = text.split()
    return dict(zip(words[0::2], map(int, words[1::2])))


def pack(image, offset, data):
    """Write `data` (whole pages) error-corrected at data offset `offset`. Returns the
    counts: pages, and how many of them were blank and left unprogrammed."""
    r = subprocess.run([build(), "pack", image, str(offset)], input=data, capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode().strip())
    return _counts(r.stderr.decode())


def unpack(image, offset, length):
    """Read `length` data bytes at `offset` with error correction. Returns (data, counts);
    counts["uncorrectable-blocks"] says whether all of it could be trusted."""
    r = subprocess.run([build(), "unpack", image, str(offset), str(length)], capture_output=True)
    if r.returncode not in (0, 3):
        raise RuntimeError(r.stderr.decode().strip())
    return r.stdout, _counts(r.stderr.decode())


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 4 and a[0] == "pack":
        with open(a[3], "rb") as f:
            print(pack(a[1], int(a[2], 0), f.read()))
    elif len(a) == 5 and a[0] == "unpack":
        data, counts = unpack(a[1], int(a[2], 0), int(a[3], 0))
        with open(a[4], "wb") as f:
            f.write(data)
        print(counts)
    else:
        sys.exit(__doc__)
