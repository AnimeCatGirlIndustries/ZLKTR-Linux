# SPDX-License-Identifier: GPL-2.0-only
"""The spacing of a link's transfers, from the driver's record of its first transfers.

The record (`/sys/kernel/debug/mculink/<label>.first`, the mculink spec) holds, for each of the
first 16,384 transfers after a binding, when it ended. This reads one and says how far apart
the transfers were, for the pacing run (the emulator's cases read the record themselves, in
cases/links.py).

    python -m xzemu.pace FILE READ_LENGTH [LIMIT_US]

LIMIT_US is 2,900 when not given, one audio block of the deck's program: the bound for a jog
link. The mixer has no such bound; give its own.

Exit 0: no spacing at or over the limit. 1: one or more. 2: the record cannot be read so (the
arguments, the file, a read length that is not the record's, no transfer with a program's
frame).
"""
import struct
import sys
from dataclasses import dataclass

HEADER = struct.Struct("<QIHBB")
BLOCK_US = 2900  # one audio block of the deck's program: the spacing no jog link may reach
KEPT = 16384  # the transfers the driver keeps after a binding (dev.c): a record this long is full


class Unreadable(ValueError):
    """The bytes are not a first-transfers record of this read length."""


@dataclass(frozen=True)
class Record:
    t_ns: int
    number: int
    length: int
    went: bool
    sent: bool  # what was sent was not all zeros: a program's frame


@dataclass(frozen=True)
class Spacing:
    transfers: int
    a_second: float
    median_us: float
    p99_us: float
    longest_us: float
    over: int  # spacings at or over the limit


def records(blob, read_length):
    """Every whole record of the blob, in order; a cut one at the end is left out. Each record
    says its reply's length: one that says another is a record of another kind of link."""
    size = HEADER.size + read_length
    recs = [Record(t, n, length, bool(went), bool(sent))
            for t, n, length, went, sent in (HEADER.unpack_from(blob, i) for i in range(0, len(blob) - size + 1, size))]
    for at, r in enumerate(recs):
        if r.length != read_length or r.number != at:
            raise Unreadable(f"record {at} says number {r.number} and a reply of {r.length} bytes: not a record read {read_length} bytes at a time")
    return recs


def with_program(recs):
    """The transfers from a program's first frame on, those that went: what came before is the
    link's start, not its running."""
    for i, r in enumerate(recs):
        if r.sent:
            return [r for r in recs[i:] if r.went]
    return []


def spacing(recs, limit_us=BLOCK_US):
    """How far apart the transfers ended, or None for fewer than two."""
    if len(recs) < 2:
        return None
    gaps = sorted((b.t_ns - a.t_ns) / 1000 for a, b in zip(recs, recs[1:], strict=False))
    span_s = (recs[-1].t_ns - recs[0].t_ns) / 1e9

    def at(share):
        return gaps[min(len(gaps) - 1, int(share * len(gaps)))]

    return Spacing(len(recs), len(gaps) / span_s if span_s else 0.0, at(0.5), at(0.99), gaps[-1],
                   sum(g >= limit_us for g in gaps))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    usage = __doc__.split("\n\n")[2].strip()
    try:
        if len(argv) not in (2, 3):
            raise ValueError("two or three arguments")
        read_length = int(argv[1])
        limit = int(argv[2]) if len(argv) == 3 else BLOCK_US
        if read_length <= 0 or limit <= 0:
            raise ValueError("a length and a limit are above zero")
    except ValueError as error:
        print(f"{usage}  ({error})", file=sys.stderr)
        return 2
    try:
        with open(argv[0], "rb") as f:
            recs = records(f.read(), read_length)
    except (OSError, Unreadable) as error:
        print(f"{argv[0]}: {error}", file=sys.stderr)
        return 2
    s = spacing(with_program(recs), limit)
    if s is None:
        print(f"{argv[0]}: {len(recs)} records, fewer than two transfers with a program's frame", file=sys.stderr)
        return 2
    full = " record-full" if len(recs) >= KEPT else ""
    print(f"transfers {s.transfers} a-second {s.a_second:.1f} median-us {s.median_us:.0f} "
          f"p99-us {s.p99_us:.0f} longest-us {s.longest_us:.0f} at-or-over-{limit}-us {s.over}{full}")
    return 0 if s.over == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
