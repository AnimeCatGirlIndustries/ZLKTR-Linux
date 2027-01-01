"""Whether the mixer's idle flag was down in a start, from the driver's first-transfers record: README.txt."""

import sys
from pathlib import Path

from xzemu import pace

REPLY = 56  # the mixer's read length
IDLE = 1 << 3  # the reply's byte 0

path, label = sys.argv[1:]
blob = Path(path).read_bytes()
size = pace.HEADER.size + REPLY
went = [(r.t_ns / 1e9, bool(blob[r.number * size + pace.HEADER.size] & IDLE), r.sent)
        for r in pace.records(blob, REPLY) if r.went]
if not went:
    sys.exit(f"{label}: no transfer in the record")

busy = [t for t, idle, _ in went if not idle]
frame = next((f"{t:.3f} s" for t, _, sent in went if sent), "none")
when = f", from {busy[0]:.3f} to {busy[-1]:.3f} s" if busy else ""
print(f"{label}: first reply {went[0][0]:.3f} s; not idle in {len(busy)} of {len(went)} replies{when}; "
      f"first program frame {frame}")
