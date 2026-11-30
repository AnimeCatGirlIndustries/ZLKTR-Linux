#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""A USB stick for the emulator, as an image file, made and inspected on the host.

    uv run --project xz xz/tests/emu/frozen/stick.py make [<image>]   # xz/.cache/frozen/stick-flac-tags.img: the standard stick
    uv run --project xz xz/tests/emu/frozen/stick.py ls <image>       # its files and sizes
    uv run --project xz xz/tests/emu/frozen/stick.py fsck <image>     # check its file system; exit 0 when clean

The standard stick is what a stick is when it comes out of a pocket: an MS-DOS partition
table with one exFAT partition. It holds one file, `position.wav`: 16-bit stereo at
44.1 kHz, six minutes, in which every frame says where it is (left = the frame's index, low
16 bits; right = the high 16 bits), so a check can tell exactly which frames were read or
played; and two click tracks whose tags carry a beat grid as Serato writes one
(`click-120.wav`, `click-change.wav`); and `position.flac`, the position track's first
thirty seconds as a FLAC. The rest is free for what the deck writes.

Nothing here mounts the image on the host itself: the work is done in a privileged Linux
container, the image stick.Dockerfile here makes (xzii's rootfs build image, its stick tools
alone), which has the exFAT tools; no network is used once it is made. The emulator check attaches a copy
of the image to the machine's USB host port (lib.Machine.stick_attach).
"""
import array, base64, os, struct, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import frozen  # noqa: E402
# The name carries the stick's contents: a checkout's image of earlier contents is not
# taken for this one, and is made anew.
DEFAULT = str(frozen.CACHE / "stick-flac-tags.img")

SIZE_MIB = 128
PART_START = 1 << 20            # the partition starts at 1 MiB, as partitioning tools place it
WAV_NAME = "position.wav"
WAV_RATE = 44100
WAV_FRAMES = WAV_RATE * 360     # six minutes: larger than anything the program keeps resident
WAV_HEADER = 44
# Two tracks with a beat grid in their tags, as Serato writes one (an ID3 tag in a chunk
# after the audio, holding the object "Serato BeatGrid"): a click on every beat, so that
# what is heard and what the grid says can be compared. Thirty seconds each.
CLICK_NAME = "click-120.wav"            # 120 beats a minute from frame 0: a beat every 22,050 frames
CHANGE_NAME = "click-change.wav"        # 120 for sixteen beats, then 150: a beat every 17,640 frames
CLICK_FRAMES = WAV_RATE * 30
CHANGE_AT_BEAT = 16
CLICK_LENGTH = 220                      # frames a click lasts: 5 ms
# The position track's first thirty seconds again, as a FLAC: the same frames, each saying
# where it is, so what is played from it is checked as position.wav is.
FLAC_NAME = "position.flac"
FLAC_FRAMES = WAV_RATE * 30
FLAC_BLOCK = 4096
# Its tags, as Serato writes them into a FLAC's comments: a grid of 100 beats a minute from
# a quarter of a second in, and two hot cues.
FLAC_GRID = (0.25, 100.0)
FLAC_CUES = {0: 1000, 3: 12000}
FLAC_POINTS = len(FLAC_CUES)
# The steady click track's points, in its tag as Serato writes them ("Serato Markers2"):
# hot cues by index, in milliseconds, each on a beat; one loop of four beats.
CLICK_CUES = {0: 0, 1: 4000, 5: 16000}
CLICK_LOOP = (2, 8000, 10000)
CLICK_POINTS = len(CLICK_CUES) + 2      # the positions they define: each cue, the loop's two ends
# A slow stick, for cases that slow the reads (lib.Machine.stick_limit): 1 MiB a second, the
# most a full-speed USB link carries and about six times what one deck plays (16-bit stereo
# at 44.1 kHz is 172 KiB a second). What sticks really deliver through the deck's hub is to
# measure on the unit; this is a floor to design against, not a typical stick.
SLOW_READ_BPS = 1 << 20
# The stick tools' image (stick.Dockerfile here, from xzii's toolchain/rootfs.Dockerfile), which
# carries the exFAT tools: made once by `docker build` (the one fetch), then nothing is fetched
# when a stick is made or checked.
IMAGE = "xz-frozen-stick"
_made = []


def frame_bytes(index):
    """The four bytes of frame `index` in position.wav."""
    return struct.pack("<HH", index & 0xFFFF, (index >> 16) & 0xFFFF)


def write_wav(path):
    data = array.array("H")
    data.extend(v for i in range(WAV_FRAMES) for v in (i & 0xFFFF, i >> 16))
    if sys.byteorder != "little":
        data.byteswap()
    size = WAV_FRAMES * 4
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt " +
                struct.pack("<IHHIIHH", 16, 1, 2, WAV_RATE, WAV_RATE * 4, 4, 16) + b"data" + struct.pack("<I", size))
        data.tofile(f)
    return WAV_HEADER + size


def click_beats(name):
    """The frame of every beat in a click track."""
    if name == CLICK_NAME:
        return list(range(0, CLICK_FRAMES, 22050))
    first = [b * 22050 for b in range(CHANGE_AT_BEAT)]
    return first + list(range(CHANGE_AT_BEAT * 22050, CLICK_FRAMES, 17640))


def serato_grid(name):
    """The bytes of the track's "Serato BeatGrid" object: a version, the count of markers,
    the markers (seconds and beats until the next; the last, seconds and beats a minute),
    and one closing byte. Big endian."""
    if name == CLICK_NAME:
        markers = struct.pack(">ff", 0.0, 120.0)
        count = 1
    else:
        markers = struct.pack(">fI", 0.0, CHANGE_AT_BEAT) + struct.pack(">ff", CHANGE_AT_BEAT * 0.5, 150.0)
        count = 2
    return b"\x01\x00" + struct.pack(">I", count) + markers + b"\x00"


def serato_markers():
    """The bytes of the steady click track's "Serato Markers2" object: a version, then in
    base64 (lines of 72, no closing padding) a version and the entries, each a name, a
    length and a body; zeros after. A cue's body is a zero, its index, its position in
    milliseconds, a zero, a colour, two zeros and its name; a loop's a zero, its index,
    its start and end, four FF bytes, a colour, a zero, a lock and its name."""
    def entry(name, body):
        return name + b"\x00" + struct.pack(">I", len(body)) + body
    inner = b"\x01\x01" + entry(b"COLOR", b"\x00\xff\xff\xff")
    for index, ms in CLICK_CUES.items():
        inner += entry(b"CUE", struct.pack(">BBIB", 0, index, ms, 0) + b"\xcc\x88\x00\x00\x00" + b"beat\x00")
    index, start, end = CLICK_LOOP
    inner += entry(b"LOOP", struct.pack(">BBII", 0, index, start, end) + b"\xff\xff\xff\xff\x00\x27\xaa\xe1\x00\x00" + b"\x00")
    inner += entry(b"BPMLOCK", b"\x00") + b"\x00"
    text = base64.b64encode(inner).rstrip(b"=")
    lines = b"\n".join(text[i:i + 72] for i in range(0, len(text), 72))
    return (b"\x01\x01" + lines).ljust(470, b"\x00")


def id3_chunk(name):
    """A RIFF chunk holding an ID3v2.3 tag whose frames are the track's grid and, for the
    steady click track, its points."""
    def geob(description, data):
        body = b"\x00application/octet-stream\x00\x00" + description + b"\x00" + data
        return b"GEOB" + struct.pack(">I", len(body)) + b"\x00\x00" + body
    frame = geob(b"Serato BeatGrid", serato_grid(name))
    if name == CLICK_NAME:
        frame = geob(b"Serato Markers2", serato_markers()) + frame
    size = len(frame)
    tag = b"ID3\x03\x00\x00" + bytes([size >> 21 & 0x7F, size >> 14 & 0x7F, size >> 7 & 0x7F, size & 0x7F]) + frame
    return b"id3 " + struct.pack("<I", len(tag)) + tag + (b"\x00" if len(tag) % 2 else b"")


def write_click(path, name):
    """A click track: silence with a short full-scale burst at every beat, and its grid."""
    data = array.array("h", bytes(CLICK_FRAMES * 4))
    for beat in click_beats(name):
        for i in range(beat, min(beat + CLICK_LENGTH, CLICK_FRAMES)):
            v = 24000 if (i - beat) % 44 < 22 else -24000      # a 1 kHz square
            data[2 * i] = data[2 * i + 1] = v
    if sys.byteorder != "little":
        data.byteswap()
    size = CLICK_FRAMES * 4
    tag = id3_chunk(name)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + size + len(tag)) + b"WAVEfmt " +
                struct.pack("<IHHIIHH", 16, 1, 2, WAV_RATE, WAV_RATE * 4, 4, 16) + b"data" + struct.pack("<I", size))
        data.tofile(f)
        f.write(tag)


def _crc8(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


_CRC16 = []
for _i in range(256):
    _c = _i << 8
    for _ in range(8):
        _c = ((_c << 1) ^ 0x8005) & 0xFFFF if _c & 0x8000 else (_c << 1) & 0xFFFF
    _CRC16.append(_c)


def _crc16(data):
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC16[(crc >> 8) ^ b]
    return crc


def _utf8_number(n):
    """A frame's number as FLAC writes it: the way UTF-8 writes a character, to 36 bits."""
    if n < 0x80:
        return bytes([n])
    more = next(k for k in range(1, 7) if n < 1 << (5 * k + 6))
    lead = (0xFF << (7 - more)) & 0xFF
    return bytes([lead | (n >> (6 * more))] + [0x80 | ((n >> (6 * k)) & 0x3F) for k in range(more - 1, -1, -1)])


