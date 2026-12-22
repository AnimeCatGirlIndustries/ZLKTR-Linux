# The written side of a node: the driver's counter and check, and a mapped ring

A change to the node's contract with the deck's program, agreed with the archived deck project's Mixer and
Audio/Deck positions while the archived deck project was the deck's, and asked for by the owner (2026-11-19).
Built (2026-12-06) without the ring: the counter and the check are the driver's, as "The
contract" below has them (`mculink.tx-fields`); the link's counts are the node's `stats`
attribute on every variant, and its counter its `counter` attribute (the
[spec](../spec/README.md), the node's attributes). The mapped ring is not built: the owner chose
(2026-12-06) that the program "is just writing and reading from io_uring and not actually
managing the device". An io_uring write to the non-blocking node is retried by io_uring when the
node polls writable, so the program queues its writes and needs no pacing of its own, and
nothing it does waits in a system call. The rows below about the ring, its header page and its
indexes are the design that was set aside. Agreed with zlktr-xz (its integration session and
its links line, 2026-12-06): its program stops stamping both and writes content only, landing
after the key that stamps them.

## Why

Only the driver sees a transfer happen: a gated microcontroller is clocked when its ready line
says so. Stock's wire shows a counter in the mixer's and the jogs' written frames that steps on
nearly every transfer, and stock never goes on repeating one frame. A program cannot promise a
write for every transfer, and today a blocking `write` waits for the frame before it to go out,
behind a line the microcontroller controls, for up to the 500 ms after which the device is not
answering. A real-time thread must never wait there.

Whether any microcontroller needs the counter to move is not known: under our program no reply
has been recorded yet. This puts on the wire what stock puts there; it is not a known fix for
anything.

## What stock's wire shows

From both traced starts (2026-11-16, 2026-11-17; about 111,000 transfers a gated link each),
bytes in the driver's order; the record is the archived deck project's
`docs/components/bench/reference/stock-start-links.json`, made by its
`unit_capture/bus_trace/analyze.py`.

| Fact | Mixer (96 bytes) | Jog (148) | Power (116), panel (20) |
|---|---|---|---|
| Counter | bytes 8-9, 16 bits, high byte first; 1 on the first whole frame; wraps to 0 | bytes 78-79, the same | none |
| Its step per transfer | +1 on 99.8%; 0 (the whole frame again) on 192 and 234 transfers, once twice running; never 2 | +1 on 99.5%; 0 on about 600; +2 once a trace | |
| Check | CRC-16/X-25 over bytes 0-91, at 92-93 high byte first, 94-95 zero | over 0-143, at 144-145, 146-147 zero | the same form: over 0-111 at 112-113; over 0-15 at 16-17 |
| What else moves with no change of content | nothing | nothing (bytes 10-11 are the record's own sequence: content) | nothing |
| Content | state: setting bits; only the latest matters | a stream: records held about ten frames each, and numbered fragments (up to 310) each needed once, in order | state |
| Before the application sets a link up | 0 or 2 all-zero transfers | the same | 17 to 19 |

Stock's counter is its application's: it counts frames written, and the stock driver sends its
cached frame again when none was written (the repeats) or misses one written twice between two
transfers (the +2). When stock's application stops, the counter stands still.

The mixer's start mark (byte 33 = 0x10 on the first 31 frames of one start and 46 of the
other) ends on no count, time or reply state: it is the application's own content, and stays
the program's. The driver has no start sequence.

## The contract

| Piece | Rule |
|---|---|
| A frame | still exactly the write length (116, 20, 96, 148). The driver overwrites the counter bytes (mixer, jog) and the last four (check, two zeros) of every frame it sends; the program leaves them zero. Everything else is content and is sent as given |
| The counter | 1 on the first frame of content after binding; +1 on every transfer that carries content while a producer holds the node; wraps to 0. When the producer lets go (its mapping and its last open for writing are gone) the last frame is sent again exactly as last sent, counter and check standing, until a producer comes back, when the count goes on. So a program that has gone is visible on the wire, as stock's is. A program that hangs while holding the node is not: the counter goes on; the supervisor's watchdog is the answer to a hang |
| Before the first content | zeros of the transfer's length, as now and as stock's first transfers; no counter, no check. The power controller too: its outputs stay muted until the program writes its settled frame (the spec, The analogue mute) |
| The ring | a node can be mapped: a header page and 64 slots of the write length. One producer. The program fills the slot at its index and advances the index: no system call, nothing to wait for. A full ring is seen from the two indexes; the program decides what to do |
| What the driver takes | at each transfer, the next slot in order if there is one: every queued frame goes out exactly once and none is skipped. If the ring is empty, the last content again (with the counter moving, per the row above). The program holds a record by not queuing the next |
| What the driver tells the program | in the header page, readable on every variant: its own index, the counter as last sent, transfers, transfers that repeated content, replies dropped for a failed check, SPI errors. The debugfs counters go (`mculink.counters`) |
| `write` | stays for tools and the wire cases: one frame a call, queued into the same ring, waiting only while the ring is full (`EAGAIN` when non-blocking). Refused (`EBUSY`) on a node that is mapped: one producer |
| Who maps, and how long it lasts | whoever holds a descriptor of the node may map it, and the mapping is the producer's: a descriptor handed from the thread that opens the nodes to the thread that produces carries it. The pages live as long as the mapping, not as long as the device: when the node goes (an unbind, a rebind) the driver sets a `gone` mark in the header and takes no more from that ring, and the producer, which never faults, sees the mark and maps the node that came back |
| No wake | the driver wakes nobody for the written side. A producer learns that a frame went out from the header's index when it next looks (a deck thread looks every block, about three transfers) |
| A node nobody serves | goes on with zeros, or with its last content standing, as the counter's row says. That is the program's to handle, not the driver's |
| Reading | unchanged |
| The indexes | the producer's index is the program's to write and is not trusted: the driver reads it once a transfer, takes it modulo the ring, and never follows it past what it has checked |

## What it replaces

| Today | Then |
|---|---|
| A written frame goes out once, then is repeated unchanged; the next `write` waits until it has gone | the ring; the driver's counter and check |
| The program stamps the counter and the check (`outframe.zig`), counts transfers and repeats, and writes after every read to keep the counter moving | the program queues content when content changes |
| Link counters in debugfs, utility variant only | the header page, every variant |
| The spec's gap "the driver resends the last written frame unchanged, so the counter moves only when the program writes" | closed |

## Open

| Question | Whose |
|---|---|
| Whether 64 slots are enough for the jog's fragments ahead: not measured; 64 to start | Audio/Deck |
| Whether a microcontroller acts on any of it | the first reading of the mixer's replies on the unit (Mixer) |
