// SPDX-License-Identifier: GPL-2.0
//! mculink's logic: what a link to one of the deck's microcontrollers does, as plain state.
//!
//! This file is built as a freestanding object and linked into the kernel module beside
//! dev.c, which makes every kernel call (the SPI driver, the line's interrupt, the timer,
//! the device node, the locks). dev.c calls the functions exported at the end of this file
//! with the device's mutex held, so nothing here is concurrent and nothing here sleeps,
//! allocates or calls the kernel. The same file is tested on the
//! host: `zig test drivers/mculink/link.zig`.
//!
//! What is decided here:
//!   - when a device transfers (`Pace`): a polled device every period; a ready-gated one
//!     while its line is asserted, never closer together than its gap. Every decision is
//!     taken on an event, or on a timer an earlier decision asked for;
//!   - what a read returns: received frames, oldest first (`Queue`), each with a 16-byte
//!     header (u64 t_ns, u32 seq, u16 len, u16 kind; little endian), and among them, in
//!     order, a state record whenever whether the device answers has changed, and first of
//!     all on every open (`Link.read`);
//!   - what is sent: on every transfer the longer of the two lengths, which is the
//!     microcontroller's whole frame: zeros until the first write, then the frame last
//!     written; at power-off, the power controller's last frame;
//!   - when a write is taken: only while no written frame waits to go out, so each frame
//!     goes out once, in the order written, and a writer is paced by the bus;
//!   - what a reply is worth: its check (CRC-16/X-25) must pass or it is counted and not
//!     queued; a reply is queued only when it differs from the last one queued (and once
//!     after every open and after the device was not answering); the power controller's reply carries the power switch;
//!   - when a device is not answering, and why: a transfer that failed, or a frame that
//!     has waited `ready_timeout_ns` for a ready line; it answers again with the next
//!     transfer that works. A reader is told through the state record.
//!
//! Beyond the check and the switch byte, frames are moved and not interpreted. The kernel has no 64-bit divide helper for modules
//! on 32-bit ARM, so nothing in this file divides a u64 by anything but a power of two.

/// The most devices and the longest frame; dev.c's MCULINK_MAX and MCULINK_MAX_FRAME.
pub const max_links = 8;
pub const max_frame = 256;
pub const header_len = 16;
/// Received frames kept per device for a reader that is behind.
pub const queue_frames = 64;
/// What a kind of microcontroller is (docs/components/mculink/spec/README.md, the table of
/// kinds). dev.c holds one per compatible and hands it over at bind.
pub const Kind = extern struct {
    /// The reply's length: what a frame record carries.
    read_len: u32,
    /// The length of a frame the program writes.
    write_len: u32,
    /// How many bytes of the reply its check covers; the check follows them, high byte first.
    check_len: u32,
    /// A polled device transfers every `period_ns`; 0 means it is gated by its ready line.
    period_ns: u32,
    /// A gated device's least time between two transfers.
    gap_ns: u32,
    /// The power controller: its reply carries the power switch, and it takes the last frame.
    power: bool,
};

/// The power controller's reply: where the power switch is (1 on, 0 off).
pub const switch_at = 27;
/// The frame stock sends last, after which the power controller removes the supply: zeros
/// but these two bytes, and the check over the first `last_frame_check_at` bytes.
pub const last_frame_one_at = 109;
pub const last_frame_mark_at = 111;
pub const last_frame_mark: u8 = 0x53;

/// The power controller holds the machine's analogue mute: with the frame below standing on
/// its link the outputs are open; clocked zeros, or sent the wound-down frame, they are
/// muted, master and headphones alike, whatever the DSP mixes. Bringing the outputs up and
/// taking them down is the deck program's alone, when the deck is ready and when it ends
/// (the owner's decision): the driver sends neither frame of its own accord, not at
/// binding and not when the system goes down. What it gives the program is the call that
/// puts one of the two on the link (`Link.outputs`), so that stock's bytes are written in
/// one place.
///
/// Up: the frame stock's program sends once settled, byte for byte (its first 112 bytes; the
/// check and two zeros follow). Released in the first seconds after the links appear on a
/// unit just powered, the outputs open onto a transient that clips (heard on the unit); on
/// a settled system the release is the faintest tick of the mute itself. Which of its bytes
/// the power controller looks at is not known.
pub const power_running = [_]u8{
    0x0a, 0x0f, 0x10, 0x00, 0x05, 0x03, 0x00, 0x01, 0x00, 0x00, 0x12, 0x01, 0x06, 0x00, 0x00, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x00, 0x08, 0x00, 0x01, 0x0a, 0x0f, 0x10, 0x00, 0x05, 0x03, 0x00, 0x01, 0x00, 0x00, 0x12, 0x01,
    0x06, 0x00, 0x00, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x00, 0x48, 0x00, 0x00, 0x00, 0x80, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00,
};
/// Down: the first frame stock sends after the power switch goes off, which it holds about
/// 140 ms before the last frame. With it standing the outputs were heard to go quiet.
pub const power_wound_down = [_]u8{
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00,
};

/// CRC-16/X-25: reflected polynomial 0x8408, initial value and final XOR 0xFFFF.
pub fn crc16(bytes: []const u8) u16 {
    var crc: u16 = 0xFFFF;
    for (bytes) |b| {
        crc ^= b;
        for (0..8) |_| crc = if (crc & 1 != 0) (crc >> 1) ^ 0x8408 else crc >> 1;
    }
    return ~crc;
}

/// Does the frame's check pass? `covered` bytes, then the check, high byte first.
pub fn checkPasses(frame: []const u8, covered: usize) bool {
    const c = crc16(frame[0..covered]);
    return frame[covered] == @as(u8, @truncate(c >> 8)) and frame[covered + 1] == @as(u8, @truncate(c));
}
/// A polled device whose replies all fail their check, but pass once moved a few bits, has
/// slipped: its serial port counts bits from its own power-up, not from the chip select,
/// and keeps the slip across our boots (it is on the standby rail). This many replies in a
/// row with the same slip are taken as one, and the next transfer clocks that many bits
/// alone, which brings its frame back onto ours.
pub const slip_replies = 3;
/// Not more often than this: a reply that only seems to pass at a slip does not make the
/// driver clock partial words without end.
pub const realign_gap_ns: u64 = 100_000_000;

/// The slip, in bits (1 to 7), at which `reply` passes its check, or 0 if none does: the
/// reply moved toward its start by that many bits, the bits that come in from its end zero.
pub fn slipOf(reply: []const u8, covered: usize) u8 {
    var moved: [max_frame]u8 = undefined;
    var k: u8 = 1;
    while (k < 8) : (k += 1) {
        for (reply, 0..) |b, i| {
            const next: u8 = if (i + 1 < reply.len) reply[i + 1] else 0;
            moved[i] = (b << @intCast(k)) | (next >> @intCast(8 - k));
        }
        if (checkPasses(moved[0..reply.len], covered)) return k;
    }
    return 0;
}

