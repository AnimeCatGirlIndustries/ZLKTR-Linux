# SPDX-License-Identifier: GPL-3.0-only
"""What the sound path's far end saw: the records the emulator's model of the mixer DSP's two
links sends on the `sound` socket of the run directory while `/machine/sound`'s `capture` is true
(the emulator project's sound model; the format is its own and is read here, not defined here).

One record is 20 bytes, little-endian: u64 frame, u8 kind, u8 link, u16 flags, u32 left,
u32 right. `frame` is the far end's one clock, counted from the machine's start, the same for
both links and for the record input, so two links' records are in step by it. `link` is the
SSI: 0 deck 1's, 1 deck 2's; a frame of the record input carries the SSI whose receiver took
it, so records are told apart by kind and link together, never by link alone. With `capture`
set, the state comes first (a start, a receiver's start or a stopped clock that stands, with
the frame it has stood since), then everything as it happens.
"""
import struct
from collections import namedtuple

RECORD = struct.Struct("<QBBHII")
Record = namedtuple("Record", "frame kind link flags left right")

# kinds
SENT = 1            # a frame the SoC sent: its two 24-bit words as they left the FIFO
RECORD_INPUT = 2    # a frame the far end sent the SoC on the record input
TX_ON, TX_OFF = 3, 4
RX_ON, RX_OFF = 5, 6
CLOCK_STOPPED, CLOCK_BACK = 7, 8
DROPPED = 9         # the reader fell behind: `left` records were not sent
# flags of a frame: the FIFO had no word for that channel (SENT; the word reads 0) or no room
# for it (RECORD_INPUT)
LEFT_MISSING, RIGHT_MISSING = 1, 2


def signed24(word):
    """A 24-bit word as the sample it is."""
    word &= 0xFFFFFF
    return word - (1 << 24) if word & 0x800000 else word


class Capture:
    """The records of one capture, fed as bytes arrive."""

    def __init__(self):
        self.records = []
        self._rest = b""

    def feed(self, data):
        data = self._rest + data
        whole = len(data) - len(data) % RECORD.size
        self.records += [Record(*fields) for fields in RECORD.iter_unpack(data[:whole])]
        self._rest = data[whole:]

    def dropped(self):
        """Records the model could not hand over: a capture with any is not to be read as whole."""
        return sum(r.left for r in self.records if r.kind == DROPPED)

    def of(self, kind, link):
        return [r for r in self.records if r.kind == kind and r.link == link]

    def samples(self, link, kind=SENT):
        """The link's frames as two lists of samples, left and right, in the order sent."""
        frames = self.of(kind, link)
        return [signed24(r.left) for r in frames], [signed24(r.right) for r in frames]

    def missing(self, link, kind=SENT):
        """The frames at which the FIFO had no word (or no room) for either channel."""
        return [r.frame for r in self.of(kind, link) if r.flags & (LEFT_MISSING | RIGHT_MISSING)]

    def streams(self, link, on=TX_ON, off=TX_OFF):
        """Each stream of the link as (the frame its transmitter was enabled at, the frame it was
        disabled at or None while it still runs)."""
        found = []
        for r in self.records:
            if r.link != link:
                continue
            if r.kind == on:
                found.append((r.frame, None))
            elif r.kind == off and found and found[-1][1] is None:
                found[-1] = (found[-1][0], r.frame)
        return found

    def stopped(self, link):
        """The spans the link's clock stood for, as (stopped at, back at or None)."""
        return self.streams(link, CLOCK_STOPPED, CLOCK_BACK)

    def breaks(self, link, kind=SENT):
        """Where the link's frames are not one a frame of the clock, as (the last frame before,
        the next frame sent), leaving out the breaks a stream's end or a standing clock
        explains. A running stream sends every frame, so any break left is a fault."""
        ends = [end for _, end in self.streams(link) if end is not None]
        stands = [at for at, _ in self.stopped(link)]
        found = []
        frames = [r.frame for r in self.of(kind, link)]
        for before, after in zip(frames, frames[1:]):
            if after == before + 1:
                continue
            ended = any(before < end <= after for end in ends)
            stood = any(before <= at <= after for at in stands)
            if not ended and not stood:
                found.append((before, after))
        return found
