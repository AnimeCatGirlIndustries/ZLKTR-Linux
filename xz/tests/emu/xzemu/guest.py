# SPDX-License-Identifier: GPL-2.0-only
"""The test root: a gzipped newc initramfs of BusyBox, our one test program (guest/xzt.zig)
and its init (guest/init), built here from pinned sources and cached by the hash of what it is
made of. Nothing in it comes from another project's root, and it needs no login: the command
agent on port 22 runs what the cases send.

BusyBox: Alpine's `busybox-static` for armv7, a static PIE of BusyBox 1.38.0 built with musl,
fetched by URL and checked against the SHA-256 below before anything of it is used. Chosen
because it is a published binary of a stated version, reproducible to fetch, with the applets
the cases use (mount, ifconfig, route, nanddump, nandwrite, od, base64, dd, poweroff) and no
build of our own to keep. A new revision is a new pin here (URL and SHA-256 together)."""
import gzip
import hashlib
import http.client
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

from xzk import store

HERE = Path(__file__).resolve().parent
GUEST = HERE.parent / "guest"
BUSYBOX_URL = "https://dl-cdn.alpinelinux.org/alpine/v3.25/main/armv7/busybox-static-1.38.0-r9.apk"
BUSYBOX_SHA256 = "eac9ecaa2bf62b2a07bf36c17aa1f0a47982ff7526e8d228df7f5fbb3dc015f0"
BUSYBOX_MEMBER = "bin/busybox.static"
ZIG = Path(os.environ.get("ZIG", Path.home() / ".local" / "bin" / "zig"))
ZIG_FLAGS = ["-lc", "-target", "arm-linux-musleabihf", "-mcpu=cortex_a9", "-OReleaseSafe", "-fstrip"]
# bump when the way the root is put together changes, so the cache key follows it
LAYOUT = "1"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def busybox(cache):
    """The pinned BusyBox binary, fetched once into the cache and checked every time."""
    apk = cache / "downloads" / f"{BUSYBOX_SHA256}.apk"
    if not apk.exists():
        kept = store.build_directory() / "apk" / apk.name
        apk.parent.mkdir(parents=True, exist_ok=True)
        # the build store's copy, by its hash, before the address: the mirror keeps only a
        # package's newest revision. A copy there that is not the pinned one is said and the
        # address tried; nothing but the pinned bytes is ever used.
        data, wrong = None, ""
        try:
            data = kept.read_bytes()
        except FileNotFoundError:
            wrong = f"no copy at {kept}"
        except OSError as e:
            wrong = f"{kept}: {e}"
            print(f"xzemu: {wrong}; fetching {BUSYBOX_URL}", file=sys.stderr, flush=True)
        if data is not None and sha256(data) != BUSYBOX_SHA256:
            wrong = f"{kept}: SHA-256 {sha256(data)}, not the pinned one"
            print(f"xzemu: {wrong}; fetching {BUSYBOX_URL}", file=sys.stderr, flush=True)
            data = None
        if data is None:
            try:
                with urllib.request.urlopen(BUSYBOX_URL, timeout=60) as r:
                    data = r.read()
            except (OSError, http.client.HTTPException) as e:
                raise RuntimeError(f"{BUSYBOX_URL}: {e}; and {wrong} (pinned SHA-256 {BUSYBOX_SHA256})") from e
            if sha256(data) != BUSYBOX_SHA256:
                raise RuntimeError(f"{BUSYBOX_URL}: SHA-256 {sha256(data)}, pinned {BUSYBOX_SHA256}; and {wrong}")
        apk.write_bytes(data)
    data = apk.read_bytes()
    if sha256(data) != BUSYBOX_SHA256:
        raise RuntimeError(f"{apk}: SHA-256 {sha256(data)}, pinned {BUSYBOX_SHA256}")
    # an apk is gzipped tar streams one after another; read as one, members in order
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data)), ignore_zeros=True) as t:
        return t.extractfile(BUSYBOX_MEMBER).read()


def zig_version():
    return subprocess.run([str(ZIG), "version"], capture_output=True, text=True, check=True).stdout.strip()


def build_xzt(cache, key):
    out = cache / "build" / key / "xzt"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(ZIG), "build-exe", str(GUEST / "xzt.zig"), *ZIG_FLAGS,
                        "--cache-dir", str(cache / "zig"), f"-femit-bin={out}"], check=True)
    return out.read_bytes()


class Cpio:
    """A newc archive, written in order."""

    def __init__(self):
        self.buf = io.BytesIO()
        self.ino = 1

    def add(self, name, mode, data=b"", rdev=(0, 0)):
        name = name.encode() + b"\0"
        fields = [self.ino, mode, 0, 0, 1, 0, len(data), 0, 0, rdev[0], rdev[1], len(name), 0]
        self.ino += 1
        self.buf.write(b"070701" + b"".join(b"%08x" % f for f in fields) + name)
        self.buf.write(b"\0" * (-(110 + len(name)) % 4))
        self.buf.write(data)
        self.buf.write(b"\0" * (-len(data) % 4))

    def dir(self, name):
        self.add(name, stat.S_IFDIR | 0o755)

    def file(self, name, data, mode=0o755):
        self.add(name, stat.S_IFREG | mode, data)

    def link(self, name, target):
        self.add(name, stat.S_IFLNK | 0o777, target.encode())

    def char(self, name, major, minor):
        self.add(name, stat.S_IFCHR | 0o600, rdev=(major, minor))

    def bytes(self):
        self.add("TRAILER!!!", 0)
        return self.buf.getvalue()


def initramfs(cache):
    """The test root's path, built if its inputs' hash has none in the cache, and a line saying
    what it is."""
    cache = Path(cache)
    init = (GUEST / "init").read_bytes()
    source = (GUEST / "xzt.zig").read_bytes()
    zig = zig_version()
    key = sha256("\n".join([LAYOUT, BUSYBOX_SHA256, sha256(init), sha256(source), zig, " ".join(ZIG_FLAGS)]).encode())[:16]
    path = cache / f"initramfs-{key}.cpio.gz"
    if not path.exists():
        bb = busybox(cache)
        xzt = build_xzt(cache, key)
        c = Cpio()
        for d in ("bin", "dev", "proc", "sys", "tmp", "run", "mnt", "sbin", "usr", "usr/bin", "usr/sbin"):
            c.dir(d)
        c.char("dev/console", 5, 1)
        c.file("init", init)
        c.file("bin/busybox", bb)
        c.link("bin/sh", "busybox")
        c.file("bin/xzt", xzt)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            f.write(gzip.compress(c.bytes(), mtime=0))
        shutil.move(tmp, path)
    return path, f"test root {path.name} (BusyBox {BUSYBOX_SHA256[:12]}, xzt and init {key}, zig {zig})"