/// A device that has left a frame waiting this long for its ready line is not answering.
pub const ready_timeout_ns: u64 = 500_000_000;

/// Why a device is not answering: the state record's reason.
pub const Reason = enum { no_answer, ready_timeout };

/// The header's `kind`: what a record is.
/// docs/components/mculink/spec/README.md#devmcu-label.
pub const kind_frame: u16 = 0;
pub const kind_state: u16 = 1;
/// A state record's payload: state, reason, two zero bytes.
pub const state_len = 4;
pub const state_answering: u8 = 0;
pub const state_not_answering: u8 = 1;
pub const reason_none: u8 = 0;
/// the ready line did not come within `ready_timeout_ns` for a frame that waited
pub const reason_ready_timeout: u8 = 1;
/// the transfer itself failed
pub const reason_no_answer: u8 = 2;

// errno values dev.c hands back to user space
const EAGAIN = 11;
const EINVAL = 22;

/// When a device transfers.
pub const Pace = struct {
    /// A polled device's period; 0 for a device gated by its ready line.
    period_ns: u64 = 0,
    /// A gated device's least time between two transfers.
    gap_ns: u64 = 0,
    line_asserted: bool = false,
    /// A frame was written and has not gone out yet (a gated device: its line has not come).
    tx_pending: bool = false,
    /// When the pending frame started waiting.
    tx_since_ns: u64 = 0,
    last_transfer_ns: ?u64 = null,
    timeout_reported: bool = false,

    pub const Action = union(enum) {
        /// Transfer now.
        transfer,
        /// Nothing to do until this time, or another event.
        wait: ?u64,
        /// The line never came for a frame that is waiting: report it, keep waiting.
        ready_timeout: ?u64,
    };

    pub fn decide(p: *Pace, now: u64) Action {
        if (p.period_ns != 0) {
            const due = if (p.last_transfer_ns) |t| t + p.period_ns else 0;
            return if (now >= due) .transfer else .{ .wait = due };
        }
        if (p.line_asserted) {
            const earliest = if (p.last_transfer_ns) |t| t + p.gap_ns else 0;
            return if (now >= earliest) .transfer else .{ .wait = earliest };
        }
        // the line is not asserted. Only a frame held for it can change that without an
        // event: the device is not answering when the frame has waited too long.
        if (p.tx_pending) {
            const deadline = p.tx_since_ns + ready_timeout_ns;
            if (now < deadline) return .{ .wait = deadline };
            if (!p.timeout_reported) {
                p.timeout_reported = true;
                return .{ .ready_timeout = null };
            }
        }
        return .{ .wait = null };
    }

    /// A transfer happened (or was attempted) and ended at `now`.
    /// A transfer ended at `now`; `sent` is whether it carried the waiting frame and worked,
    /// so the frame has gone out and the slot is free.
    pub fn transferred(p: *Pace, now: u64, sent: bool) void {
        p.last_transfer_ns = now;
        if (sent) p.tx_pending = false;
        p.timeout_reported = false;
    }
};

/// Received frames, oldest first. Each slot is a whole record (header and frame), so a read
/// is one copy.
pub const Queue = struct {
    records: [queue_frames * (header_len + max_frame)]u8 = undefined,
    record_len: usize,
    head: u64 = 0, // records ever queued
    tail: u64 = 0, // records ever read or dropped
    seq: u32 = 0,

    /// Queue a frame; when full the oldest goes. Returns whether one was dropped.
    pub fn push(q: *Queue, t_ns: u64, frame: []const u8) bool {
        const dropped = q.head - q.tail == queue_frames;
        if (dropped) q.tail += 1;
        const at: usize = @as(usize, @intCast(q.head % queue_frames)) * q.record_len;
        const r = q.records[at..][0..q.record_len];
        putLe(u64, r[0..8], t_ns);
        putLe(u32, r[8..12], q.seq);
        putLe(u16, r[12..14], @intCast(frame.len));
        putLe(u16, r[14..16], kind_frame);
        @memcpy(r[header_len..], frame);
        q.seq +%= 1;
        q.head += 1;
        return dropped;
    }

    pub fn pop(q: *Queue, out: []u8) bool {
        if (q.tail == q.head) return false;
        const at: usize = @as(usize, @intCast(q.tail % queue_frames)) * q.record_len;
        @memcpy(out[0..q.record_len], q.records[at..][0..q.record_len]);
        q.tail += 1;
        return true;
    }

    pub fn isEmpty(q: *const Queue) bool {
        return q.tail == q.head;
    }

    /// The sequence number of the next frame a read returns, queued or yet to come.
    pub fn nextSeq(q: *const Queue) u32 {
        return q.seq -% @as(u32, @intCast(q.head - q.tail));
    }
};

fn eql(a: []const u8, b: []const u8) bool {
    for (a, b) |x, y| if (x != y) return false;
    return true;
}

fn putLe(comptime T: type, out: []u8, v: T) void {
    var x = v;
    for (out) |*b| {
        b.* = @truncate(x);
        x = if (@bitSizeOf(T) > 8) x >> 8 else 0;
    }
}