def _flac_comments():
    """The FLAC's comment block: a vendor's name, a count, then each comment as a length
    and KEY=value, lengths little endian. Serato's objects are values in base64 (lines of
    72), each the type, an empty file name and the object's name, zero-ended, then the
    object as an ID3 tag would hold it."""
    def serato(key, name, data):
        text = base64.b64encode(b"application/octet-stream\x00\x00" + name + b"\x00" + data).rstrip(b"=")
        return key + b"=" + b"\n".join(text[i:i + 72] for i in range(0, len(text), 72))

    def entry(name, body):
        return name + b"\x00" + struct.pack(">I", len(body)) + body
    grid = b"\x01\x00" + struct.pack(">I", 1) + struct.pack(">ff", *FLAC_GRID) + b"\x00"
    inner = b"\x01\x01"
    for index, ms in FLAC_CUES.items():
        inner += entry(b"CUE", struct.pack(">BBIB", 0, index, ms, 0) + b"\xcc\x00\x00\x00\x00" + b"\x00")
    inner += b"\x00"
    inner_text = base64.b64encode(inner).rstrip(b"=")
    markers = b"\x01\x01" + b"\n".join(inner_text[i:i + 72] for i in range(0, len(inner_text), 72))
    comments = [b"TITLE=position", serato(b"SERATO_BEATGRID", b"Serato BeatGrid", grid),
                serato(b"SERATO_MARKERS_V2", b"Serato Markers2", markers.ljust(470, b"\x00"))]
    vendor = b"xzii stick.py"
    out = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments))
    for c in comments:
        out += struct.pack("<I", len(c)) + c
    return out


