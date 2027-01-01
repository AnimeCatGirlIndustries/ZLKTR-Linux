"""Whether the mixer's idle flag was down in a start, from the driver's first-transfers record: README.txt."""

import struct
import sys

HEADER = struct.Struct("<QIHBB")  # the record's: time in ns, sequence, length, what, a program's frame sent
REPLY = 56
IDLE = 1 << 3  # the reply's byte 0

path, label = sys.argv[1:]
record = open(path, "rb").read()
size = HEADER.size + REPLY
replies = []
for at in range(0, len(record) - size + 1, size):
    ns, _, _, _, sent = HEADER.unpack_from(record, at)
    replies.append((ns / 1e9, bool(record[at + HEADER.size] & IDLE), sent))

busy = [t for t, idle, _ in replies if not idle]
frame = next((t for t, _, sent in replies if sent), None)
when = f", from {busy[0]:.3f} to {busy[-1]:.3f} s" if busy else ""
print(f"{label}: first reply {replies[0][0]:.3f} s; not idle in {len(busy)} of {len(replies)} replies{when}; "
      f"first program frame {frame}")