/// One microcontroller.
pub const Link = struct {
    used: bool = false,
    read_len: usize = 0,
    write_len: usize = 0,
    check_len: usize = 0,
    power: bool = false,
    pace: Pace = .{},
    queue: Queue = .{ .record_len = 0 },
    /// The frame last written, sent on every transfer once there is one (`written`). One
    /// slot: these are states (lights, a display message), and the device gets the newest.
    tx: [max_frame]u8 = undefined,
    written: bool = false,
    /// The transfer on the bus carries the waiting frame (it was waiting when the transfer began).
    carrying: bool = false,
    /// The reply last queued, and whether the next good one is queued whatever it holds
    /// (after an open, after the device was not answering, or when nothing has been queued
    /// yet).
    delivered: [max_frame]u8 = undefined,
    deliver_next: bool = false,
    /// The power controller: the power switch as last read (null before the first good
    /// reply), and whether the kernel is powering off (the last frame is what is sent).
    switch_on: ?bool = null,
    powering_off: bool = false,
    /// What the program last asked of the outputs through `outputs`: null when it has not,
    /// or when a frame written to the node has replaced what it asked for.
    outputs_up: ?bool = null,
    /// Why the device is not answering; it is answering when there is no reason.
    reason: ?Reason = null,
    /// When the state last changed, and how many frames had been queued by then: the state
    /// record is read after those and before any later one.
    state_since_ns: u64 = 0,
    state_at: u64 = 0,
    /// What the reader knows: nothing since the node was last opened, or the state it read.
    /// (Every field's default is zero or false, so the table of links is in the module's bss.)
    reader_told: bool = false,
    reader_reason: ?Reason = null,
    transfers: u64 = 0,
    errors: u64 = 0,
    dropped: u64 = 0,
    bad_check: u64 = 0,
    /// A slip seen on the replies just before (`slip`, how many in a row), the partial
    /// transfer it asks for (`realign`, bits; 0 for none), when the last one went out, and
    /// how many have.
    slip: u8 = 0,
    slip_run: u8 = 0,
    realign: u8 = 0,
    realigned_ns: u64 = 0,
    realigns: u64 = 0,

    pub fn init(l: *Link, kind: Kind, now: u64) void {
        l.* = .{
            .used = true,
            .read_len = kind.read_len,
            .write_len = kind.write_len,
            .check_len = kind.check_len,
            .power = kind.power,
            .pace = .{ .period_ns = kind.period_ns, .gap_ns = kind.gap_ns },
            .queue = .{ .record_len = header_len + kind.read_len },
            .state_since_ns = now,
            .deliver_next = true,
        };
    }

    /// The device answers, or does not for this reason: a change is one state record for
    /// the reader, after the frames queued before it.
    fn setReason(l: *Link, want: ?Reason, now: u64) void {
        if (l.reason == want) return;
        l.reason = want;
        l.state_since_ns = now;
        l.state_at = l.queue.head;
    }

    /// The node was opened: its reader is told the state before anything else, and a polled
    /// device's next good reply is queued even if it is the one queued last.
    pub fn opened(l: *Link) void {
        l.reader_told = false;
        l.deliver_next = true;
    }

    /// Is the next record a state record? The reader has not read the present state, and
    /// has read every frame that was queued before it changed (or has just opened).
    fn stateDue(l: *const Link) bool {
        if (!l.reader_told) return true;
        return l.reader_reason != l.reason and l.queue.tail >= l.state_at;
    }

    pub fn readable(l: *const Link) bool {
        return !l.queue.isEmpty() or l.stateDue();
    }

    pub const Step = union(enum) {
        /// Transfer this many bytes now; `tx_out` holds what to send.
        transfer: usize,
        /// Clock this many bits alone (one word of 1 to 7 bits, zeros out, the reply thrown
        /// away), then call `realigned`: a slipped device's frame comes back onto ours.
        realign: u8,
        /// Run again at this time, or only on an event.
        idle: ?u64,
    };

    /// What the device does now. `line` is whether its ready line is asserted (a polled
    /// device has none: false). For a transfer, what to send is put in `tx_out`: the power
    /// controller's last frame when the kernel is powering off; else the frame last written
    /// or asked for by `outputs`, or zeros before either; clocked for the longer of the two
    /// lengths.
    pub fn step(l: *Link, now: u64, line: bool, tx_out: []u8) Step {
        l.pace.line_asserted = line;
        switch (l.pace.decide(now)) {
            .transfer => {
                if (l.realign != 0 and !l.powering_off) {
                    const k = l.realign;
                    l.realign = 0;
                    return .{ .realign = k };
                }
                if (l.powering_off) {
                    @memset(tx_out[0..l.write_len], 0);
                    tx_out[last_frame_one_at] = 1;
                    tx_out[last_frame_mark_at] = last_frame_mark;
                    const c = crc16(tx_out[0 .. l.write_len - 4]);
                    tx_out[l.write_len - 4] = @truncate(c >> 8);
                    tx_out[l.write_len - 3] = @truncate(c);
                    return .{ .transfer = l.write_len };
                }
                // a frame written while this transfer is on the bus waits for the next one
                l.carrying = l.pace.tx_pending;
                // every transfer clocks the microcontroller's whole frame: clocked shorter,
                // the rest of its frame starts the next transfer and that reply fails its check
                const n = @max(l.read_len, l.write_len);
                @memset(tx_out[0..n], 0);
                if (l.written) @memcpy(tx_out[0..l.write_len], l.tx[0..l.write_len]);
                return .{ .transfer = n };
            },
            .wait => |wake| return .{ .idle = wake },
            .ready_timeout => |wake| {
                l.setReason(.ready_timeout, now);
                return .{ .idle = wake };
            },
        }
    }

    /// What `done` tells its caller.
    pub const Done = struct {
        /// The power switch moved (or was read for the first time): see `switch_on`.
        switch_changed: bool = false,
    };

    /// The transfer `step` asked for ended at `after`. `ok` is whether it worked; `rx` is
    /// what came back; `start` is when it started and `edge` when the line was asserted
    /// (0 if it was not since the last transfer).
    pub fn done(l: *Link, ok: bool, rx: []const u8, start: u64, edge: u64, after: u64) Done {
        // the waiting frame has gone out only if this transfer carried it and worked; a frame
        // written during the transfer, or one whose transfer failed, still waits
        l.pace.transferred(after, ok and l.carrying);
        l.carrying = false;
        if (!ok) {
            l.errors += 1;
            l.setReason(.no_answer, after);
            return .{};
        }
        // the state changes before the frame is queued: "answering" is read ahead of it, and
        // the reply that follows a device not answering is queued whatever it holds
        if (l.reason != null) l.deliver_next = true;
        l.setReason(null, after);
        l.transfers += 1;
        const reply = rx[0..l.read_len];
        if (!checkPasses(reply, l.check_len)) {
            // the first exchange after binding is lost on some links: not a fault
            if (l.transfers > 1) l.bad_check += 1;
            // a polled device that passes at the same slip, replies in a row: realign it
            if (l.pace.period_ns != 0) {
                const k = slipOf(reply, l.check_len);
                l.slip_run = if (k != 0 and k == l.slip) l.slip_run +| 1 else @intFromBool(k != 0);
                l.slip = k;
                if (l.slip_run >= slip_replies and (l.realigns == 0 or after -| l.realigned_ns >= realign_gap_ns)) {
                    l.realign = k;
                    l.slip_run = 0;
                }
            }
            return .{};
        }
        l.slip = 0;
        l.slip_run = 0;
        var result: Done = .{};
        if (l.power) {
            const on = reply[switch_at] != 0;
            result.switch_changed = l.switch_on == null or l.switch_on.? != on;
            l.switch_on = on;
        }
        if (!l.deliver_next and eql(reply, l.delivered[0..l.read_len])) return result;
        l.deliver_next = false;
        @memcpy(l.delivered[0..l.read_len], reply);
        // stamped with the edge that asked for it; a transfer the SoC began has none
        const t_ns = if (edge != 0 and edge <= start) edge else start;
        if (l.queue.push(t_ns, reply)) l.dropped += 1;
        return result;
    }

    /// The partial transfer `step` asked for went out (or failed: then it is asked for again
    /// by the next slipped replies).
    pub fn realigned(l: *Link, ok: bool, after: u64) void {
        l.pace.transferred(after, false);
        if (!ok) {
            l.errors += 1;
            return;
        }
        l.realigns += 1;
        l.realigned_ns = after;
    }

    pub const Write = enum { taken, wrong_length, busy };

    /// The program wrote a frame: taken, not exactly the write length, or refused because the
    /// frame written before it has not gone out yet.
    pub fn write(l: *Link, frame: []const u8, now: u64) Write {
        if (frame.len != l.write_len) return .wrong_length;
        if (l.pace.tx_pending) return .busy;
        @memcpy(l.tx[0..l.write_len], frame);
        l.pace.tx_since_ns = now;
        l.pace.tx_pending = true;
        l.written = true;
        l.outputs_up = null;
        return .taken;
    }

    /// The program's call for the machine's outputs (the power controller only): the running
    /// frame (up) or the wound-down frame (down) becomes what is sent, from the next
    /// transfer and on every one after, in place of whatever stood before; a frame written
    /// to the node later replaces it in turn. False if this is not the power controller.
    pub fn outputs(l: *Link, up: bool) bool {
        const frame: *const [112]u8 = if (up) &power_running else &power_wound_down;
        if (!l.power or l.write_len != frame.len + 4) return false;
        @memset(l.tx[0..l.write_len], 0);
        @memcpy(l.tx[0..frame.len], frame);
        const c = crc16(frame);
        l.tx[frame.len] = @truncate(c >> 8);
        l.tx[frame.len + 1] = @truncate(c);
        l.written = true;
        l.pace.tx_pending = false;
        l.outputs_up = up;
        return true;
    }

    /// Whether a write would be taken now.
    pub fn writable(l: *const Link) bool {
        return !l.pace.tx_pending;
    }

    pub const Read = union(enum) { record: usize, empty, too_small };

    /// The next record into `out`: a received frame, or the device's state where it is due.
    pub fn read(l: *Link, out: []u8) Read {
        if (out.len < l.queue.record_len) return .too_small;
        if (l.stateDue()) {
            putLe(u64, out[0..8], l.state_since_ns);
            putLe(u32, out[8..12], l.queue.nextSeq());
            putLe(u16, out[12..14], state_len);
            putLe(u16, out[14..16], kind_state);
            out[header_len..][0..state_len].* = .{
                if (l.reason == null) state_answering else state_not_answering,
                if (l.reason) |r| switch (r) {
                    .ready_timeout => reason_ready_timeout,
                    .no_answer => reason_no_answer,
                } else reason_none,
                0,
                0,
            };
            l.reader_told = true;
            l.reader_reason = l.reason;
            return .{ .record = header_len + state_len };
        }
        return if (l.queue.pop(out)) .{ .record = l.queue.record_len } else .empty;
    }
};