def write_flac(path):
    """The position track as a FLAC, by the plainest means the format has: frames of one
    size, each channel's samples written as they are (a "verbatim" subframe). No encoder
    is needed to make it and any decoder reads it: a stream header, then frames, each a
    header with its own check, the two channels, and a check of the whole frame."""
    total = FLAC_FRAMES
    info = struct.pack(">HH", FLAC_BLOCK, FLAC_BLOCK) + b"\x00" * 6
    info += ((WAV_RATE << 44) | (1 << 41) | (15 << 36) | total).to_bytes(8, "big") + b"\x00" * 16
    comments = _flac_comments()
    with open(path, "wb") as f:
        f.write(b"fLaC" + bytes([0x00, 0, 0, len(info)]) + info)
        f.write(bytes([0x84]) + len(comments).to_bytes(3, "big") + comments)
        for number, first in enumerate(range(0, total, FLAC_BLOCK)):
            n = min(FLAC_BLOCK, total - first)
            # sync and a fixed block size; the block's size (4,096, or its own sixteen bits
            # for the last, short one) and 44,100 Hz; two channels as they are, 16 bits
            head = bytes([0xFF, 0xF8, 0xC9 if n == FLAC_BLOCK else 0x79, 0x18]) + _utf8_number(number)
            if n != FLAC_BLOCK:
                head += struct.pack(">H", n - 1)
            head += bytes([_crc8(head)])
            left = array.array("H", ((first + i) & 0xFFFF for i in range(n)))
            right = array.array("H", ((first + i) >> 16 for i in range(n)))
            if sys.byteorder == "little":
                left.byteswap()
                right.byteswap()
            body = head + b"\x02" + left.tobytes() + b"\x02" + right.tobytes()
            f.write(body + struct.pack(">H", _crc16(body)))


def _container(directory, script):
    """Run a shell script in a privileged container with `directory` at /e."""
    return _run(directory, script, text=True)


def _image():
    """Make the tools image from stick.Dockerfile, once a process (docker's cache makes it at
    once after the first time)."""
    if not _made:
        r = subprocess.run(["docker", "build", "-q", "-t", IMAGE, "-f", os.path.join(HERE, "stick.Dockerfile"), HERE],
                           capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"the Docker image {IMAGE} did not build: {r.stderr.strip()[-300:]}")
        _made.append(IMAGE)


def _run(directory, script, **kwargs):
    """Run `script` in the tools image and return the finished process. A missing image, or
    no Docker, ends the program with what to do about it."""
    _image()
    r = subprocess.run(_docker(directory) + [script], capture_output=True, **kwargs)
    err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode(errors="replace")
    if r.returncode == 125 and ("No such image" in err or "not found" in err or "Cannot connect" in err or "daemon" in err):
        raise SystemExit(f"the Docker image {IMAGE} is missing (or Docker is not running) ({err.strip().splitlines()[-1]})")
    return r