// ---- what dev.c calls. One Link per slot, here, so nothing is allocated. ------------------

var links: [max_links]Link = @splat(.{});

fn slot(index: u32) ?*Link {
    if (index >= max_links) return null;
    const l = &links[index];
    return if (l.used) l else null;
}

/// A microcontroller was bound: 0, or a negative errno.
export fn mculink_link_add(index: u32, kind: *const Kind, now: u64) c_int {
    if (index >= max_links) return -EINVAL;
    if (kind.read_len < state_len or kind.read_len > max_frame or kind.write_len < 4 or kind.write_len > max_frame) return -EINVAL;
    if (kind.check_len + 2 > kind.read_len) return -EINVAL;
    if (kind.power and (kind.read_len <= switch_at or kind.write_len <= last_frame_mark_at + 4)) return -EINVAL;
    links[index].init(kind.*, now);
    return 0;
}

/// The node was opened.
export fn mculink_link_opened(index: u32) void {
    const l = slot(index) orelse return;
    l.opened();
}

/// It was unbound.
export fn mculink_link_remove(index: u32) void {
    const l = slot(index) orelse return;
    l.used = false;
}

/// More than 0: transfer that many bytes now, from `tx_out`. Less than 0: clock that many
/// bits alone (one word, zeros out), then call `mculink_link_realigned`. 0: do not;
/// `wake_ns` is how long until this wants to be called again without an event, or -1.
export fn mculink_link_step(index: u32, now: u64, line: bool, tx_out: [*]u8, wake_ns: *i64) c_int {
    wake_ns.* = -1;
    const l = slot(index) orelse return 0;
    switch (l.step(now, line, tx_out[0..max_frame])) {
        .transfer => |n| return @intCast(n),
        .realign => |k| return -@as(c_int, k),
        .idle => |wake| {
            if (wake) |at| wake_ns.* = @intCast(@max(at -| now, 1));
            return 0;
        },
    }
}

/// The transfer ended. Returns 1 if the power switch moved or was read for the first time.
export fn mculink_link_done(index: u32, ok: bool, rx: [*]const u8, start: u64, edge: u64, after: u64) c_int {
    const l = slot(index) orelse return 0;
    return @intFromBool(l.done(ok, rx[0..max_frame], start, edge, after).switch_changed);
}

/// The partial transfer asked for by a negative `mculink_link_step` ended.
export fn mculink_link_realigned(index: u32, ok: bool, after: u64) void {
    const l = slot(index) orelse return;
    l.realigned(ok, after);
}

/// The power switch as last read: 1 on, 0 off, -1 not read yet (or not the power controller).
export fn mculink_link_switch(index: u32) c_int {
    const l = slot(index) orelse return -1;
    return if (l.switch_on) |on| @intFromBool(on) else -1;
}

/// The kernel is powering off: from the next transfer the power controller is sent the
/// last frame. Returns whether this device is the power controller.
export fn mculink_link_power_off(index: u32) bool {
    const l = slot(index) orelse return false;
    if (!l.power) return false;
    l.powering_off = true;
    return true;
}

/// The program's call for the outputs: 0, or -EINVAL if this is not the power controller.
export fn mculink_link_outputs(index: u32, up: bool) c_int {
    const l = slot(index) orelse return -EINVAL;
    return if (l.outputs(up)) 0 else -EINVAL;
}

/// What the program last asked of the outputs: 1 up, 0 down, -1 nothing (since binding, or
/// since a frame written to the node replaced it).
export fn mculink_link_outputs_state(index: u32) c_int {
    const l = slot(index) orelse return -1;
    return if (l.outputs_up) |up| @intFromBool(up) else -1;
}

/// A write from user space: 0; -EINVAL if it is not exactly one frame; -EAGAIN while the
/// frame written before it waits to go out.
export fn mculink_link_write(index: u32, frame: [*]const u8, len: u32, now: u64) c_int {
    const l = slot(index) orelse return -EINVAL;
    return switch (l.write(frame[0..len], now)) {
        .taken => 0,
        .wrong_length => -EINVAL,
        .busy => -EAGAIN,
    };
}

export fn mculink_link_writable(index: u32) bool {
    const l = slot(index) orelse return false;
    return l.writable();
}

/// A read from user space with room for `cap` bytes: the record's length, -EAGAIN when
/// nothing waits, -EINVAL when a record does not fit.
export fn mculink_link_read(index: u32, out: [*]u8, cap: u32) c_int {
    const l = slot(index) orelse return -EINVAL;
    return switch (l.read(out[0..cap])) {
        .record => |n| @intCast(n),
        .empty => -EAGAIN,
        .too_small => -EINVAL,
    };
}

export fn mculink_link_readable(index: u32) bool {
    const l = slot(index) orelse return false;
    return l.readable();
}

/// transfers, errors, dropped, replies whose check failed, realignments of a slipped device.
export fn mculink_link_counters(index: u32, out: *[5]u64) void {
    out.* = .{ 0, 0, 0, 0, 0 };
    const l = slot(index) orelse return;
    out.* = .{ l.transfers, l.errors, l.dropped, l.bad_check, l.realigns };
}

// ---- tests ----------------------------------------------------------------------------------

const testing = @import("std").testing;
const ms: u64 = 1_000_000;

const power: Kind = .{ .read_len = 36, .write_len = 116, .check_len = 32, .period_ns = 2 * ms, .gap_ns = 0, .power = true };
const panel: Kind = .{ .read_len = 20, .write_len = 20, .check_len = 16, .period_ns = 2 * ms, .gap_ns = 0, .power = false };
const mixer: Kind = .{ .read_len = 56, .write_len = 96, .check_len = 52, .period_ns = 0, .gap_ns = ms, .power = false };
const jog: Kind = .{ .read_len = 24, .write_len = 148, .check_len = 20, .period_ns = 0, .gap_ns = ms, .power = false };

/// A reply of the kind's read length filled with `fill`, its check stamped.
fn replyOf(kind: Kind, fill: u8) [max_frame]u8 {
    var f: [max_frame]u8 = @splat(0);
    @memset(f[0..kind.check_len], fill);
    const c = crc16(f[0..kind.check_len]);
    f[kind.check_len] = @truncate(c >> 8);
    f[kind.check_len + 1] = @truncate(c);
    return f;
}

test "the check is CRC-16/X-25, high byte first" {
    try testing.expectEqual(@as(u16, 0x906e), crc16("123456789"));
    // the power controller's reply at rest and stock's last frame, from the unit (wire order)
    const at_rest = [_]u8{ 0x00, 0x00, 0x1f, 0xad, 0x1f, 0xa0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1e, 0x1e, 0x1e, 0xfc, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x01, 0x00, 0x00, 0x00, 0xbc, 0xd1, 0x00, 0x00 };
    try testing.expect(checkPasses(&at_rest, 32));
    try testing.expectEqual(@as(u8, 1), at_rest[switch_at]);
    var l: Link = .{};
    l.init(power, 0);
    l.powering_off = true;
    var tx: [max_frame]u8 = @splat(0xff);
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(0, false, &tx));
    for (tx[0..116], 0..) |b, i| {
        const want: u8 = switch (i) {
            109 => 0x01,
            111 => 0x53,
            112 => 0xbb,
            113 => 0x23,
            else => 0,
        };
        try testing.expectEqual(want, b);
    }
}

test "a gated device does nothing while idle; its line starts a transfer; a line held asserted is paced by the gap" {
    var g: Pace = .{ .gap_ns = ms };
    try testing.expectEqual(Pace.Action{ .wait = null }, g.decide(0));
    g.line_asserted = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(5 * ms));
    g.transferred(5 * ms, false);
    try testing.expectEqual(Pace.Action{ .wait = 6 * ms }, g.decide(5 * ms));
    try testing.expectEqual(Pace.Action.transfer, g.decide(6 * ms));
}

test "a polled device transfers at once and then every period, line or no line" {
    var p: Pace = .{ .period_ns = 2 * ms };
    try testing.expectEqual(Pace.Action.transfer, p.decide(7 * ms));
    p.transferred(7 * ms, false);
    try testing.expectEqual(Pace.Action{ .wait = 9 * ms }, p.decide(8 * ms));
    try testing.expectEqual(Pace.Action.transfer, p.decide(9 * ms));
}

test "a frame written to a gated device waits for its line; a line that never comes is reported once" {
    var g: Pace = .{ .gap_ns = ms, .tx_pending = true, .tx_since_ns = ms };
    try testing.expectEqual(Pace.Action{ .wait = 501 * ms }, g.decide(ms));
    try testing.expectEqual(Pace.Action{ .ready_timeout = null }, g.decide(501 * ms));
    try testing.expectEqual(Pace.Action{ .wait = null }, g.decide(600 * ms));
    g.line_asserted = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(700 * ms));
    g.transferred(700 * ms, true);
    try testing.expect(!g.tx_pending and !g.timeout_reported);
}

/// The next record is a state record with these fields.
fn expectState(l: *Link, out: []u8, t_ns: u64, seq: u32, state: u8, reason: u8) !void {
    try testing.expectEqual(Link.Read{ .record = header_len + state_len }, l.read(out));
    var want: [header_len + state_len]u8 = undefined;
    putLe(u64, want[0..8], t_ns);
    putLe(u32, want[8..12], seq);
    putLe(u16, want[12..14], state_len);
    putLe(u16, want[14..16], kind_state);
    want[16..20].* = .{ state, reason, 0, 0 };
    try testing.expectEqualSlices(u8, &want, out[0 .. header_len + state_len]);
}

test "a record is the header and the reply, exactly the read length, and sequence numbers count per device" {
    var l: Link = .{};
    l.init(mixer, 0);
    const a = replyOf(mixer, 0x30);
    const b = replyOf(mixer, 0x31);
    _ = l.done(true, &a, 100, 90, 200);
    _ = l.done(true, &b, 300, 0, 400);
    var out: [header_len + max_frame]u8 = undefined;
    try testing.expectEqual(Link.Read.too_small, l.read(out[0 .. header_len + 55]));
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    try testing.expectEqual(Link.Read{ .record = 72 }, l.read(&out));
    // t_ns 90 (the edge), seq 0, len 56, a frame
    try testing.expectEqualSlices(u8, &.{ 90, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 56, 0, 0, 0 }, out[0..16]);
    try testing.expectEqualSlices(u8, a[0..56], out[16..72]);
    try testing.expectEqual(Link.Read{ .record = 72 }, l.read(&out));
    // no edge: stamped with the start; seq 1
    try testing.expectEqualSlices(u8, &.{ 0x2c, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0 }, out[0..12]);
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    try testing.expectEqual(@as(u64, 2), l.transfers);
}