def _docker(directory):
    """The command that runs a shell script in the tools image, privileged (it attaches the
    image file as a loop device), with `directory` at /e. The image is never pulled: it is
    the one _image makes. Whether it is there is learnt from the run
    itself, not asked first: `docker image inspect` by name has been seen to answer "No such
    image" for an image that is listed and runs (Docker 29.2.0, 2026-11-14), after this
    tool's own earlier containers and until the image was next run or inspected by id."""
    return ["docker", "run", "--rm", "--pull", "never", "--privileged", "--network", "none", "-v", f"{directory}:/e", IMAGE, "sh", "-c"]


def make(image=DEFAULT):
    """Make the standard stick at `image`."""
    directory, name = os.path.split(os.path.abspath(image))
    os.makedirs(directory, exist_ok=True)
    wav = os.path.join(directory, WAV_NAME)
    write_wav(wav)
    for click in (CLICK_NAME, CHANGE_NAME):
        write_click(os.path.join(directory, click), click)
    write_flac(os.path.join(directory, FLAC_NAME))
    r = _container(directory, f"""set -e
dd if=/dev/zero of=/e/{name} bs=1M count={SIZE_MIB} status=none
printf 'label: dos\\nstart={PART_START // 512}, type=7\\n' | sfdisk --quiet /e/{name}
dev=$(losetup -f) && losetup -o {PART_START} $dev /e/{name}
mkfs.exfat -L DECKSTICK $dev >/dev/null
mkdir /m && mount -t exfat $dev /m
cp /e/{WAV_NAME} /e/{CLICK_NAME} /e/{CHANGE_NAME} /e/{FLAC_NAME} /m/ && sync
umount /m && losetup -d $dev""")
    for made in (WAV_NAME, CLICK_NAME, CHANGE_NAME, FLAC_NAME):
        os.remove(os.path.join(directory, made))
    if r.returncode != 0:
        raise SystemExit(f"could not make {image}: {r.stderr.strip() or r.stdout.strip()}")
    return image


def make_fat(image):
    """A stick the deck refuses: the standard layout with a FAT volume and nothing on it."""
    directory, name = os.path.split(os.path.abspath(image))
    os.makedirs(directory, exist_ok=True)
    r = _container(directory, f"""set -e
dd if=/dev/zero of=/e/{name} bs=1M count={SIZE_MIB} status=none
printf 'label: dos\\nstart={PART_START // 512}, type=c\\n' | sfdisk --quiet /e/{name}
dev=$(losetup -f) && losetup -o {PART_START} $dev /e/{name}
mkfs.vfat -n DECKSTICK $dev >/dev/null
losetup -d $dev""")
    if r.returncode != 0:
        raise SystemExit(f"could not make {image}: {r.stderr.strip() or r.stdout.strip()}")
    return image


def fsck(image, repair=False):
    """(clean, what the checker said). With `repair`, it fixes what it can first."""
    directory, name = os.path.split(os.path.abspath(image))
    r = _container(directory, f"""dev=$(losetup -f) && losetup -o {PART_START} $dev /e/{name}
fsck.exfat {'-y' if repair else '-n'} $dev; rc=$?; losetup -d $dev; exit $rc""")
    text = " ".join((r.stdout + r.stderr).split())
    return r.returncode == 0, text


def ls(image):
    """{name: size} for the files in the stick's top directory."""
    directory, name = os.path.split(os.path.abspath(image))
    r = _container(directory, f"""set -e
mkdir /m && mount -t exfat -o ro,loop,offset={PART_START} /e/{name} /m
for f in /m/*; do [ -f "$f" ] && echo "$(stat -c %s "$f") ${{f#/m/}}"; done; umount /m""")
    if r.returncode != 0:
        raise RuntimeError(f"cannot read {image}: {r.stderr.strip()}")
    return {l.split(None, 1)[1]: int(l.split()[0]) for l in r.stdout.splitlines() if " " in l}


def read(image, filename):
    """The bytes of one file on the stick."""
    directory, name = os.path.split(os.path.abspath(image))
    r = _run(directory, f"mkdir /m && mount -t exfat -o ro,loop,offset={PART_START} /e/{name} /m && cat '/m/{filename}'")
    if r.returncode != 0:
        raise RuntimeError(f"cannot read {filename} from {image}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def main():
    args = sys.argv[1:]
    if len(args) >= 1 and args[0] == "make" and len(args) <= 2:
        print(make(args[1] if len(args) > 1 else DEFAULT))
        return 0
    if len(args) == 2 and args[0] == "ls":
        for name, size in sorted(ls(args[1]).items()):
            print(f"{size:>12} {name}")
        return 0
    if len(args) == 2 and args[0] == "fsck":
        clean, text = fsck(args[1])
        print(text)
        return 0 if clean else 1
    print("usage:\n  stick.py make [<image>]\n  stick.py ls <image>\n  stick.py fsck <image>")
    return 2


if __name__ == "__main__":
    sys.exit(main())