test "a full queue drops the oldest and the gap shows in the sequence" {
    var l: Link = .{};
    l.init(jog, 0);
    // every reply differs from the one before it, so every one is queued
    for (0..queue_frames + 3) |i| _ = l.done(true, &replyOf(jog, @truncate(i)), i, 0, i);
    try testing.expectEqual(@as(u64, 3), l.dropped);
    var out: [header_len + 24]u8 = undefined;
    // the state first, numbered as the frame that follows it
    try expectState(&l, &out, 0, 3, state_answering, reason_none);
    try testing.expectEqual(Link.Read{ .record = 40 }, l.read(&out));
    try testing.expectEqual(@as(u8, 3), out[8]); // the first three are gone
    var n: usize = 1;
    while (l.read(&out) == .record) n += 1;
    try testing.expectEqual(@as(usize, queue_frames), n);
}

test "the power controller is sent zeros until something is written to it: the driver never releases the mute by itself" {
    var l: Link = .{};
    l.init(power, 0);
    var tx: [max_frame]u8 = @splat(0xff);
    // zeros from binding, however long nothing is written
    for ([_]u64{ 0, 10_000 * ms, 3_600_000 * ms }) |t| {
        try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(t, false, &tx));
        try testing.expectEqualSlices(u8, &@as([116]u8, @splat(0)), tx[0..116]);
        _ = l.done(true, &replyOf(power, 1), t, 0, t);
    }
    // then the written frame, as for every kind
    var frame: [116]u8 = @splat(0x33);
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 3_600_001 * ms));
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(3_600_010 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &frame, tx[0..116]);
}

test "the outputs: the program's call puts the running frame or the wound-down frame on the power controller's link; a written frame replaces it; the last frame still wins" {
    var tx: [max_frame]u8 = @splat(0xff);
    var l: Link = .{};
    l.init(power, 0);
    try testing.expectEqual(@as(?bool, null), l.outputs_up);
    // up: stock's settled frame, check 0x8824, on every transfer
    try testing.expect(l.outputs(true));
    for ([_]u64{ 10 * ms, 20 * ms }) |t| {
        try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(t, false, &tx));
        try testing.expectEqualSlices(u8, &power_running, tx[0..112]);
        try testing.expectEqualSlices(u8, &[_]u8{ 0x88, 0x24, 0x00, 0x00 }, tx[112..116]);
        _ = l.done(true, &replyOf(power, 1), t, 0, t);
    }
    try testing.expectEqual(@as(?bool, true), l.outputs_up);
    // down: stock's wound-down frame, check 0xb1b8; neither is the last frame
    try testing.expect(l.outputs(false));
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(30 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &power_wound_down, tx[0..112]);
    try testing.expectEqualSlices(u8, &[_]u8{ 0xb1, 0xb8, 0x00, 0x00 }, tx[112..116]);
    try testing.expectEqual(@as(u8, 0), tx[last_frame_mark_at]);
    try testing.expectEqual(@as(?bool, false), l.outputs_up);
    _ = l.done(true, &replyOf(power, 1), 30 * ms, 0, 30 * ms);
    // a frame written to the node replaces what was asked for, and the state says so
    var frame: [116]u8 = @splat(0x33);
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 31 * ms));
    try testing.expectEqual(@as(?bool, null), l.outputs_up);
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(40 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &frame, tx[0..116]);
    _ = l.done(true, &replyOf(power, 1), 40 * ms, 0, 40 * ms);
    // the kernel's power-off: the last frame, whatever was asked for
    try testing.expect(l.outputs(true));
    l.powering_off = true;
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(50 * ms, false, &tx));
    try testing.expectEqual(last_frame_mark, tx[last_frame_mark_at]);
    // not for another kind
    var m: Link = .{};
    m.init(mixer, 0);
    try testing.expect(!m.outputs(true));
}

test "zeros of the longer length until the first write; then the written frame on every transfer, the longer length clocked" {
    // the microcontroller sends its whole frame, as long as the longer of the two: clocked
    // shorter, the rest of it comes out at the start of the next transfer, which then fails
    // its check (on the unit: 6 jog replies in 7, 1 mixer reply in 2, until the first write)
    var l: Link = .{};
    l.init(jog, 0);
    var tx: [max_frame]u8 = @splat(0xff);
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(0, true, &tx));
    try testing.expectEqualSlices(u8, &@as([148]u8, @splat(0)), tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 0, 0, 1);
    var frame: [148]u8 = @splat(0x55);
    try testing.expectEqual(Link.Write.wrong_length, l.write(frame[0..147], 2));
    try testing.expectEqual(Link.Write.wrong_length, l.write(tx[0..24], 2));
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 2));
    for (0..3) |i| {
        const now = (2 + i) * ms;
        try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(now, true, &tx));
        try testing.expectEqualSlices(u8, &frame, tx[0..148]);
        _ = l.done(true, &replyOf(jog, 1), now, 0, now);
    }
    // a kind whose reply is the longer: the frame, then zeros to the read length
    var p: Link = .{};
    p.init(.{ .read_len = 40, .write_len = 20, .check_len = 16, .period_ns = 2 * ms, .gap_ns = 0, .power = false }, 0);
    try testing.expectEqual(Link.Write.taken, p.write(frame[0..20], 0));
    try testing.expectEqual(Link.Step{ .transfer = 40 }, p.step(0, false, &tx));
    try testing.expectEqualSlices(u8, frame[0..20], tx[0..20]);
    try testing.expectEqualSlices(u8, &@as([20]u8, @splat(0)), tx[20..40]);
}

test "a reply whose check fails is counted and not queued; the first exchange is not counted" {
    var l: Link = .{};
    l.init(mixer, 0);
    var out: [header_len + max_frame]u8 = undefined;
    const zeros: [max_frame]u8 = @splat(0);
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    _ = l.done(true, &zeros, 0, 0, 1);
    try testing.expectEqual(@as(u64, 0), l.bad_check);
    _ = l.done(true, &zeros, 2, 0, 3);
    try testing.expectEqual(@as(u64, 1), l.bad_check);
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    try testing.expectEqual(@as(?Reason, null), l.reason);
    _ = l.done(true, &replyOf(mixer, 9), 4, 0, 5);
    try testing.expectEqual(Link.Read{ .record = 72 }, l.read(&out));
    try testing.expectEqual(@as(u8, 0), out[8]); // delivered records are what seq counts
}

test "a reply is queued only when it differs from the last queued, and one after every open and after not answering" {
    var l: Link = .{};
    l.init(panel, 0);
    var out: [header_len + 20]u8 = undefined;
    const a = replyOf(panel, 1);
    const b = replyOf(panel, 2);
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    for (0..5) |i| _ = l.done(true, &a, i * 2 * ms, 0, i * 2 * ms);
    try testing.expectEqual(Link.Read{ .record = 36 }, l.read(&out));
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    _ = l.done(true, &b, 10 * ms, 0, 10 * ms);
    _ = l.done(true, &b, 12 * ms, 0, 12 * ms);
    _ = l.done(true, &a, 14 * ms, 0, 14 * ms);
    try testing.expectEqual(Link.Read{ .record = 36 }, l.read(&out));
    try testing.expectEqual(@as(u8, 1), out[8]);
    try testing.expectEqual(@as(u8, 2), out[16]);
    try testing.expectEqual(Link.Read{ .record = 36 }, l.read(&out));
    try testing.expectEqual(@as(u8, 2), out[8]);
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    try testing.expectEqual(@as(u64, 8), l.transfers);
    // opened again: the state, then the present reply once more though it has not changed
    l.opened();
    _ = l.done(true, &a, 16 * ms, 0, 16 * ms);
    _ = l.done(true, &a, 18 * ms, 0, 18 * ms);
    try expectState(&l, &out, 0, 3, state_answering, reason_none);
    try testing.expectEqual(Link.Read{ .record = 36 }, l.read(&out));
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    // a gated device is no different: at rest its reader is not woken
    var m: Link = .{};
    m.init(mixer, 0);
    var mo: [header_len + 56]u8 = undefined;
    const r = replyOf(mixer, 8);
    try expectState(&m, &mo, 0, 0, state_answering, reason_none);
    for (0..700) |i| _ = m.done(true, &r, i * ms, 0, i * ms);
    try testing.expectEqual(Link.Read{ .record = header_len + 56 }, m.read(&mo));
    try testing.expect(!m.readable());
    try testing.expectEqual(@as(u64, 700), m.transfers);
    // it stops answering and answers again with the same reply: the state, then the reply
    _ = m.done(false, &r, 701 * ms, 0, 701 * ms);
    _ = m.done(true, &r, 702 * ms, 0, 702 * ms);
    _ = m.done(true, &r, 703 * ms, 0, 703 * ms);
    try testing.expectEqual(Link.Read{ .record = header_len + 56 }, m.read(&mo));
    try testing.expectEqual(kind_frame, mo[14]);
    try testing.expect(!m.readable());
}

test "a polled device whose frame slipped some bits is realigned by a partial transfer" {
    var l: Link = .{};
    l.init(power, 0);
    var tx: [max_frame]u8 = undefined;
    // the unit's power controller on 2026-11-24: every reply its frame moved 6 bits late
    var good = replyOf(power, 0);
    good[switch_at] = 1;
    const c = crc16(good[0..32]);
    good[32] = @truncate(c >> 8);
    good[33] = @truncate(c);
    var slipped: [max_frame]u8 = @splat(0);
    for (0..36) |i| {
        const prev: u8 = if (i > 0) good[i - 1] else 0;
        slipped[i] = (good[i] >> 6) | (prev << 2);
    }
    try testing.expectEqual(@as(u8, 6), slipOf(slipped[0..36], 32));
    try testing.expectEqual(@as(u8, 0), slipOf(good[0..36], 32));
    try testing.expectEqual(@as(u8, 0), slipOf(&(@as([36]u8, @splat(0))), 32));
    // two slipped replies: not yet; the third asks for the realignment
    var t: u64 = 0;
    for (0..3) |i| {
        try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(t, false, &tx));
        _ = l.done(true, &slipped, t, 0, t + 1);
        t += 3 * ms;
        if (i < 2) try testing.expectEqual(@as(u8, 0), l.realign);
    }
    try testing.expectEqual(@as(?bool, null), l.switch_on);
    try testing.expectEqual(Link.Step{ .realign = 6 }, l.step(t, false, &tx));
    l.realigned(true, t + 1);
    try testing.expectEqual(@as(u64, 1), l.realigns);
    // then a whole frame again, and the reply passes
    t += 3 * ms;
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(t, false, &tx));
    try testing.expect(l.done(true, &good, t, 0, t + 1).switch_changed);
    try testing.expectEqual(@as(?bool, true), l.switch_on);
    // slipped again at once: three more, but not realigned again inside the gap
    for (0..3) |_| {
        t += 3 * ms;
        _ = l.step(t, false, &tx);
        _ = l.done(true, &slipped, t, 0, t + 1);
    }
    try testing.expectEqual(@as(u8, 0), l.realign);
    // replies that fail at no slip never ask for one
    var m: Link = .{};
    m.init(panel, 0);
    const junk: [max_frame]u8 = @splat(0x5a);
    for (0..10) |i| _ = m.done(true, &junk, i * 2 * ms, 0, i * 2 * ms + 1);
    try testing.expectEqual(@as(u8, 0), m.realign);
}

test "the power switch: read from the reply, reported when first read and when it moves" {
    var l: Link = .{};
    l.init(power, 0);
    try testing.expectEqual(@as(?bool, null), l.switch_on);
    var on = replyOf(power, 0);
    on[switch_at] = 1;
    const c = crc16(on[0..32]);
    on[32] = @truncate(c >> 8);
    on[33] = @truncate(c);
    const off = replyOf(power, 0);
    const zeros: [max_frame]u8 = @splat(0xff);
    try testing.expect(!l.done(true, &zeros, 0, 0, 0).switch_changed); // the check fails: nothing read
    try testing.expectEqual(@as(?bool, null), l.switch_on);
    try testing.expect(l.done(true, &on, 2, 0, 2).switch_changed);
    try testing.expect(!l.done(true, &on, 4, 0, 4).switch_changed);
    try testing.expect(l.done(true, &off, 6, 0, 6).switch_changed);
    try testing.expectEqual(@as(?bool, false), l.switch_on);
    // another kind has no switch
    var m: Link = .{};
    m.init(mixer, 0);
    try testing.expect(!m.done(true, &replyOf(mixer, 1), 0, 0, 0).switch_changed);
    try testing.expectEqual(@as(?bool, null), m.switch_on);
}

test "not answering: a ready line that never comes, a failed transfer; answering again with one that works" {
    var l: Link = .{};
    l.init(mixer, 0);
    const rx = replyOf(mixer, 0);
    var tx: [max_frame]u8 = undefined;
    try testing.expectEqual(Link.Write.taken, l.write(rx[0..96], 0));
    // held for the ready line, then not answering
    switch (l.step(1 * ms, false, &tx)) {
        .idle => |wake| try testing.expectEqual(@as(?u64, 500 * ms), wake),
        .transfer, .realign => return error.TestUnexpectedResult,
    }
    switch (l.step(500 * ms, false, &tx)) {
        .idle => try testing.expectEqual(@as(?Reason, .ready_timeout), l.reason),
        .transfer, .realign => return error.TestUnexpectedResult,
    }
    // ready at last: the frame goes, and a transfer that fails changes the reason
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(600 * ms, true, &tx));
    _ = l.done(false, &rx, 600 * ms, 0, 601 * ms);
    try testing.expectEqual(@as(?Reason, .no_answer), l.reason);
    // one that works: answering
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(700 * ms, true, &tx));
    _ = l.done(true, &rx, 700 * ms, 0, 701 * ms);
    try testing.expectEqual(@as(?Reason, null), l.reason);
}

test "state: the first record on every open, even with nothing else to read" {
    var l: Link = .{};
    l.init(jog, 7);
    var out: [header_len + 24]u8 = undefined;
    try testing.expect(l.readable());
    try expectState(&l, &out, 7, 0, state_answering, reason_none);
    try testing.expect(!l.readable());
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    // opened again: told again, ahead of a frame that was already waiting
    _ = l.done(true, &replyOf(jog, 1), 10, 0, 11);
    l.opened();
    try expectState(&l, &out, 7, 0, state_answering, reason_none);
    try testing.expectEqual(Link.Read{ .record = 40 }, l.read(&out));
    try testing.expectEqual(kind_frame, out[14]);
}

test "state: not answering is read after the frames before it, and answering again before the next frame" {
    var l: Link = .{};
    l.init(jog, 0);
    var out: [header_len + 24]u8 = undefined;
    const frame = replyOf(jog, 2);
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    _ = l.done(true, &frame, 10, 0, 11);
    _ = l.done(true, &replyOf(jog, 3), 20, 0, 21);
    // a transfer fails: the two good frames are read first, then the state
    _ = l.done(false, &frame, 30, 0, 31);
    try testing.expect(l.readable());
    try testing.expectEqual(Link.Read{ .record = 40 }, l.read(&out));
    try testing.expectEqual(Link.Read{ .record = 40 }, l.read(&out));
    try testing.expectEqual(@as(u8, 1), out[8]);
    try expectState(&l, &out, 31, 2, state_not_answering, reason_no_answer);
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    try testing.expect(!l.readable());
    // one works: the state record comes before its frame, with the frame's number
    _ = l.done(true, &frame, 40, 0, 41);
    try expectState(&l, &out, 41, 2, state_answering, reason_none);
    try testing.expectEqual(Link.Read{ .record = 40 }, l.read(&out));
    try testing.expectEqual(@as(u8, 2), out[8]);
    try testing.expectEqual(Link.Read.empty, l.read(&out));
}

test "state: a ready time-out says so, and a reader who was behind reads only the latest state" {
    var l: Link = .{};
    l.init(mixer, 0);
    var out: [header_len + 56]u8 = undefined;
    var tx: [max_frame]u8 = undefined;
    const frame = replyOf(mixer, 3);
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    try testing.expectEqual(Link.Write.taken, l.write(frame[0..96], 0));
    _ = l.step(500 * ms, false, &tx);
    try expectState(&l, &out, 500 * ms, 0, state_not_answering, reason_ready_timeout);
    // it fails, then works, with nobody reading: the reader last read "not answering", so
    // it is told "answering" once, ahead of the frame; the failure in between is not replayed
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(600 * ms, true, &tx));
    _ = l.done(false, &frame, 600 * ms, 0, 601 * ms);
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(700 * ms, true, &tx));
    _ = l.done(true, &frame, 700 * ms, 0, 701 * ms);
    try expectState(&l, &out, 701 * ms, 0, state_answering, reason_none);
    try testing.expectEqual(Link.Read{ .record = header_len + 56 }, l.read(&out));
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    // a failure and a recovery the reader never saw leave nothing to read but the frame
    _ = l.done(false, &frame, 800 * ms, 0, 801 * ms);
    _ = l.done(true, &frame, 900 * ms, 0, 901 * ms);
    try testing.expectEqual(Link.Read{ .record = header_len + 56 }, l.read(&out));
    try testing.expectEqual(kind_frame, out[14]);
    try testing.expectEqual(Link.Read.empty, l.read(&out));
}

test "a write waits for the bus: refused while the frame before it waits, taken once it has gone, each frame out once and in order" {
    var l: Link = .{};
    l.init(jog, 0);
    var tx: [max_frame]u8 = undefined;
    var a: [148]u8 = @splat(0xa1);
    var b: [148]u8 = @splat(0xb2);
    try testing.expect(l.writable());
    try testing.expectEqual(Link.Write.taken, l.write(&a, 0));
    try testing.expect(!l.writable());
    // the ready line has not come: the next frame is refused, the waiting one kept
    try testing.expectEqual(Link.Write.busy, l.write(&b, ms));
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(2 * ms, true, &tx));
    try testing.expectEqualSlices(u8, &a, tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 2 * ms, 0, 2 * ms);
    try testing.expect(l.writable());
    try testing.expectEqual(Link.Write.taken, l.write(&b, 3 * ms));
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(4 * ms, true, &tx));
    try testing.expectEqualSlices(u8, &b, tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 4 * ms, 0, 4 * ms);
    // nothing new written: the last frame goes out again, and a write is taken at once
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(6 * ms, true, &tx));
    try testing.expectEqualSlices(u8, &b, tx[0..148]);
    try testing.expect(l.writable());
}

test "a frame written while another transfer is on the bus is not taken as sent by it; a failed transfer keeps its frame" {
    var l: Link = .{};
    l.init(jog, 0);
    var tx: [max_frame]u8 = undefined;
    var a: [148]u8 = @splat(0xa1);
    var b: [148]u8 = @splat(0xb2);
    try testing.expectEqual(Link.Write.taken, l.write(&a, 0));
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(ms, true, &tx));
    _ = l.done(true, &replyOf(jog, 1), ms, 0, ms);
    // a resend of a is on the bus when b is written: b still waits after it
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(3 * ms, true, &tx));
    try testing.expectEqualSlices(u8, &a, tx[0..148]);
    try testing.expectEqual(Link.Write.taken, l.write(&b, 3 * ms));
    _ = l.done(true, &replyOf(jog, 1), 3 * ms, 0, 3 * ms);
    try testing.expect(!l.writable());
    // b's transfer fails: b still waits, and goes out with the next
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(5 * ms, true, &tx));
    try testing.expectEqualSlices(u8, &b, tx[0..148]);
    _ = l.done(false, &replyOf(jog, 1), 5 * ms, 0, 5 * ms);
    try testing.expect(!l.writable());
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(7 * ms, true, &tx));
    try testing.expectEqualSlices(u8, &b, tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 7 * ms, 0, 7 * ms);
    try testing.expect(l.writable());
}
