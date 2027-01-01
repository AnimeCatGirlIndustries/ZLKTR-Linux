// SPDX-License-Identifier: GPL-2.0
//! mculink's logic: what a link to one of the deck's microcontrollers does, as plain state.
//!
//! This file is built as a freestanding object and linked into the kernel (the driver is
//! built in) beside dev.c, which makes every kernel call (the SPI driver, the line's
//! interrupt, the timer, the device node, the locks). dev.c calls the functions exported at
//! the end of this file with the device's mutex held, so nothing here is concurrent and
//! nothing here sleeps, allocates or calls the kernel. The same file is tested on the host:
//! `zig test drivers/misc/mculink/link.zig`.
//!
//! What is decided here:
//!   - when a device transfers (`Pace`): a polled device every period; a written one once
//!     for each frame written; a ready-gated one once per assertion of its line: after a
//!     transfer, not again until the line has gone away or been asserted anew (`stall_ns` for
//!     a line that never goes). A device framed by its chip select (polled or written) not
//!     sooner than its re-arm time after its last transfer ended. Every decision is taken on
//!     an event, or on a timer an earlier decision asked for;
//!   - what a read returns: received frames, oldest first (`Queue`), each with a 16-byte
//!     header (u64 t_ns, u32 seq, u16 len, u16 kind; little endian), and among them, in
//!     order, a state record whenever whether the device answers has changed, and first of
//!     all on every open (`Link.read`), which passes over what was queued before it
//!     (`Link.opened`);
//!   - what is sent: on every transfer the longer of the two lengths, which is the
//!     microcontroller's whole frame: zeros until the first write, then the frame last
//!     written; at power-off, the power controller's last frame;
//!   - when a write is taken: only while no written frame waits to go out, so each frame
//!     goes out once, in the order written, and a writer is paced by the bus;
//!   - what a reply is worth: its check (CRC-16/X-25) must pass or it is counted and not
//!     queued; a reply is queued only when it differs from the last one queued (and once
//!     after every open and after the device was not answering); the power controller's reply carries the power switch;
//!   - when the power controller's analogue mute opens, by its firmware's own timing from
//!     what it was sent and when (`Mute`): no reply byte reports it;
//!   - when a device is not answering: a transfer that failed; it answers again with the
//!     next transfer that works. A reader is told through the state record. A gated line
//!     that does not come is no fault: the device is starting, busy or held in reset, which
//!     nothing on the SoC tells apart, and silence is rest;
//!   - the counter and the check of the frames sent to the mixer and the jogs, and the check
//!     of the panel's: the driver's, stamped on every transfer (`stamp`); the program writes
//!     content only.
//!
//! Beyond the check and the switch byte, frames are moved and not interpreted. The kernel
//! has no 64-bit divide helper (__aeabi_uldivmod) on 32-bit ARM, so nothing in this file
//! divides a u64 by anything but a power of two.

/// The most devices and the longest frame; dev.c's MCULINK_MAX and MCULINK_MAX_FRAME.
pub const max_links = 8;
pub const max_frame = 256;
pub const header_len = 16;
/// Received frames kept per device for a reader that is behind.
pub const queue_frames = 64;
/// What a kind of microcontroller is (xz/docs/mculink/spec/README.md, the table of
/// kinds). dev.c holds one per compatible and hands it over at bind.
pub const Kind = extern struct {
    /// The reply's length: what a frame record carries.
    read_len: u32,
    /// The length of a frame the program writes.
    write_len: u32,
    /// How many bytes of the reply its check covers; the check follows them, high byte first.
    check_len: u32,
    /// A polled device transfers every `period_ns`. 0: it is not polled, and is either written
    /// (`written`) or gated by its ready line.
    period_ns: u32,
    /// A device that frames a transfer by its chip select (the power controller, the panel's
    /// update port) and arms its port again only some time after the select goes high: the
    /// least time from a transfer's end to the next one's start. There is no line to say when
    /// it is armed. 0 for a gated device, which says so with its line.
    rearm_ns: u32 = 0,
    /// The power controller: its reply carries the power switch, and it takes the last frame.
    erp: bool,
    /// A kind that takes the standby request before the machine's power goes (the mixer and
    /// the jogs): byte 0 of the frame of zeros that carries it when no program ever wrote a
    /// frame. 0: the kind has no standby request.
    standby_byte0: u8,
    /// A written device (the panel's update port) transfers once for each frame written to it,
    /// and never otherwise: nothing on the deck needs it to run (panel.md).
    written: bool = false,
    /// Where the frame's 16-bit counter is, high byte first (the mixer 8, a jog 78); 0: the
    /// kind's frame has none.
    counter_at: u16 = 0,
};

/// The standby request and its answer, as the stock host names them, at the same place on the
/// mixer's link and the jogs': sent byte 0 bit 7 "standby request", reply byte 0 bit 7
/// "standby prepared". While the request stands the mixer winds down: it answers prepared
/// after 11 passes of its system task (about 11 ms, mixer.md) and then holds the DSP in reset,
/// which powers the converters down, and nothing but a power cycle lets the DSP go again. A jog
/// puts out its backlight, its ring and its four lights and deletes its display's task, which
/// nothing but its reset makes again; its reply built from the frame with the request says
/// prepared, two transfers after that frame (jog.md, the reply's lag). So the request is sent
/// at the kernel's power-off only, before the power controller's last frame, and never at a
/// restart, a kexec or a halt.
pub const standby_bit: u8 = 0x80;
/// Stock's byte 0 with the request, on a frame of zeros: the mixer's, the request and the
/// start-up flag (bit 5); a jog's, the request alone.
pub const mixer_standby_byte0: u8 = 0xa0;
pub const jog_standby_byte0: u8 = 0x80;

/// The power controller's reply: where the power switch is, bit 0 (1 on, 0 off). The
/// firmware writes the bit alone; the byte's other bits are not the switch.
pub const switch_at = 27;
pub const switch_bit: u8 = 0x01;
/// The power controller's frame is composed here from named fields; the program never writes
/// it whole. What each byte is comes from reading the controller's firmware and from stock's
/// frames (xz/docs/mculink/notes/power-controller-audit.md); offsets are wire order.
///
///   0..51, 52..103  the two decks' light blocks: 48 levels, a byte unread, eight on/off
///                   flags (49), a byte unread, one more flag (51 bit 0). The program's.
///   104 bit 0       the standby light (the one beside the second key, shared with REC)
///   105 bits 7..6   a level for the lights, 0 to 3: the program's; stock sends 2 (0x80) in
///                   every running frame
///   108             a mode for the controller's request and write lines: 0, as stock runs
///   109 bit 0       bMuteOff (the stock host's name): the request to release the analogue
///                   mute. The firmware has no request to close it. The controller releases it
///                   2 s after the first accepted frame that carries it, and not before 10 s
///                   after it let the SoC out of reset; once released, nothing in a frame
///                   closes it again: only the controller's own power-down does
///   110             0x55 starts the controller's firmware update: never sent
///   111             0x53 asks for the power-down (the last frame); any other value but 0
///                   is latched by the controller and blocks a later 0x53: never sent
///   112..113        the check; 114..115 zero
///
/// A frame whose check fails is dropped whole by the controller, and zeros are such a frame:
/// they neither mute nor release, the state before them stands. So the driver sends an
/// accepted frame from its binding, and the mute is a field, not a matter of which frame.
pub const lights_len = 52;
pub const erp_frame_len = 116;
pub const standby_light_at = 104;
pub const light_level_at = 105;
/// The state call's level (`ErpState.light_level`) is the frame's 0 to 3 and one more: 0 there
/// is "not given", which is stock's.
pub const light_level_stock: u8 = 3;
pub const light_level_most: u8 = 4;
pub const mute_off_at = 109;
/// The last frame, which stock sends at its power-off and after which the controller closes
/// the mute and removes the supply 310 ms later: zeros but bMuteOff (1) and the power-down
/// (0x53 at 111), with its check.
pub const power_down_at = 111;
pub const power_down: u8 = 0x53;

/// A deck's lights dark, as stock sends them once the power switch is off: level 1 in every
/// fourth of the 48 levels, no flag.
pub const lights_dark: [lights_len]u8 = blk: {
    var b: [lights_len]u8 = @splat(0);
    var i: usize = 3;
    while (i < 48) : (i += 4) b[i] = 1;
    break :blk b;
};

/// What the program sets of the power controller's frame: the argument of the node's state
/// calls, field for field (dev.c's struct mculink_erp_state).
pub const ErpState = extern struct {
    /// the two decks' light blocks, sent bytes 0..51 and 52..103
    lights: [2][lights_len]u8,
    /// byte 109 bit 0, bMuteOff. 1: the analogue mute's release is requested; 0: it is not
    /// (which does not close a mute the controller has released)
    mute_off: u8,
    /// 1: the standby light is lit
    standby_light: u8,
    /// byte 105 bits 7 and 6, the lights' level: 1 to 4 for 0 to 3; 0: not given, as 3. What the
    /// driver holds, and a read returns, is never 0
    light_level: u8,
    /// zero
    reserved: u8,

    /// Unheld: the state the driver holds by itself, from binding and whenever no program
    /// holds the node open for writing. The mute's release not requested, every light dark,
    /// their level stock's.
    pub const unheld: ErpState = .{ .lights = .{ lights_dark, lights_dark }, .mute_off = 0, .standby_light = 0, .light_level = light_level_stock, .reserved = 0 };
};

/// The analogue mute as the power controller's firmware times it (power-controller.md, "The
/// mute", "Its states"; the firmware run in a harness). No reply byte reports the mute, so the
/// driver derives it from what the controller was sent and when:
///
///   - at a supply-on the controller releases the resets (the SoC's among them) and starts a
///     10 s timer 0.44 s later: it ends `mute_timer_ns` after the release;
///   - the first accepted frame carrying the release request (byte 109 bit 0) that arrives
///     once the timer has ended starts a 2 s timer (`mute_release_ns`), and the mute opens
///     when it runs out; a request already standing when the timer ends is taken at the
///     controller's next main-loop step, `mute_step_ns` after the end. While those 2 s run
///     byte 109 is no longer read: a request taken back then still opens the mute;
///   - a request taken back before it was taken counts for nothing (the firmware reads the
///     byte only when it changes, and acts on a 1 standing then, or arriving after);
///   - once open, nothing the SoC sends closes it: only a power-down, after which the next
///     start is a supply-on (a power-on reset of the SoC too).
///
/// The kernel does not know when the resets were released: its clock starts after the boot
/// ROM and the loader. The release is taken as `before_ns` before the kernel's clock zero
/// (the loader's own time to its jump, or 0), which is no earlier than the truth (the ROM's
/// time is not counted, nor the kernel's own before its clock starts): the timer's end, and
/// with it the opening, can only be placed later than the controller's, never sooner. A
/// frame is taken as received at the end of the transfer that carried it, and only from a
/// transfer whose reply passed its check (the controller's port was armed for it).
///
/// A warm reset of the SoC (a restart, a kexec, the watchdog) is not seen by the controller:
/// its state, the mute's included, carries on. A warm start whose last run saw the mute open
/// (`released`) starts open; one whose last run did not is placed as a cold one, which is
/// later still than the truth (the controller's timer began at the last supply-on, before
/// this boot). `released` is also what a binding after an earlier one of the same boot finds
/// (an unbind and a bind): the mute this boot saw open stays open. At a cold start's first
/// binding dev.c clears it.
pub const mute_timer_ns: u64 = 10_440 * ms;
pub const mute_step_ns: u64 = 240 * ms;
pub const mute_release_ns: u64 = 2_000 * ms;

pub const Mute = struct {
    /// This boot followed a warm reset: the controller's state carried over.
    warm: bool = false,
    /// When the controller's 10 s timer ends, on the kernel's clock.
    timer_end_ns: u64 = mute_timer_ns,
    /// The release request standing at the controller: since when (the end of the first
    /// transfer that carried it); null when none stands.
    req_since_ns: ?u64 = null,
    /// When the mute opens, once the controller has taken the request.
    open_at_ns: ?u64 = null,
    /// The mute is open by this estimate.
    open: bool = false,

    /// The mute at the driver's binding: a cold or a warm start, whether a run since the last
    /// supply-on saw the mute open, and how long before the kernel's clock zero the resets
    /// were released.
    pub fn start(warm: bool, released: bool, before_ns: u64) Mute {
        return .{
            .warm = warm,
            .timer_end_ns = mute_timer_ns -| before_ns,
            .open = released,
        };
    }

    /// The controller received a frame at `t` (a transfer's end), its byte 109 bit 0 `req`.
    /// True when it takes the request with this frame: from then the mute opens whatever the
    /// SoC does next, a restart included (`mute_release_ns` later).
    pub fn received(m: *Mute, req: bool, t: u64) bool {
        // taken, or open: byte 109 is no longer read
        if (m.open or m.open_at_ns != null) return false;
        if (!req) {
            m.req_since_ns = null;
            return false;
        }
        const since = m.req_since_ns orelse t;
        m.req_since_ns = since;
        if (since >= m.timer_end_ns) {
            // the request arrived once the timer had ended: taken with that frame
            m.open_at_ns = since + mute_release_ns;
        } else if (t >= m.timer_end_ns + mute_step_ns) {
            // standing when the timer ended, and still at the next main-loop step
            m.open_at_ns = m.timer_end_ns + mute_step_ns + mute_release_ns;
        }
        return m.open_at_ns != null;
    }

    /// The time is `now`: true once, when the mute opens.
    pub fn due(m: *Mute, now: u64) bool {
        if (m.open) return false;
        const at = m.open_at_ns orelse return false;
        if (now < at) return false;
        m.open = true;
        return true;
    }
};

/// The power controller's frame for a state, with its check.
pub fn erpFrame(state: *const ErpState, out: *[erp_frame_len]u8) void {
    @memset(out, 0);
    @memcpy(out[0..lights_len], &state.lights[0]);
    @memcpy(out[lights_len..][0..lights_len], &state.lights[1]);
    out[standby_light_at] = @intFromBool(state.standby_light != 0);
    out[light_level_at] = (state.light_level - 1) << 6;
    out[mute_off_at] = @intFromBool(state.mute_off != 0);
    const c = crc16(out[0 .. erp_frame_len - 4]);
    out[erp_frame_len - 4] = @truncate(c >> 8);
    out[erp_frame_len - 3] = @truncate(c);
}

/// Stock's frames as captured on the unit (their first 112 bytes), kept for the tests: the
/// composed frame must equal them byte for byte. The one its program sends once settled:
const stock_running = [_]u8{
    0x0a, 0x0f, 0x10, 0x00, 0x05, 0x03, 0x00, 0x01, 0x00, 0x00, 0x12, 0x01, 0x06, 0x00, 0x00, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x00, 0x08, 0x00, 0x01, 0x0a, 0x0f, 0x10, 0x00, 0x05, 0x03, 0x00, 0x01, 0x00, 0x00, 0x12, 0x01,
    0x06, 0x00, 0x00, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01, 0x15, 0x1e, 0x01, 0x01,
    0x15, 0x1e, 0x01, 0x01, 0x00, 0x48, 0x00, 0x00, 0x00, 0x80, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00,
};
/// The two decks' lights of that frame: what the mute call lights until the program sets
/// lights of its own.
pub const lights_stock_settled: [2][lights_len]u8 = .{ stock_running[0..lights_len].*, stock_running[lights_len..][0..lights_len].* };
/// The first frame stock sends after the power switch goes off, which it holds about 140 ms
/// before the last frame: the lights dark, the mute's request still standing.
const stock_wound_down = [_]u8{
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
/// slipped (seen on the unit: the power controller 6 bits, the panel 3). The cause is not
/// established: both firmwares frame a transfer by the chip select and throw a cut one
/// away at the next arming, so a slip should not outlast a frame (panel.md, "Whether a bit
/// slip can last"). This many replies in a row with the same slip are taken as one, and the
/// next transfer clocks that many bits alone, which brought the frame back onto ours on the
/// unit.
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

/// Why a device is not answering: the state record's reason. (There was a second, a frame that
/// had waited 500 ms for a ready line: no longer, since a line that does not come is a device
/// starting, busy or held in reset, and silence is rest.)
pub const Reason = enum { no_answer };

/// The header's `kind`: what a record is.
/// xz/docs/mculink/spec/README.md#devmcu-label.
pub const kind_frame: u16 = 0;
pub const kind_state: u16 = 1;
/// A state record's payload: state, reason, two zero bytes.
pub const state_len = 4;
pub const state_answering: u8 = 0;
pub const state_not_answering: u8 = 1;
pub const reason_none: u8 = 0;
/// 1 was the ready line's time-out: retired, never sent, never given to another reason
/// the transfer itself failed
pub const reason_no_answer: u8 = 2;

// errno values dev.c hands back to user space
const EAGAIN = 11;
const EINVAL = 22;
const EOPNOTSUPP = 95;

/// A gated device whose line has stayed asserted this long after a transfer, without going
/// away, has stalled: its firmware drops the line at the frame's last byte, so it has not
/// seen that transfer end. It is clocked once more, counted (`stalls`) and logged; then
/// again after as long, if the line still has not gone away. Never sooner: no spin.
pub const stall_ns: u64 = 500_000_000;

/// When a device transfers.
pub const Pace = struct {
    /// A polled device's period; 0 for a written device or one gated by its ready line.
    period_ns: u64 = 0,
    /// A device framed by its chip select: the least time from a transfer's end to the next
    /// one's start (`Kind.rearm_ns`); 0 for a gated device.
    rearm_ns: u64 = 0,
    /// A written device: it transfers only while a written frame waits.
    written: bool = false,
    line_asserted: bool = false,
    /// A gated device: the line was asserted anew (an asserting edge) since the last
    /// transfer started. Set by the caller before each decision; consumed by it.
    asserted_anew: bool = false,
    /// A gated device: the next assertion may be clocked. True from binding; cleared by a
    /// transfer; set again by seeing the line away or asserted anew. So a device is clocked
    /// once per assertion of its line, on its signal and no timer, and a line that toggles
    /// faster than a transfer gives one transfer, never a queue of them.
    armed: bool = true,
    /// A frame was written and has not gone out yet (a gated device: its line has not come).
    tx_pending: bool = false,
    /// When the pending frame started waiting.
    tx_since_ns: u64 = 0,
    /// When the last transfer started: a polled device's period runs from it, as stock's
    /// timer, re-armed before each transfer, runs from one start to the next.
    last_transfer_ns: ?u64 = null,
    /// When the last transfer ended: a device framed by its chip select is not clocked again
    /// until `rearm_ns` after it, whatever its period says.
    last_end_ns: ?u64 = null,
    /// A gated device: the least time between its transfers, 0 for none (`setGate`). Its
    /// line's assertion still starts each one, but not before `due_ns`.
    gate_ns: u32 = 0,
    /// How `due_ns` runs: a grid, whose marks stand `gate_ns` apart from the first transfer
    /// on, so a late start is made up; or a least interval from the last start.
    grid: bool = false,
    /// When the next transfer may start; null: at once.
    due_ns: ?u64 = null,

    pub const Action = union(enum) {
        /// Transfer now.
        transfer,
        /// Nothing to do until this time, or another event.
        wait: ?u64,
        /// A gated device's line has stayed asserted `stall_ns` since the last transfer
        /// without going away: transfer once more, and count it.
        stalled,
    };

    /// The period of a gated device and its form, from the next transfer on. As they stand
    /// already: nothing changes, the marks neither.
    pub fn setGate(p: *Pace, period_ns: u32, grid: bool) void {
        if (p.gate_ns == period_ns and p.grid == grid) return;
        p.gate_ns = period_ns;
        p.grid = grid;
        p.due_ns = null;
    }

    pub fn decide(p: *Pace, now: u64) Action {
        if (p.period_ns != 0 or p.written) {
            // a written device has nothing to do until a frame is written; it is then clocked
            // once its port is armed again, and the frame's transfer clears `tx_pending`
            if (p.written and !p.tx_pending) return .{ .wait = null };
            const on_period = if (p.period_ns == 0) 0 else if (p.last_transfer_ns) |t| t + p.period_ns else 0;
            const rearmed = if (p.last_end_ns) |t| t + p.rearm_ns else 0;
            const due = @max(on_period, rearmed);
            return if (now >= due) .transfer else .{ .wait = due };
        }
        if (!p.line_asserted or p.asserted_anew) p.armed = true;
        p.asserted_anew = false;
        if (p.line_asserted) {
            if (p.armed) {
                const due = p.due_ns orelse now;
                return if (now >= due) .transfer else .{ .wait = due };
            }
            // asserted since the last transfer and not yet seen away: the device has not
            // dropped its line yet (the mixer and a jog do at the frame's last byte) and its
            // next assertion brings the next decision; or it never will
            const deadline = (p.last_transfer_ns orelse 0) + stall_ns;
            return if (now >= deadline) .stalled else .{ .wait = deadline };
        }
        // the line is not asserted: nothing to do until it is, a frame waiting or not. Its
        // assertion cannot be missed: dev.c reads the line under every decision and every
        // asserting edge runs one, and a binding runs one after its interrupt is requested
        return .{ .wait = null };
    }

    /// A transfer that started at `start` has ended; `sent` is whether it carried the waiting
    /// frame and worked, so the frame has gone out and the slot is free. A gated device then
    /// waits for its line to go away or be asserted anew.
    pub fn transferred(p: *Pace, start: u64, end: u64, sent: bool) void {
        p.last_transfer_ns = start;
        p.last_end_ns = end;
        p.armed = false;
        if (sent) p.tx_pending = false;
        if (p.gate_ns != 0) p.due_ns = p.nextDue(start);
    }

    /// A grid: the first mark after `start`, which has had every mark up to it. The marks are
    /// counted in 32 bits, which the kernel divides; past them (4 s) they begin again at
    /// `start`.
    fn nextDue(p: *const Pace, start: u64) u64 {
        const mark = p.due_ns orelse start;
        if (!p.grid or start < mark or start - mark > 0xffff_ffff) return start + p.gate_ns;
        const passed = @as(u32, @intCast(start - mark)) / p.gate_ns;
        return mark + (@as(u64, passed) + 1) * p.gate_ns;
    }
};

/// Received frames, oldest first. Each slot is a whole record (header and frame), so a read
/// is one copy.
pub const Queue = struct {
    records: [queue_frames * (header_len + max_frame)]u8 = undefined,
    record_len: usize,
    head: u64 = 0, // records ever queued
    tail: u64 = 0, // records ever read, dropped or passed over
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

    /// Pass over every frame queued: the next one read is the next one queued, its number the
    /// count of all queued before it.
    pub fn passOver(q: *Queue) void {
        q.tail = q.head;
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
    erp: bool = false,
    /// The mixer, a jog: byte 0 of a frame of zeros with the standby request (`Kind`); 0 for
    /// a kind without one.
    standby_byte0: u8 = 0,
    /// The mixer, a jog: its last good reply says "standby prepared".
    standby_prepared: bool = false,
    /// The standby request stands (`standby`): no written frame replaces it.
    standby_asked: bool = false,
    /// Where the frame's counter is (`Kind.counter_at`), 0 for none.
    counter_at: usize = 0,
    /// A file is open for writing on the node: a producer holds it, and the counter moves.
    held: bool = false,
    /// The counter as last sent, and whether any frame has carried one yet.
    counter: u16 = 0,
    counted: bool = false,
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
    /// The power controller: the fields its frame is composed from (`setErp`).
    /// `lights_set`: the program has set a state of its own since it opened the node, so the
    /// mute call leaves the lights alone.
    state: ErpState = ErpState.unheld,
    /// When a transfer first carried the state's frame; null until one has.
    state_sent_ns: ?u64 = null,
    /// The mute's release request in the frame the transfer on the bus carries (null: that
    /// transfer carries no frame of the running state: none, or the last frame), and the
    /// mute as the controller times it (`Mute`).
    sent_mute_off: ?bool = null,
    mute: Mute = .{},
    lights_set: bool = false,
    /// Why the device is not answering; it is answering when there is no reason.
    reason: ?Reason = null,
    /// When the state last changed, and how many frames had been queued by then: the state
    /// record is read after those and before any later one.
    state_since_ns: u64 = 0,
    state_at: u64 = 0,
    /// What the reader knows: nothing since the node was last opened, or the state it read.
    /// (Every field's default is zero or false, so the table of links is in the kernel's bss.)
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
    /// A gated device clocked again because its line stayed asserted `stall_ns` after a
    /// transfer without going away (`Pace.Action.stalled`): how many times, and whether the
    /// last step did so (taken and cleared by `mculink_link_step`, which tells dev.c to log).
    stalls: u64 = 0,
    stalled: bool = false,

    pub fn init(l: *Link, kind: Kind, now: u64) void {
        l.* = .{
            .used = true,
            .read_len = kind.read_len,
            .write_len = kind.write_len,
            .check_len = kind.check_len,
            .erp = kind.erp,
            .standby_byte0 = kind.standby_byte0,
            .counter_at = kind.counter_at,
            .pace = .{ .period_ns = kind.period_ns, .rearm_ns = kind.rearm_ns, .written = kind.written },
            .queue = .{ .record_len = header_len + kind.read_len },
            .state_since_ns = now,
            .deliver_next = true,
        };
        // the power controller is sent a frame it accepts from the first transfer: the mute's
        // release not requested, the lights dark
        if (l.erp) l.setErp(ErpState.unheld, now);
    }

    /// The power controller's state becomes `state`: its frame is composed and is what is
    /// sent from the next transfer, in place of whatever stood before. Until a transfer has
    /// carried it the node is not writable, as after a write: a program that waits for
    /// `writable` knows the state has gone out.
    pub fn setErp(l: *Link, state: ErpState, now: u64) void {
        l.state = state;
        l.state.mute_off = @intFromBool(state.mute_off != 0);
        l.state.standby_light = @intFromBool(state.standby_light != 0);
        if (state.light_level == 0) l.state.light_level = light_level_stock;
        l.state.reserved = 0;
        l.state_sent_ns = null;
        erpFrame(&l.state, l.tx[0..erp_frame_len]);
        l.written = true;
        l.pace.tx_since_ns = now;
        l.pace.tx_pending = true;
    }

    /// The last file open for writing was closed, by a program that stopped or one that
    /// died. The power controller goes back to the state the driver holds by itself; every
    /// other kind keeps being sent the frame last written (zeros are a frame no
    /// microcontroller accepts).
    pub fn released(l: *Link, now: u64) void {
        l.held = false;
        if (!l.erp) return;
        l.lights_set = false;
        l.setErp(ErpState.unheld, now);
    }

    /// The device answers, or does not for this reason: a change is one state record for
    /// the reader, after the frames queued before it.
    fn setReason(l: *Link, want: ?Reason, now: u64) void {
        if (l.reason == want) return;
        l.reason = want;
        l.state_since_ns = now;
        l.state_at = l.queue.head;
    }

    /// The node was opened for reading: its reader starts from the present. It is told the
    /// state before anything else, what was queued before is passed over, and the next good
    /// reply is queued even if it is the one queued last.
    pub fn opened(l: *Link) void {
        l.queue.passOver();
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
    /// or asked for by `askMute`, or zeros before either; clocked for the longer of the two
    /// lengths.
    pub fn step(l: *Link, now: u64, line: bool, tx_out: []u8) Step {
        l.pace.line_asserted = line;
        const action = l.pace.decide(now);
        switch (action) {
            .transfer, .stalled => {
                if (action == .stalled) {
                    l.stalls += 1;
                    l.stalled = true;
                }
                if (l.realign != 0 and !l.powering_off) {
                    const k = l.realign;
                    l.realign = 0;
                    return .{ .realign = k };
                }
                l.sent_mute_off = null;
                if (l.powering_off) {
                    @memset(tx_out[0..l.write_len], 0);
                    tx_out[mute_off_at] = 1;
                    tx_out[power_down_at] = power_down;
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
                if (l.written) {
                    @memcpy(tx_out[0..l.write_len], l.tx[0..l.write_len]);
                    if (!l.erp) l.stamp(tx_out[0..l.write_len]);
                }
                if (l.erp and l.written) l.sent_mute_off = l.tx[mute_off_at] & 1 != 0;
                return .{ .transfer = n };
            },
            .wait => |wake| return .{ .idle = wake },
        }
    }

    /// What `done` tells its caller.
    pub const Done = struct {
        /// The power switch moved (or was read for the first time): see `switch_on`.
        switch_changed: bool = false,
        /// The switch went back on after the driver read it off (a KEY_POWER press was sent)
        /// and before the kernel began powering off: the controller, waiting 100 s for the
        /// power-down since the switch went off, gives itself the power-down 3 to 4 ms after
        /// the switch goes on, cuts the supply 318 ms after that and starts the machine again
        /// 1.67 s after, from a hard reset with nothing unmounted (power-controller.md, "The
        /// switch goes back on during that wait"). Not at the first reading after binding:
        /// that is no change.
        back_on_in_wait: bool = false,
        /// The power controller's mute opened, by its firmware's timing (`Mute`).
        mute_opened: bool = false,
        /// The power controller took the mute's release with this transfer's frame: it opens
        /// `mute_release_ns` later whatever follows, a warm restart included.
        mute_taken: bool = false,
    };

    /// The transfer `step` asked for ended at `after`. `ok` is whether it worked; `rx` is
    /// what came back; `start` is when it started and `edge` when the line was asserted
    /// (0 if it was not since the last transfer).
    pub fn done(l: *Link, ok: bool, rx: []const u8, start: u64, edge: u64, after: u64) Done {
        // the waiting frame has gone out only if this transfer carried it and worked; a frame
        // written during the transfer, or one whose transfer failed, still waits
        l.pace.transferred(start, after, ok and l.carrying);
        if (ok and l.carrying and l.erp and l.state_sent_ns == null) l.state_sent_ns = after;
        l.carrying = false;
        const sent_mute_off = l.sent_mute_off;
        l.sent_mute_off = null;
        // the mute's time is read on every transfer of the power controller, which is polled
        // every 2 ms whether its transfers work or not
        const mute_opened = l.erp and l.mute.due(after);
        if (!ok) {
            l.errors += 1;
            l.setReason(.no_answer, after);
            return .{ .mute_opened = mute_opened };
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
            // a device framed by its chip select that passes at the same slip, replies in a
            // row: realign it
            if (l.pace.rearm_ns != 0) {
                const k = slipOf(reply, l.check_len);
                l.slip_run = if (k != 0 and k == l.slip) l.slip_run +| 1 else @intFromBool(k != 0);
                l.slip = k;
                if (l.slip_run >= slip_replies and (l.realigns == 0 or after -| l.realigned_ns >= realign_gap_ns)) {
                    l.realign = k;
                    l.slip_run = 0;
                }
            }
            return .{ .mute_opened = mute_opened };
        }
        l.slip = 0;
        l.slip_run = 0;
        var result: Done = .{ .mute_opened = mute_opened };
        // a reply that passes its check: the controller's port was armed for this transfer
        // and it took the frame, at the transfer's end
        if (l.erp) if (sent_mute_off) |req| {
            result.mute_taken = l.mute.received(req, after);
        };
        if (l.standby_byte0 != 0) l.standby_prepared = reply[0] & standby_bit != 0;
        if (l.erp) {
            const on = reply[switch_at] & switch_bit != 0;
            result.switch_changed = l.switch_on == null or l.switch_on.? != on;
            result.back_on_in_wait = on and l.switch_on == false and !l.powering_off;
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
    /// by the next slipped replies). It is one word of a few bits, so its end stands for its
    /// start in the period.
    pub fn realigned(l: *Link, ok: bool, after: u64) void {
        l.pace.transferred(after, after, false);
        if (!ok) {
            l.errors += 1;
            return;
        }
        l.realigns += 1;
        l.realigned_ns = after;
    }

    pub const Write = enum { taken, wrong_length, busy, composed };

    /// The program wrote a frame: taken, not exactly the write length, or refused because the
    /// frame written before it has not gone out yet. The power controller takes no written
    /// frame at all: its frame is composed from the fields of `setErp`, so that no program
    /// can send it the bytes that start its firmware update or block its power-down; that
    /// refusal comes first, whatever the length. A frame of the wrong length is not read. Once
    /// the standby request stands (the kernel is powering off) every write is refused as busy:
    /// a program's frame would take the request away, and a jog would light again.
    pub fn write(l: *Link, frame: []const u8, now: u64) Write {
        if (l.erp) return .composed;
        if (frame.len != l.write_len) return .wrong_length;
        if (l.pace.tx_pending or l.standby_asked) return .busy;
        @memcpy(l.tx[0..l.write_len], frame);
        l.pace.tx_since_ns = now;
        l.pace.tx_pending = true;
        l.written = true;
        return .taken;
    }

    /// The program's call for the machine's outputs (the power controller only). Up: bMuteOff
    /// set, the mute's release requested, and, for a program that has set no state of its
    /// own, the lights of stock's settled frame, so that what is sent is that frame byte for
    /// byte. Down: bMuteOff cleared, the release request taken back, and for such a program
    /// the dark lights of the unheld state. Down closes nothing: the firmware has no request
    /// to mute, and once it has released the mute nothing in a frame closes it again, only
    /// its own power-down does.
    /// False if this is not the power controller.
    pub fn askMute(l: *Link, up: bool, now: u64) bool {
        if (!l.erp) return false;
        var s = l.state;
        s.mute_off = @intFromBool(up);
        if (!l.lights_set) s.lights = if (up) lights_stock_settled else ErpState.unheld.lights;
        l.setErp(s, now);
        return true;
    }

    /// What was asked of the outputs and whether the controller has it: bit 0 bMuteOff as
    /// it stands (1: the mute's release requested); bit 1 set once a transfer has carried the
    /// frame; bit 2 the mute open, by the controller's own timing (`Mute`: a release 2 s after
    /// the request and not before 10 s from its start; once open, a request taken back closes
    /// nothing, only its power-down does); bit 3 this boot followed a warm reset, the
    /// controller's state carried over (bit 2 then as the last run left it). Bits 2 and 3 are
    /// right from binding, before any call or transfer.
    pub fn muteState(l: *const Link) u8 {
        return l.state.mute_off | (@as(u8, @intFromBool(l.state_sent_ns != null)) << 1) |
            (@as(u8, @intFromBool(l.mute.open)) << 2) | (@as(u8, @intFromBool(l.mute.warm)) << 3);
    }

    /// Whether the waiting mute call with value `v` may return: 0 or 1, once a transfer has
    /// carried the state (the node writable again); 2, once the mute is open.
    pub fn muteWaited(l: *const Link, v: u32) bool {
        return if (v == 2) l.mute.open else l.writable();
    }

    /// The machine's power is about to go (the mixer and the jogs only): the frame last
    /// written is sent with the standby request in byte 0 and its check stamped again, or, if
    /// no program ever wrote one, a frame of zeros with stock's byte 0 and its check (a frame
    /// whose check fails is dropped whole, so zeros alone ask nothing). The frame's counter and
    /// records are left as they are: the mixer reads byte 0 whether or not its counter has
    /// moved, and a jog reads its header whatever its records' sequences. False for a kind
    /// without the request.
    pub fn standby(l: *Link, now: u64) bool {
        if (l.standby_byte0 == 0) return false;
        if (!l.written) {
            @memset(l.tx[0..l.write_len], 0);
            l.tx[0] = l.standby_byte0;
        } else l.tx[0] |= standby_bit;
        // its counter and check are stamped on the way out, as every frame's
        l.written = true;
        l.standby_asked = true;
        l.pace.tx_since_ns = now;
        l.pace.tx_pending = true;
        return true;
    }

    /// The counter and the check of a frame on its way to the wire (`out`, the frame last
    /// written): the driver's, not the program's, whose bytes there are overwritten. The
    /// counter (a kind with one) is 1 on the first transfer that carries content after
    /// binding and moves by one on every transfer that carries content while a producer holds
    /// the node (`held`), wrapping to 0; with no producer the frame goes out exactly as it last
    /// went, its counter standing, as stock's wire does when its program has stopped
    /// (notes/write-ring.md). The check: CRC-16/X-25 over all but the last four bytes, high
    /// byte first, then two zeros.
    fn stamp(l: *Link, out: []u8) void {
        if (l.counter_at != 0) {
            if (l.held or !l.counted) {
                l.counter +%= 1;
                l.counted = true;
            }
            out[l.counter_at] = @truncate(l.counter >> 8);
            out[l.counter_at + 1] = @truncate(l.counter);
        }
        const n = out.len;
        const c = crc16(out[0 .. n - 4]);
        out[n - 4] = @truncate(c >> 8);
        out[n - 3] = @truncate(c);
        out[n - 2] = 0;
        out[n - 1] = 0;
    }

    /// The counter as last sent; null for a kind whose frame has none, or before any frame
    /// carried one.
    pub fn counterSent(l: *const Link) ?u16 {
        return if (l.counter_at == 0 or !l.counted) null else l.counter;
    }

    /// The program's state call: every field at once. False if this is not the power
    /// controller.
    pub fn erpSet(l: *Link, state: *const ErpState, now: u64) bool {
        if (!l.erp) return false;
        l.lights_set = true;
        l.setErp(state.*, now);
        return true;
    }

    /// Whether a write would be taken now (never again once the standby request stands: a
    /// blocking writer then sleeps until the power goes).
    pub fn writable(l: *const Link) bool {
        return !l.pace.tx_pending and !l.standby_asked;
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
    if (kind.erp and (kind.read_len <= switch_at or kind.write_len <= power_down_at + 4)) return -EINVAL;
    links[index].init(kind.*, now);
    return 0;
}

/// The node was opened for reading.
export fn mculink_link_opened(index: u32) void {
    const l = slot(index) orelse return;
    l.opened();
}

/// A gated device's period, 0 for none, as a grid or a least interval (`Pace.setGate`); for
/// any other device nothing.
export fn mculink_link_gate(index: u32, period_ns: u32, grid: bool) void {
    const l = slot(index) orelse return;
    l.pace.setGate(period_ns, grid);
}

/// It was unbound.
export fn mculink_link_remove(index: u32) void {
    const l = slot(index) orelse return;
    l.used = false;
}

/// More than 0: transfer that many bytes now, from `tx_out`. Less than 0: clock that many
/// bits alone (one word, zeros out), then call `mculink_link_realigned`. 0: do not;
/// `wake_ns` is how long until this wants to be called again without an event, or -1.
/// `line`: the ready line is asserted now; `anew`: it was asserted anew (an asserting edge)
/// since the last transfer started. `stalled`: this transfer is one for a stalled line.
export fn mculink_link_step(index: u32, now: u64, line: bool, anew: bool, tx_out: [*]u8, wake_ns: *i64, stalled: *bool) c_int {
    wake_ns.* = -1;
    stalled.* = false;
    const l = slot(index) orelse return 0;
    l.pace.asserted_anew = anew;
    defer {
        stalled.* = l.stalled;
        l.stalled = false;
    }
    switch (l.step(now, line, tx_out[0..max_frame])) {
        .transfer => |n| return @intCast(n),
        .realign => |k| return -@as(c_int, k),
        .idle => |wake| {
            if (wake) |at| wake_ns.* = @intCast(@max(at -| now, 1));
            return 0;
        },
    }
}

/// The transfer ended. Bit 0: the power switch moved or was read for the first time; bit 1:
/// it went back on during the controller's wait for the power-down (`Done.back_on_in_wait`);
/// bit 2: the controller's mute opened (`Done.mute_opened`); bit 3: the controller took the
/// mute's release (`Done.mute_taken`).
export fn mculink_link_done(index: u32, ok: bool, rx: [*]const u8, start: u64, edge: u64, after: u64) c_int {
    const l = slot(index) orelse return 0;
    const d = l.done(ok, rx[0..max_frame], start, edge, after);
    return @as(c_int, @intFromBool(d.switch_changed)) | (@as(c_int, @intFromBool(d.back_on_in_wait)) << 1) |
        (@as(c_int, @intFromBool(d.mute_opened)) << 2) | (@as(c_int, @intFromBool(d.mute_taken)) << 3);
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
    if (!l.erp) return false;
    l.powering_off = true;
    return true;
}

/// The program's call for the outputs: 0, or -EINVAL if this is not the power controller.
export fn mculink_link_mute(index: u32, up: bool, now: u64) c_int {
    const l = slot(index) orelse return -EINVAL;
    return if (l.askMute(up, now)) 0 else -EINVAL;
}

/// What was asked of the outputs (bit 0, bMuteOff), whether a transfer has carried it (bit 1),
/// the mute open (bit 2) and a warm start (bit 3): `Link.muteState`; -1 if this is not the
/// power controller.
export fn mculink_link_mute_state(index: u32) c_int {
    const l = slot(index) orelse return -1;
    return if (l.erp) l.muteState() else -1;
}

/// Whether the waiting mute call with value `v` (0, 1 or 2) may return: `Link.muteWaited`.
export fn mculink_link_mute_waited(index: u32, v: u32) bool {
    const l = slot(index) orelse return true;
    return l.muteWaited(v);
}

/// The power controller's mute at binding (`Mute.start`): a warm start or a cold one, whether
/// the last run saw the mute open, how long before the kernel's clock zero the resets were
/// released. Called once after `mculink_link_add`, before the node exists. 0, or -EINVAL if
/// this is not the power controller.
export fn mculink_link_mute_start(index: u32, warm: bool, released: bool, before_ns: u64) c_int {
    const l = slot(index) orelse return -EINVAL;
    if (!l.erp) return -EINVAL;
    l.mute = Mute.start(warm, released, before_ns);
    return 0;
}

/// The program's state call on the power controller: 0, or -EINVAL if this is another kind
/// or a field is out of range.
export fn mculink_link_erp_set(index: u32, state: *const ErpState, now: u64) c_int {
    const l = slot(index) orelse return -EINVAL;
    if (state.mute_off > 1 or state.standby_light > 1 or state.light_level > light_level_most or state.reserved != 0) return -EINVAL;
    return if (l.erpSet(state, now)) 0 else -EINVAL;
}

/// The power controller's state as it stands: 0, or -EINVAL if this is another kind.
export fn mculink_link_erp_get(index: u32, out: *ErpState) c_int {
    const l = slot(index) orelse return -EINVAL;
    if (!l.erp) return -EINVAL;
    out.* = l.state;
    return 0;
}

/// The machine's power is about to go: the mixer is sent its standby request. Returns
/// whether this device is the mixer.
export fn mculink_link_standby(index: u32, now: u64) bool {
    const l = slot(index) orelse return false;
    return l.standby(now);
}

/// Whether the last good reply of a kind with the standby request said "standby prepared".
export fn mculink_link_standby_prepared(index: u32) bool {
    const l = slot(index) orelse return false;
    return l.standby_byte0 != 0 and l.standby_prepared;
}

/// A file was opened for writing on the node, the first one: a producer holds it, and the
/// frames' counter moves.
export fn mculink_link_held(index: u32) void {
    const l = slot(index) orelse return;
    l.held = true;
}

/// The counter as last sent, or -1 for a kind whose frame has none or before any frame
/// carried one.
export fn mculink_link_counter(index: u32) c_int {
    const l = slot(index) orelse return -1;
    return if (l.counterSent()) |c| c else -1;
}

/// The last file open for writing on the node was closed.
export fn mculink_link_released(index: u32, now: u64) void {
    const l = slot(index) orelse return;
    l.released(now);
}

/// A write from user space: -EOPNOTSUPP on the power controller, whose frame is composed,
/// whatever the length; else 0, -EINVAL if it is not exactly one frame (its bytes then not
/// read: `len` may pass the buffer), or -EAGAIN while the frame written before it waits.
export fn mculink_link_write(index: u32, frame: [*]const u8, len: u32, now: u64) c_int {
    const l = slot(index) orelse return -EINVAL;
    return switch (l.write(frame[0..len], now)) {
        .taken => 0,
        .wrong_length => -EINVAL,
        .busy => -EAGAIN,
        .composed => -EOPNOTSUPP,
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

/// transfers, errors, dropped, replies whose check failed, realignments of a slipped device,
/// stalls of a gated device's line.
export fn mculink_link_counters(index: u32, out: *[6]u64) void {
    out.* = .{ 0, 0, 0, 0, 0, 0 };
    const l = slot(index) orelse return;
    out.* = .{ l.transfers, l.errors, l.dropped, l.bad_check, l.realigns, l.stalls };
}

// ---- tests ----------------------------------------------------------------------------------

const testing = @import("std").testing;
const ms: u64 = 1_000_000;

const erp: Kind = .{ .read_len = 36, .write_len = 116, .check_len = 32, .period_ns = 2 * ms, .rearm_ns = 1 * ms, .erp = true, .standby_byte0 = 0 };
const panel: Kind = .{ .read_len = 20, .write_len = 20, .check_len = 16, .period_ns = 0, .rearm_ns = 2 * ms, .erp = false, .standby_byte0 = 0, .written = true };
/// A polled kind with the panel's lengths and no power controller's composed frame: the pacing
/// alone.
const polled: Kind = .{ .read_len = 20, .write_len = 20, .check_len = 16, .period_ns = 2 * ms, .rearm_ns = 1 * ms, .erp = false, .standby_byte0 = 0 };
const mixer: Kind = .{ .read_len = 56, .write_len = 96, .check_len = 52, .period_ns = 0, .erp = false, .standby_byte0 = mixer_standby_byte0, .counter_at = 8 };
const jog: Kind = .{ .read_len = 24, .write_len = 148, .check_len = 20, .period_ns = 0, .erp = false, .standby_byte0 = jog_standby_byte0, .counter_at = 78 };

/// What the driver puts on the wire for a written frame: the frame with the link's counter as
/// last sent (a kind with one) and the check stamped.
fn expectOnWire(l: *const Link, frame: []const u8, tx: []const u8) !void {
    var want: [max_frame]u8 = undefined;
    const n = frame.len;
    @memcpy(want[0..n], frame);
    if (l.counter_at != 0) {
        want[l.counter_at] = @truncate(l.counter >> 8);
        want[l.counter_at + 1] = @truncate(l.counter);
    }
    const c = crc16(want[0 .. n - 4]);
    want[n - 4] = @truncate(c >> 8);
    want[n - 3] = @truncate(c);
    want[n - 2] = 0;
    want[n - 1] = 0;
    try testing.expectEqualSlices(u8, want[0..n], tx[0..n]);
}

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
    l.init(erp, 0);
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

test "a gated device does nothing while idle; its line starts a transfer; no second one while the line stays asserted" {
    var g: Pace = .{};
    try testing.expectEqual(Pace.Action{ .wait = null }, g.decide(0));
    g.line_asserted = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(5 * ms));
    g.transferred(5 * ms, 5 * ms, false);
    // the line still asserted just after (the mixer drops it 13 to 81 us later): no
    // transfer, at no time short of the stall, however often it is asked
    for ([_]u64{ 5 * ms, 5 * ms + 10_000, 6 * ms, 100 * ms, 504 * ms }) |t|
        try testing.expectEqual(Pace.Action{ .wait = 5 * ms + stall_ns }, g.decide(t));
}

test "a gated device: one transfer per assertion of its line, seen away or asserted anew" {
    var g: Pace = .{};
    var n: usize = 0;
    var t: u64 = 0;
    // seen away by a level read, then asserted: one transfer each cycle
    for (0..10) |_| {
        g.line_asserted = true;
        if (g.decide(t) == .transfer) {
            n += 1;
            g.transferred(t + 400_000, t + 400_000, false);
        }
        try testing.expect(g.decide(t + 400_000) != .transfer);
        g.line_asserted = false;
        try testing.expectEqual(Pace.Action{ .wait = null }, g.decide(t + 420_000));
        t += 450_000;
    }
    try testing.expectEqual(@as(usize, 10), n);
    // away and back too fast for a level read to see: the asserting edge arms it, once
    g.line_asserted = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(t));
    g.transferred(t, t, false);
    try testing.expect(g.decide(t) != .transfer);
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(t + 1));
    g.transferred(t + 1, t + 1, false);
    // a line that toggled many times during that transfer is one edge flag: one transfer,
    // never a queue of them
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(t + 2));
    g.transferred(t + 2, t + 2, false);
    try testing.expect(g.decide(t + 3) != .transfer);
    try testing.expect(g.decide(t + 4) != .transfer);
}

test "a gated line that never goes away after a transfer stalls: clocked once more after stall_ns, counted, never sooner" {
    var l: Link = .{};
    l.init(mixer, 0);
    var tx: [max_frame]u8 = undefined;
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(ms, true, &tx));
    _ = l.done(true, &replyOf(mixer, 8), ms, 0, 2 * ms);
    // asked again and again with the line held: idle until the stall, counted from
    // the transfer's start: no transfer, no spin
    for ([_]u64{ 2 * ms, 3 * ms, 100 * ms, ms + stall_ns - 1 }) |t|
        try testing.expectEqual(Link.Step{ .idle = ms + stall_ns }, l.step(t, true, &tx));
    try testing.expectEqual(@as(u64, 0), l.stalls);
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(ms + stall_ns, true, &tx));
    try testing.expectEqual(@as(u64, 1), l.stalls);
    try testing.expect(l.stalled);
    _ = l.done(true, &replyOf(mixer, 8), ms + stall_ns, 0, 2 * ms + stall_ns);
    // and again only after as long
    try testing.expectEqual(Link.Step{ .idle = ms + 2 * stall_ns }, l.step(3 * ms + stall_ns, true, &tx));
    try testing.expectEqual(@as(u64, 1), l.stalls);
    // the line goes away and comes back: a transfer at once, no stall counted
    _ = l.step(4 * ms + stall_ns, false, &tx);
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(4 * ms + stall_ns, true, &tx));
    try testing.expectEqual(@as(u64, 1), l.stalls);
}

/// A gated device's transfer on its line's assertion at `t`, which its pace allows now.
fn assertedAndClocked(g: *Pace, t: u64) !void {
    g.line_asserted = true;
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(t));
    g.transferred(t, t + 400_000, false);
}

test "a gated device with a period: an assertion before it is due waits for it and is no stall, in either form" {
    for ([_]bool{ false, true }) |grid| {
        var g: Pace = .{};
        g.setGate(ms, grid);
        try assertedAndClocked(&g, 5 * ms);
        // the line back 0.45 ms after the start: spaced, however often it is asked
        g.asserted_anew = true;
        for ([_]u64{ 5_450_000, 5_700_000, 6 * ms - 1 }) |t|
            try testing.expectEqual(Pace.Action{ .wait = 6 * ms }, g.decide(t));
        try testing.expectEqual(Pace.Action.transfer, g.decide(6 * ms));
        // a line not asserted when it is due: nothing until it is, then at once
        g.transferred(6 * ms, 6_400_000, false);
        g.line_asserted = false;
        try testing.expectEqual(Pace.Action{ .wait = null }, g.decide(7 * ms));
        g.line_asserted = true;
        try testing.expectEqual(Pace.Action.transfer, g.decide(7_300_000));
        // and one that never goes away still stalls
        g.transferred(7_300_000, 7_700_000, false);
        try testing.expectEqual(Pace.Action{ .wait = 7_300_000 + stall_ns }, g.decide(9 * ms));
        try testing.expectEqual(Pace.Action.stalled, g.decide(7_300_000 + stall_ns));
    }
}

test "a grid makes up a late start, a least interval does not" {
    var grid: Pace = .{};
    var least: Pace = .{};
    grid.setGate(ms, true);
    least.setGate(ms, false);
    for ([_]*Pace{ &grid, &least }) |g| {
        try assertedAndClocked(g, 5 * ms);
        try assertedAndClocked(g, 6_300_000); // 0.3 ms late
        g.asserted_anew = true;
    }
    try testing.expectEqual(Pace.Action{ .wait = 7 * ms }, grid.decide(6_800_000));
    try testing.expectEqual(Pace.Action{ .wait = 7_300_000 }, least.decide(6_800_000));
}

test "a grid's marks passed while the line is away allow one transfer, not one each, and stand where they were" {
    var g: Pace = .{};
    g.setGate(ms, true);
    try assertedAndClocked(&g, 5 * ms);
    try assertedAndClocked(&g, 8_600_000); // over the marks at 6, 7 and 8 ms
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action{ .wait = 9 * ms }, g.decide(8_700_000));
    try assertedAndClocked(&g, 9 * ms);
    // exactly on a mark is that mark's
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action{ .wait = 10 * ms }, g.decide(9_500_000));
    // away for longer than 32 bits of nanoseconds (a jog's 6 s): the marks begin again there
    try assertedAndClocked(&g, 6_009_300_000);
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action{ .wait = 6_010_300_000 }, g.decide(6_009_800_000));
}

test "a gated device's period changed on the way holds from the next transfer; 0 is none; set again as it is, it moves nothing" {
    var g: Pace = .{};
    g.setGate(2 * ms, true);
    try assertedAndClocked(&g, 5 * ms);
    g.setGate(2 * ms, true);
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action{ .wait = 7 * ms }, g.decide(5_500_000));
    g.setGate(0, true);
    try testing.expectEqual(Pace.Action.transfer, g.decide(5_500_000));
    g.transferred(5_500_000, 5_900_000, false);
    try assertedAndClocked(&g, 5_950_000);
    // the other form alone is a change too
    g.setGate(ms, true);
    try assertedAndClocked(&g, 6 * ms);
    g.setGate(ms, false);
    try assertedAndClocked(&g, 6_500_000);
    g.asserted_anew = true;
    try testing.expectEqual(Pace.Action{ .wait = 7_500_000 }, g.decide(7 * ms));
}

test "the form asked for through the driver's calls is the one the device runs at" {
    var tx: [max_frame]u8 = undefined;
    var wake: i64 = 0;
    var stalled = false;
    const reply = replyOf(mixer, 8);
    for ([_]bool{ true, false }, [_]i64{ 200_000, 500_000 }) |grid, left| {
        try testing.expectEqual(0, mculink_link_add(0, &mixer, 0));
        defer mculink_link_remove(0);
        mculink_link_gate(0, ms, grid);
        for ([_]u64{ ms, 2_300_000 }) |t| { // the second 0.3 ms late
            try testing.expectEqual(96, mculink_link_step(0, t, true, true, &tx, &wake, &stalled));
            _ = mculink_link_done(0, true, &reply, t, 0, t + 400_000);
        }
        try testing.expectEqual(0, mculink_link_step(0, 2_800_000, true, true, &tx, &wake, &stalled));
        try testing.expectEqual(left, wake); // to the mark at 3 ms, or to 3.3 ms
    }
}

test "a frame written to a paced gated device goes out with the next transfer its period allows" {
    var l: Link = .{};
    l.init(mixer, 0);
    var tx: [max_frame]u8 = undefined;
    l.pace.setGate(2 * ms, true);
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(ms, true, &tx));
    _ = l.done(true, &replyOf(mixer, 8), ms, 0, ms + 400_000);
    _ = l.step(ms + 410_000, false, &tx);
    l.pace.tx_pending = true;
    try testing.expectEqual(Link.Step{ .idle = 3 * ms }, l.step(ms + 500_000, true, &tx));
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(3 * ms, true, &tx));
    _ = l.done(true, &replyOf(mixer, 8), 3 * ms, 0, 3 * ms + 400_000);
    try testing.expect(!l.pace.tx_pending);
}

test "a polled device transfers at once and then every period, line or no line" {
    var p: Pace = .{ .period_ns = 2 * ms };
    try testing.expectEqual(Pace.Action.transfer, p.decide(7 * ms));
    p.transferred(7 * ms, 7 * ms, false);
    try testing.expectEqual(Pace.Action{ .wait = 9 * ms }, p.decide(8 * ms));
    try testing.expectEqual(Pace.Action.transfer, p.decide(9 * ms));
}

test "a polled device is not clocked again until rearm_ns after a transfer's end, even when its period is due sooner" {
    var p: Pace = .{ .period_ns = 2 * ms, .rearm_ns = 1 * ms };
    try testing.expectEqual(Pace.Action.transfer, p.decide(10 * ms));
    // the transfer waited for the shared bus: started at 10 ms by the record, ended at 11.8 ms
    p.transferred(10 * ms, 11_800_000, false);
    // the period is due at 12 ms; the device is armed again only from 12.8 ms
    try testing.expectEqual(Pace.Action{ .wait = 12_800_000 }, p.decide(12 * ms));
    try testing.expectEqual(Pace.Action.transfer, p.decide(12_800_000));
    // an ordinary transfer: the period decides
    p.transferred(12_800_000, 13_420_000, false);
    try testing.expectEqual(Pace.Action{ .wait = 14_800_000 }, p.decide(13_500_000));
}

test "a polled device's period runs from a transfer's start, as stock's: a 1 ms transfer is followed by the next 2 ms after the first began" {
    var l: Link = .{};
    l.init(polled, 0);
    var tx: [max_frame]u8 = undefined;
    try testing.expectEqual(Link.Step{ .transfer = 20 }, l.step(10 * ms, false, &tx));
    _ = l.done(true, &replyOf(polled, 1), 10 * ms, 0, 11 * ms);
    try testing.expectEqual(Link.Step{ .idle = 12 * ms }, l.step(11 * ms, false, &tx));
    try testing.expectEqual(Link.Step{ .transfer = 20 }, l.step(12 * ms, false, &tx));
}

test "a written device does nothing until a frame is written, then transfers it once, not sooner than rearm_ns after the last transfer ended" {
    var l: Link = .{};
    l.init(panel, 0);
    var tx: [max_frame]u8 = undefined;
    // bound, opened, read: the state and nothing else; no transfer however long it waits
    var out: [header_len + 20]u8 = undefined;
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    for ([_]u64{ 0, ms, 100 * ms, 10_000 * ms }) |t| try testing.expectEqual(Link.Step{ .idle = null }, l.step(t, false, &tx));
    try testing.expect(l.writable());
    // a frame written: not writable until it has gone out, then one transfer, at once (no
    // transfer before it)
    var frame: [20]u8 = @splat(0xa5);
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 20 * ms));
    try testing.expect(!l.writable());
    try testing.expectEqual(Link.Step{ .transfer = 20 }, l.step(20 * ms, false, &tx));
    try expectOnWire(&l, &frame, tx[0..20]);
    _ = l.done(true, &replyOf(panel, 1), 20 * ms, 0, 20_300_000);
    try testing.expect(l.writable());
    // gone out: nothing more, though the frame stays the frame last written
    for ([_]u64{ 21 * ms, 23 * ms, 1_000 * ms }) |t| try testing.expectEqual(Link.Step{ .idle = null }, l.step(t, false, &tx));
    // the reply of that transfer is the one record
    try testing.expectEqual(Link.Read{ .record = 36 }, l.read(&out));
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    // a second frame written soon after: it waits until the port is armed again, rearm_ns from
    // the end of the transfer before
    frame[0] = 0x5a;
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 21 * ms));
    try testing.expectEqual(Link.Step{ .idle = 22_300_000 }, l.step(21 * ms, false, &tx));
    try testing.expectEqual(Link.Step{ .transfer = 20 }, l.step(22_300_000, false, &tx));
    // a transfer that failed carries the frame again with the next, after rearm_ns
    _ = l.done(false, &replyOf(panel, 1), 22_300_000, 0, 22_500_000);
    try testing.expect(!l.writable());
    try testing.expectEqual(Link.Step{ .idle = 24_500_000 }, l.step(23 * ms, false, &tx));
    try testing.expectEqual(Link.Step{ .transfer = 20 }, l.step(24_500_000, false, &tx));
    _ = l.done(true, &replyOf(panel, 2), 24_500_000, 0, 24_800_000);
    try testing.expect(l.writable());
    try testing.expectEqual(Link.Step{ .idle = null }, l.step(30 * ms, false, &tx));
}

test "a frame written to a gated device waits for its line, with no timer and no change of state, however long" {
    var g: Pace = .{ .tx_pending = true, .tx_since_ns = ms };
    for ([_]u64{ ms, 501 * ms, 10_000 * ms, 100_000 * ms }) |t| try testing.expectEqual(Pace.Action{ .wait = null }, g.decide(t));
    // its line at last: clocked at once
    g.line_asserted = true;
    try testing.expectEqual(Pace.Action.transfer, g.decide(100_001 * ms));
    g.transferred(100_001 * ms, 100_001 * ms, true);
    try testing.expect(!g.tx_pending);
    // and a device left at rest after it asks nothing either
    var l: Link = .{};
    l.init(mixer, 0);
    var tx: [max_frame]u8 = undefined;
    const rx = replyOf(mixer, 0);
    try testing.expectEqual(Link.Write.taken, l.write(rx[0..96], 0));
    for ([_]u64{ ms, 500 * ms, 60_000 * ms }) |t| try testing.expectEqual(Link.Step{ .idle = null }, l.step(t, false, &tx));
    try testing.expectEqual(@as(?Reason, null), l.reason);
    try testing.expect(!l.writable());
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

test "the power controller is sent a frame it accepts from its first transfer: the mute's release not requested, the lights dark, never zeros" {
    var l: Link = .{};
    l.init(erp, 0);
    var tx: [max_frame]u8 = @splat(0xff);
    // from binding, however long the program does nothing
    for ([_]u64{ 0, 10_000 * ms, 3_600_000 * ms }) |t| {
        try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(t, false, &tx));
        try testing.expect(checkPasses(tx[0..116], 112));
        try testing.expectEqual(@as(u8, 0), tx[mute_off_at]);
        try testing.expectEqualSlices(u8, &lights_dark, tx[0..52]);
        try testing.expectEqualSlices(u8, &lights_dark, tx[52..104]);
        // stock's frame with the lights dark, but for the mute's request
        for (tx[0..112], 0..) |b, i| try testing.expectEqual(if (i == mute_off_at) @as(u8, 0) else stock_wound_down[i], b);
        // never the bytes that start the controller's update or ask for the power-down
        try testing.expectEqualSlices(u8, &[_]u8{ 0, 0 }, tx[110..112]);
        _ = l.done(true, &replyOf(erp, 1), t, 0, t);
    }
    // a frame written to the node is not taken: no program composes this frame
    var frame: [116]u8 = @splat(0x33);
    try testing.expectEqual(Link.Write.composed, l.write(&frame, 3_600_001 * ms));
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(3_600_010 * ms, false, &tx));
    try testing.expectEqual(@as(u8, 0), tx[mute_off_at]);
}

test "a write to the power controller is refused as composed whatever its length; another kind's wrong length is refused as such" {
    var l: Link = .{};
    l.init(erp, 0);
    var frame: [max_frame + 1]u8 = @splat(0);
    for ([_]usize{ 0, 1, 36, 115, 116, 117, max_frame, max_frame + 1 }) |n|
        try testing.expectEqual(Link.Write.composed, l.write(frame[0..n], 0));
    var j: Link = .{};
    j.init(jog, 0);
    for ([_]usize{ 0, 147, 149, max_frame + 1 }) |n|
        try testing.expectEqual(Link.Write.wrong_length, j.write(frame[0..n], 0));
}

test "the mute call: up is stock's settled frame byte for byte, down the starting frame; the state call sets every field; the last frame still wins" {
    var tx: [max_frame]u8 = @splat(0xff);
    var l: Link = .{};
    l.init(erp, 0);
    try testing.expectEqual(@as(u8, 0), l.state.mute_off);
    // the starting frame goes out; until it has, the node is not writable
    try testing.expect(!l.writable());
    _ = l.step(0, false, &tx);
    _ = l.done(true, &replyOf(erp, 1), 0, 0, 0);
    try testing.expect(l.writable());
    // up: stock's settled frame, check 0x8824, on every transfer; not writable until one carried it
    try testing.expect(l.askMute(true, 5 * ms));
    try testing.expect(!l.writable());
    for ([_]u64{ 10 * ms, 20 * ms }) |t| {
        try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(t, false, &tx));
        try testing.expectEqualSlices(u8, &stock_running, tx[0..112]);
        try testing.expectEqualSlices(u8, &[_]u8{ 0x88, 0x24, 0x00, 0x00 }, tx[112..116]);
        _ = l.done(true, &replyOf(erp, 1), t, 0, t);
        try testing.expect(l.writable());
    }
    try testing.expectEqual(@as(u8, 1), l.state.mute_off);
    try testing.expectEqual(@as(u8, 3), l.muteState()); // up, and on the wire
    // down: the unheld frame again
    try testing.expect(l.askMute(false, 25 * ms));
    try testing.expectEqual(@as(u8, 0), l.muteState());
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(30 * ms, false, &tx));
    var want: [116]u8 = undefined;
    erpFrame(&ErpState.unheld, &want);
    try testing.expectEqualSlices(u8, &want, tx[0..116]);
    _ = l.done(true, &replyOf(erp, 1), 30 * ms, 0, 30 * ms);
    try testing.expectEqual(@as(u8, 2), l.muteState());
    // the fields compose stock's other frame too: the lights dark with the request standing
    var s = ErpState.unheld;
    s.mute_off = 1;
    try testing.expect(l.erpSet(&s, 31 * ms));
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(40 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &stock_wound_down, tx[0..112]);
    try testing.expectEqualSlices(u8, &[_]u8{ 0xb1, 0xb8, 0x00, 0x00 }, tx[112..116]);
    _ = l.done(true, &replyOf(erp, 1), 40 * ms, 0, 40 * ms);
    // a state of the program's own: its lights, the standby light, each where it belongs;
    // the mute call then moves the mute's field alone
    s.lights[0] = @splat(0x11);
    s.lights[1] = @splat(0x22);
    s.standby_light = 1;
    s.mute_off = 0;
    try testing.expect(l.erpSet(&s, 41 * ms));
    try testing.expect(l.askMute(true, 42 * ms));
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(50 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &@as([52]u8, @splat(0x11)), tx[0..52]);
    try testing.expectEqualSlices(u8, &@as([52]u8, @splat(0x22)), tx[52..104]);
    try testing.expectEqualSlices(u8, &[_]u8{ 0x01, 0x80, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00 }, tx[104..112]);
    try testing.expect(checkPasses(tx[0..116], 112));
    _ = l.done(true, &replyOf(erp, 1), 50 * ms, 0, 50 * ms);
    // the node's last writer closes, by a stop or a death: the starting frame again, and the
    // next program's mute call is stock's frame once more
    l.released(51 * ms);
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(60 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &want, tx[0..116]);
    _ = l.done(true, &replyOf(erp, 1), 60 * ms, 0, 60 * ms);
    try testing.expect(l.askMute(true, 61 * ms));
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(70 * ms, false, &tx));
    try testing.expectEqualSlices(u8, &stock_running, tx[0..112]);
    // the kernel's power-off: the last frame, whatever was asked for
    l.powering_off = true;
    try testing.expectEqual(Link.Step{ .transfer = 116 }, l.step(80 * ms, false, &tx));
    try testing.expectEqual(power_down, tx[power_down_at]);
    // not for another kind, which keeps its last written frame when its writer closes
    var m: Link = .{};
    m.init(mixer, 0);
    try testing.expect(!m.askMute(true, 0));
    try testing.expect(!m.erpSet(&s, 0));
    var frame: [96]u8 = @splat(0x44);
    try testing.expectEqual(Link.Write.taken, m.write(&frame, 0));
    m.released(ms);
    try testing.expectEqual(Link.Step{ .transfer = 96 }, m.step(2 * ms, true, &tx));
    try expectOnWire(&m, &frame, tx[0..96]);
}

test "the lights' level: 1 to 4 are the frame's 0 to 3, 0 is stock's and reads 3; the mute call leaves it; the last writer's close gives stock's back; past 4 is refused" {
    var tx: [max_frame]u8 = undefined;
    _ = mculink_link_add(0, &erp, 0);
    defer mculink_link_remove(0);
    const l = slot(0).?;
    var got: ErpState = undefined;
    for ([_][3]u8{ .{ 1, 0x00, 1 }, .{ 2, 0x40, 2 }, .{ 4, 0xc0, 4 }, .{ 3, 0x80, 3 }, .{ 0, 0x80, 3 }, .{ 2, 0x40, 2 } }) |c| {
        var s = ErpState.unheld;
        s.light_level = c[0];
        try testing.expectEqual(@as(c_int, 0), mculink_link_erp_set(0, &s, 0));
        _ = l.step(0, false, &tx);
        try testing.expectEqual(c[1], tx[light_level_at]);
        try testing.expect(checkPasses(tx[0..116], 112));
        try testing.expectEqual(@as(c_int, 0), mculink_link_erp_get(0, &got));
        try testing.expectEqual(c[2], got.light_level);
    }
    _ = mculink_link_mute(0, true, 0);
    _ = l.step(0, false, &tx);
    try testing.expectEqual(@as(u8, 0x40), tx[light_level_at]);
    got.light_level = 5;
    try testing.expectEqual(@as(c_int, -EINVAL), mculink_link_erp_set(0, &got, 0));
    got.light_level = 4;
    got.reserved = 1;
    try testing.expectEqual(@as(c_int, -EINVAL), mculink_link_erp_set(0, &got, 0));
    mculink_link_released(0, 0);
    _ = l.step(0, false, &tx);
    try testing.expectEqual(@as(u8, 0x80), tx[light_level_at]);
    _ = mculink_link_erp_get(0, &got);
    try testing.expectEqual(light_level_stock, got.light_level);
}

test "the mixer's standby request: the last written frame with byte 0 bit 7 and its check again, or stock's byte 0 on zeros; prepared read from the reply; no other kind" {
    var tx: [max_frame]u8 = @splat(0xff);
    var l: Link = .{};
    l.init(mixer, 0);
    // a program's frame stands: content only, the counter and the check the driver's
    var frame: [96]u8 = @splat(0);
    frame[0] = 0x20;
    frame[40] = 0x55;
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 0));
    _ = l.step(ms, true, &tx);
    _ = l.done(true, &replyOf(mixer, 0x08), ms, 0, ms);
    try testing.expect(!l.standby_prepared);
    // the request: the same frame but byte 0 and the check
    try testing.expect(l.standby(2 * ms));
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(3 * ms, true, &tx));
    try testing.expectEqual(@as(u8, 0xa0), tx[0]);
    var asked = frame;
    asked[0] |= standby_bit;
    try expectOnWire(&l, &asked, tx[0..96]);
    try testing.expect(checkPasses(tx[0..96], 92));
    // the mixer answers prepared in byte 0 bit 7 of a reply whose check passes
    _ = l.done(true, &replyOf(mixer, 0x88), 3 * ms, 0, 3 * ms);
    try testing.expect(l.standby_prepared);
    // no program ever wrote: zeros with stock's byte 0
    var n: Link = .{};
    n.init(mixer, 0);
    try testing.expect(n.standby(0));
    try testing.expectEqual(Link.Step{ .transfer = 96 }, n.step(ms, true, &tx));
    var stock: [96]u8 = @splat(0);
    stock[0] = mixer_standby_byte0;
    try expectOnWire(&n, &stock, tx[0..96]);
    try testing.expectEqual(@as(u16, 1), n.counter);
    try testing.expect(checkPasses(tx[0..96], 92));
    // not the power controller or the panel
    var p: Link = .{};
    p.init(erp, 0);
    try testing.expect(!p.standby(0));
    var q: Link = .{};
    q.init(panel, 0);
    try testing.expect(!q.standby(0));
    try testing.expect(!mculinkPrepared(&q));
}

fn mculinkPrepared(l: *const Link) bool {
    return l.standby_byte0 != 0 and l.standby_prepared;
}

/// A jog's reply as its firmware builds it: byte 0 bit 7 when built from a frame with the
/// standby request, its check.
fn jogReply(prepared: bool) [max_frame]u8 {
    var r = replyOf(jog, 0);
    @memset(r[0..jog.read_len], 0);
    r[0] = if (prepared) standby_bit else 0;
    r[16] = 0x04;
    r[17] = 0x08;
    const c = crc16(r[0..jog.check_len]);
    r[jog.check_len] = @truncate(c >> 8);
    r[jog.check_len + 1] = @truncate(c);
    return r;
}

test "a jog's standby request: the last written frame with byte 0 bit 7 and its check, or 0x80 on zeros with its check; prepared two transfers after, as its reply lags" {
    var tx: [max_frame]u8 = @splat(0xff);
    var l: Link = .{};
    l.init(jog, 0);
    // the program's frame: a header, records, its check
    var frame: [148]u8 = @splat(0);
    frame[0] = 0x02;
    frame[5] = 0x31;
    frame[7] = 0x81;
    frame[8] = 0x21;
    try testing.expectEqual(Link.Write.taken, l.write(&frame, 0));
    _ = l.step(ms, true, &tx);
    _ = l.done(true, &jogReply(false), ms, 0, ms);
    try testing.expect(!mculinkPrepared(&l));
    try testing.expect(l.standby(2 * ms));
    // the frame N with the request; the jog answers it in transfer N + 2
    var t: u64 = 3 * ms;
    const answers = [_]bool{ false, false, true, true };
    for (answers, 0..) |prepared_in_reply, i| {
        l.pace.asserted_anew = true;
        try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(t, true, &tx));
        try testing.expectEqual(@as(u8, 0x82), tx[0]);
        var asked = frame;
        asked[0] |= standby_bit;
        try expectOnWire(&l, &asked, tx[0..148]);
        try testing.expect(checkPasses(tx[0..148], 144));
        _ = l.done(true, &jogReply(prepared_in_reply), t, 0, t);
        try testing.expectEqual(i >= 2, mculinkPrepared(&l));
        t += ms;
    }
    // a program's frame written now would take the request away: refused while it stands
    try testing.expectEqual(Link.Write.busy, l.write(&frame, t));
    l.pace.asserted_anew = true;
    _ = l.step(t, true, &tx);
    try testing.expectEqual(@as(u8, 0x82), tx[0]);
    // no program ever wrote: zeros with 0x80 and the check (zeros alone are dropped by the jog)
    var n: Link = .{};
    n.init(jog, 0);
    try testing.expect(n.standby(0));
    try testing.expectEqual(Link.Step{ .transfer = 148 }, n.step(ms, true, &tx));
    var stock: [148]u8 = @splat(0);
    stock[0] = jog_standby_byte0;
    try expectOnWire(&n, &stock, tx[0..148]);
    try testing.expect(checkPasses(tx[0..148], 144));
    try testing.expectEqualSlices(u8, &[_]u8{ 0, 0 }, tx[146..148]);
}

fn erpOk() [max_frame]u8 {
    return erpReply(0x01);
}

/// One transfer of the power controller at `t`: the step, then the reply that passes its check
/// (or `ok` false: the transfer failed). What `done` said.
fn erpTransfer(l: *Link, t: u64, ok: bool) Link.Done {
    var tx: [max_frame]u8 = undefined;
    _ = l.step(t, false, &tx);
    return l.done(ok, &erpOk(), t, 0, t);
}

/// Polls the power controller every 2 ms from `from` to `to`: when the mute opened, or null.
fn pollUntil(l: *Link, from: u64, to: u64) ?u64 {
    var t = from;
    var opened: ?u64 = null;
    while (t < to) : (t += 2 * ms) {
        if (erpTransfer(l, t, true).mute_opened) {
            if (opened == null) opened = t;
        }
    }
    return opened;
}

test "the mute, cold: a request standing before the controller's 10 s end opens it at the release + 12.68 s; bit 2 then, never sooner" {
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(false, false, 0);
    try testing.expectEqual(@as(u8, 0), l.muteState() & 0xc);
    _ = pollUntil(&l, 0, 1000 * ms);
    try testing.expect(l.askMute(true, 1000 * ms));
    // the release + 10.44 s + 0.24 s + 2 s
    const opened = pollUntil(&l, 1000 * ms, 15_000 * ms).?;
    try testing.expect(opened >= 12_680 * ms and opened < 12_680 * ms + 2 * ms);
    try testing.expectEqual(@as(u64, 12_680 * ms), l.mute.open_at_ns.?);
    try testing.expectEqual(@as(u8, 0x7), l.muteState());
}

test "the mute, cold: a request after the timer's end opens it 2 s after the transfer that first carried it" {
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(false, false, 0);
    _ = pollUntil(&l, 0, 20_000 * ms);
    try testing.expect(!l.mute.open);
    try testing.expect(l.askMute(true, 20_001 * ms));
    // the first transfer to carry it is the one at 20.002 s
    const opened = pollUntil(&l, 20_002 * ms, 25_000 * ms).?;
    try testing.expectEqual(@as(u64, 22_002 * ms), l.mute.open_at_ns.?);
    try testing.expectEqual(@as(u64, 22_002 * ms), opened);
    // and nothing it is sent closes it again
    try testing.expect(l.askMute(false, 25_000 * ms));
    _ = pollUntil(&l, 25_000 * ms, 26_000 * ms);
    try testing.expect(l.mute.open);
    try testing.expectEqual(@as(u8, 0x6), l.muteState());
}

test "the mute: the reset release's offset moves the timer's end earlier; a request withdrawn before the end counts for nothing; one withdrawn once taken still opens" {
    // the loader's 3 s before the kernel's clock zero
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(false, false, 3_000 * ms);
    try testing.expectEqual(@as(u64, 7_440 * ms), l.mute.timer_end_ns);
    try testing.expect(l.askMute(true, 0));
    try testing.expectEqual(@as(u64, 9_680 * ms), pollUntil(&l, 2 * ms, 12_000 * ms).?);
    // an offset past the whole timer: ended before the kernel's clock began
    try testing.expectEqual(@as(u64, 0), Mute.start(false, false, 20_000 * ms).timer_end_ns);
    // asked, then taken back before the timer's end: nothing; asked again later: 2 s from then
    var w: Link = .{};
    w.init(erp, 0);
    w.mute = Mute.start(false, false, 0);
    try testing.expect(w.askMute(true, 1_000 * ms));
    _ = pollUntil(&w, 1_000 * ms, 5_000 * ms);
    try testing.expect(w.askMute(false, 5_000 * ms));
    try testing.expectEqual(@as(?u64, null), pollUntil(&w, 5_000 * ms, 30_000 * ms));
    try testing.expect(w.askMute(true, 30_000 * ms));
    try testing.expectEqual(@as(u64, 32_000 * ms), pollUntil(&w, 30_000 * ms, 33_000 * ms).?);
    // asked once the timer had ended, then taken back within the 2 s: it opens all the same
    var x: Link = .{};
    x.init(erp, 0);
    x.mute = Mute.start(false, false, 0);
    try testing.expect(x.askMute(true, 11_000 * ms));
    _ = pollUntil(&x, 11_000 * ms, 11_500 * ms);
    try testing.expect(x.askMute(false, 11_500 * ms));
    try testing.expectEqual(@as(u64, 13_000 * ms), pollUntil(&x, 11_500 * ms, 14_000 * ms).?);
}

test "the mute: only a transfer whose reply passed its check counts as received; a failed transfer still lets the opening be seen" {
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(false, false, 0);
    try testing.expect(l.askMute(true, 20_000 * ms));
    var tx: [max_frame]u8 = undefined;
    // the first transfer carrying it comes back with zeros (the port not armed): not received
    _ = l.step(20_002 * ms, false, &tx);
    _ = l.done(true, &@as([max_frame]u8, @splat(0)), 20_002 * ms, 0, 20_002 * ms);
    try testing.expectEqual(@as(?u64, null), l.mute.req_since_ns);
    _ = erpTransfer(&l, 20_004 * ms, true);
    try testing.expectEqual(@as(u64, 22_004 * ms), l.mute.open_at_ns.?);
    // the transfer at the moment fails: the opening is told all the same
    try testing.expect(erpTransfer(&l, 22_004 * ms, false).mute_opened);
    try testing.expect(l.mute.open);
}

test "the mute, warm: open from binding when the last run saw it open; else placed as a cold start, later than the truth; bit 3 from binding" {
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(true, true, 0);
    // before any call or transfer
    try testing.expectEqual(@as(u8, 0xc), l.muteState());
    try testing.expect(l.muteWaited(2));
    // the waiting call returns at once; the opening is not told again
    try testing.expect(l.askMute(true, ms));
    try testing.expect(!erpTransfer(&l, 2 * ms, true).mute_opened);
    try testing.expectEqual(@as(u8, 0xf), l.muteState());
    // warm, the last run never saw it open: the timer's end of this boot's clock
    var w: Link = .{};
    w.init(erp, 0);
    w.mute = Mute.start(true, false, 0);
    try testing.expectEqual(@as(u8, 0x8), w.muteState());
    try testing.expect(w.askMute(true, 0));
    try testing.expectEqual(@as(u64, 12_680 * ms), pollUntil(&w, 0, 13_000 * ms).?);
    try testing.expectEqual(@as(u8, 0xf), w.muteState());
    // cold: bit 3 clear; a binding after another of the same cold boot that saw the mute open
    // finds it open
    var c: Link = .{};
    c.init(erp, 0);
    c.mute = Mute.start(false, false, 0);
    try testing.expectEqual(@as(u8, 0), c.muteState() & 0xc);
    c.mute = Mute.start(false, true, 0);
    try testing.expectEqual(@as(u8, 0x4), c.muteState() & 0xc);
}

test "the waiting mute call: 0 and 1 return once a transfer has carried the state, 2 once the mute is open" {
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(false, false, 0);
    _ = erpTransfer(&l, 0, true);
    try testing.expect(l.askMute(true, ms));
    try testing.expect(!l.muteWaited(1));
    try testing.expect(!l.muteWaited(2));
    _ = erpTransfer(&l, 2 * ms, true);
    try testing.expect(l.muteWaited(1));
    try testing.expect(l.muteWaited(0));
    try testing.expect(!l.muteWaited(2));
    _ = pollUntil(&l, 4 * ms, 12_680 * ms);
    try testing.expect(!l.muteWaited(2));
    try testing.expect(erpTransfer(&l, 12_680 * ms, true).mute_opened);
    try testing.expect(l.muteWaited(2));
    // the last frame at the power-off is no request of the running state
    var o: Link = .{};
    o.init(erp, 0);
    o.mute = Mute.start(false, false, 0);
    o.powering_off = true;
    _ = pollUntil(&o, 11_000 * ms, 16_000 * ms);
    try testing.expectEqual(@as(?u64, null), o.mute.req_since_ns);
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
        l.pace.asserted_anew = true; // the line went away and came back
        try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(now, true, &tx));
        try expectOnWire(&l, &frame, tx[0..148]);
        _ = l.done(true, &replyOf(jog, 1), now, 0, now);
    }
    // a kind whose reply is the longer: the frame, then zeros to the read length
    var p: Link = .{};
    p.init(.{ .read_len = 40, .write_len = 20, .check_len = 16, .period_ns = 2 * ms, .rearm_ns = 1 * ms, .erp = false, .standby_byte0 = 0 }, 0);
    try testing.expectEqual(Link.Write.taken, p.write(frame[0..20], 0));
    try testing.expectEqual(Link.Step{ .transfer = 40 }, p.step(0, false, &tx));
    try expectOnWire(&p, frame[0..20], tx[0..20]);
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
    l.init(erp, 0);
    var tx: [max_frame]u8 = undefined;
    // the unit's power controller on 2026-11-24: every reply its frame moved 6 bits late
    var good = replyOf(erp, 0);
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
    l.init(erp, 0);
    try testing.expectEqual(@as(?bool, null), l.switch_on);
    var on = replyOf(erp, 0);
    on[switch_at] = 1;
    const c = crc16(on[0..32]);
    on[32] = @truncate(c >> 8);
    on[33] = @truncate(c);
    const off = replyOf(erp, 0);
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

/// The power controller's reply at rest with byte 27 as given, its check stamped.
fn erpReply(switch_byte: u8) [max_frame]u8 {
    var f = replyOf(erp, 0);
    f[switch_at] = switch_byte;
    const c = crc16(f[0..erp.check_len]);
    f[erp.check_len] = @truncate(c >> 8);
    f[erp.check_len + 1] = @truncate(c);
    return f;
}

test "the power switch is bit 0 of byte 27 alone: another bit set with bit 0 clear reads off" {
    var l: Link = .{};
    l.init(erp, 0);
    try testing.expect(l.done(true, &erpReply(0x01), 0, 0, 0).switch_changed);
    try testing.expectEqual(@as(?bool, true), l.switch_on);
    try testing.expect(l.done(true, &erpReply(0xfe), 2, 0, 2).switch_changed);
    try testing.expectEqual(@as(?bool, false), l.switch_on);
    try testing.expect(l.done(true, &erpReply(0x81), 4, 0, 4).switch_changed);
    try testing.expectEqual(@as(?bool, true), l.switch_on);
}

test "the switch back on during the controller's wait: told when it reads on after off, not at the first reading, not while powering off" {
    var l: Link = .{};
    l.init(erp, 0);
    // the first reading on: no change, nothing to tell
    var d = l.done(true, &erpReply(0x01), 0, 0, 0);
    try testing.expect(d.switch_changed and !d.back_on_in_wait);
    // off (KEY_POWER), then on again while the controller waits: told, once
    d = l.done(true, &erpReply(0x00), 2, 0, 2);
    try testing.expect(d.switch_changed and !d.back_on_in_wait);
    d = l.done(true, &erpReply(0x01), 4, 0, 4);
    try testing.expect(d.switch_changed and d.back_on_in_wait);
    d = l.done(true, &erpReply(0x01), 6, 0, 6);
    try testing.expect(!d.switch_changed and !d.back_on_in_wait);
    // the first reading off: KEY_POWER was sent for it, so on after it is told too
    var f: Link = .{};
    f.init(erp, 0);
    try testing.expect(!f.done(true, &erpReply(0x00), 0, 0, 0).back_on_in_wait);
    try testing.expect(f.done(true, &erpReply(0x01), 2, 0, 2).back_on_in_wait);
    // the kernel is powering off: the last frame decides, nothing to tell
    var p: Link = .{};
    p.init(erp, 0);
    _ = p.done(true, &erpReply(0x00), 0, 0, 0);
    p.powering_off = true;
    try testing.expect(!p.done(true, &erpReply(0x01), 2, 0, 2).back_on_in_wait);
}

test "not answering: a failed transfer; answering again with one that works; a line that does not come is not a fault" {
    var l: Link = .{};
    l.init(mixer, 0);
    const rx = replyOf(mixer, 0);
    var tx: [max_frame]u8 = undefined;
    try testing.expectEqual(Link.Write.taken, l.write(rx[0..96], 0));
    // held for the ready line: still answering, however long
    try testing.expectEqual(Link.Step{ .idle = null }, l.step(1 * ms, false, &tx));
    try testing.expectEqual(Link.Step{ .idle = null }, l.step(500 * ms, false, &tx));
    try testing.expectEqual(@as(?Reason, null), l.reason);
    // ready at last: the frame goes, and a transfer that fails is not answering
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(600 * ms, true, &tx));
    _ = l.done(false, &rx, 600 * ms, 0, 601 * ms);
    try testing.expectEqual(@as(?Reason, .no_answer), l.reason);
    // one that works: answering
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(700 * ms, true, &tx));
    _ = l.done(true, &rx, 700 * ms, 0, 701 * ms);
    try testing.expectEqual(@as(?Reason, null), l.reason);
}

/// The next record is a reply of `fill`, stamped `t_ns` and numbered `seq`.
fn expectReply(l: *Link, out: []u8, t_ns: u64, seq: u32, fill: u8) !void {
    try testing.expectEqual(Link.Read{ .record = l.queue.record_len }, l.read(out));
    var want: [16]u8 = undefined;
    putLe(u64, want[0..8], t_ns);
    putLe(u32, want[8..12], seq);
    putLe(u16, want[12..14], @intCast(l.read_len));
    putLe(u16, want[14..16], kind_frame);
    try testing.expectEqualSlices(u8, &want, out[0..16]);
    try testing.expectEqualSlices(u8, replyOf(mixer, fill)[0..l.read_len], out[header_len..][0..l.read_len]);
}

test "an open starts from the present: the state, then the next reply; what was queued before is passed over, told by the number and not counted as dropped" {
    var l: Link = .{};
    l.init(mixer, 0);
    var out: [header_len + 56]u8 = undefined;
    // no reader: three replies that differ, each queued
    for (1..4) |i| _ = l.done(true, &replyOf(mixer, @intCast(i)), i * ms, 0, i * ms);
    l.opened();
    // the reply of the next transfer is the present one, with its own time, equal to the last or not
    _ = l.done(true, &replyOf(mixer, 3), 9 * ms, 8 * ms, 10 * ms);
    try expectState(&l, &out, 0, 3, state_answering, reason_none);
    try expectReply(&l, &out, 8 * ms, 3, 3);
    try testing.expect(!l.readable());
    try testing.expectEqual(@as(u64, 0), l.dropped);

    // what an earlier reader left unread, a change of state among it
    _ = l.done(true, &replyOf(mixer, 4), 11 * ms, 0, 11 * ms);
    _ = l.done(false, &replyOf(mixer, 4), 12 * ms, 0, 12 * ms);
    _ = l.done(true, &replyOf(mixer, 5), 13 * ms, 0, 13 * ms);
    l.opened();
    try expectState(&l, &out, 13 * ms, 6, state_answering, reason_none);
    try testing.expect(!l.readable());
    _ = l.done(true, &replyOf(mixer, 5), 14 * ms, 0, 14 * ms);
    try expectReply(&l, &out, 14 * ms, 6, 5);
    try testing.expect(!l.readable());

    // more than the queue holds with no reader: what overran it is dropped, the rest passed over
    for (0..queue_frames + 2) |i| _ = l.done(true, &replyOf(mixer, @intCast(100 + i)), 20 * ms + i, 0, 20 * ms + i);
    l.opened();
    try testing.expectEqual(@as(u64, 2), l.dropped);
    try expectState(&l, &out, 13 * ms, 7 + queue_frames + 2, state_answering, reason_none);
    try testing.expect(!l.readable());
}

test "state: the first record on every open, even with nothing else to read" {
    var l: Link = .{};
    l.init(jog, 7);
    var out: [header_len + 24]u8 = undefined;
    try testing.expect(l.readable());
    try expectState(&l, &out, 7, 0, state_answering, reason_none);
    try testing.expect(!l.readable());
    try testing.expectEqual(Link.Read.empty, l.read(&out));
    // opened again: told again, ahead of the frame that follows it
    l.opened();
    _ = l.done(true, &replyOf(jog, 1), 10, 0, 11);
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

test "state: a reader who was behind reads only the latest state" {
    var l: Link = .{};
    l.init(mixer, 0);
    var out: [header_len + 56]u8 = undefined;
    var tx: [max_frame]u8 = undefined;
    const frame = replyOf(mixer, 3);
    try expectState(&l, &out, 0, 0, state_answering, reason_none);
    try testing.expectEqual(Link.Write.taken, l.write(frame[0..96], 0));
    // a transfer fails: the reader is told not answering
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(500 * ms, true, &tx));
    _ = l.done(false, &frame, 500 * ms, 0, 501 * ms);
    try expectState(&l, &out, 501 * ms, 0, state_not_answering, reason_no_answer);
    // it fails again, then works, with nobody reading: the reader last read "not answering",
    // so it is told "answering" once, ahead of the frame; the failure in between is not replayed
    l.pace.asserted_anew = true;
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(600 * ms, true, &tx));
    _ = l.done(false, &frame, 600 * ms, 0, 601 * ms);
    l.pace.asserted_anew = true; // the line went away and came back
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
    try expectOnWire(&l, &a, tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 2 * ms, 0, 2 * ms);
    try testing.expect(l.writable());
    try testing.expectEqual(Link.Write.taken, l.write(&b, 3 * ms));
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(4 * ms, true, &tx));
    try expectOnWire(&l, &b, tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 4 * ms, 0, 4 * ms);
    // nothing new written: the last frame goes out again, and a write is taken at once
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(6 * ms, true, &tx));
    try expectOnWire(&l, &b, tx[0..148]);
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
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(3 * ms, true, &tx));
    try expectOnWire(&l, &a, tx[0..148]);
    try testing.expectEqual(Link.Write.taken, l.write(&b, 3 * ms));
    _ = l.done(true, &replyOf(jog, 1), 3 * ms, 0, 3 * ms);
    try testing.expect(!l.writable());
    // b's transfer fails: b still waits, and goes out with the next
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(5 * ms, true, &tx));
    try expectOnWire(&l, &b, tx[0..148]);
    _ = l.done(false, &replyOf(jog, 1), 5 * ms, 0, 5 * ms);
    try testing.expect(!l.writable());
    l.pace.asserted_anew = true; // the line went away and came back
    try testing.expectEqual(Link.Step{ .transfer = 148 }, l.step(7 * ms, true, &tx));
    try expectOnWire(&l, &b, tx[0..148]);
    _ = l.done(true, &replyOf(jog, 1), 7 * ms, 0, 7 * ms);
    try testing.expect(l.writable());
}

test "the counter: 1 on the first transfer with content, +1 on each while a producer holds the node, standing without one, wrapping; zeros before content carry none" {
    var l: Link = .{};
    l.init(mixer, 0);
    var tx: [max_frame]u8 = undefined;
    try testing.expectEqual(@as(?u16, null), l.counterSent());
    // before any frame: zeros, no counter, no check
    try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(0, true, &tx));
    try testing.expectEqualSlices(u8, &@as([96]u8, @splat(0)), tx[0..96]);
    _ = l.done(true, &replyOf(mixer, 1), 0, 0, 1);
    // a producer opens and writes content; its bytes where the counter and check go are not kept
    l.held = true;
    var frame: [96]u8 = @splat(0x3c);
    try testing.expectEqual(Link.Write.taken, l.write(&frame, ms));
    var t: u64 = 2 * ms;
    for (1..5) |k| {
        l.pace.asserted_anew = true;
        try testing.expectEqual(Link.Step{ .transfer = 96 }, l.step(t, true, &tx));
        try testing.expectEqual(@as(u16, @intCast(k)), (@as(u16, tx[8]) << 8) | tx[9]);
        try expectOnWire(&l, &frame, tx[0..96]);
        _ = l.done(true, &replyOf(mixer, 1), t, 0, t);
        t += ms;
    }
    try testing.expectEqual(@as(?u16, 4), l.counterSent());
    // the producer goes: the frame goes out again exactly as it last went
    l.released(t);
    var last: [96]u8 = undefined;
    l.pace.asserted_anew = true;
    _ = l.step(t, true, &tx);
    @memcpy(&last, tx[0..96]);
    _ = l.done(true, &replyOf(mixer, 1), t, 0, t);
    for (0..3) |_| {
        t += ms;
        l.pace.asserted_anew = true;
        _ = l.step(t, true, &tx);
        try testing.expectEqualSlices(u8, &last, tx[0..96]);
        _ = l.done(true, &replyOf(mixer, 1), t, 0, t);
    }
    try testing.expectEqual(@as(?u16, 4), l.counterSent());
    // a producer back: the count goes on, and wraps to 0
    l.held = true;
    l.counter = 0xfffe;
    for ([_]u16{ 0xffff, 0, 1 }) |want| {
        t += ms;
        l.pace.asserted_anew = true;
        _ = l.step(t, true, &tx);
        try testing.expectEqual(want, (@as(u16, tx[8]) << 8) | tx[9]);
        try testing.expect(checkPasses(tx[0..96], 92));
        _ = l.done(true, &replyOf(mixer, 1), t, 0, t);
    }
    // a kind with no counter has its check stamped and nothing else
    var p: Link = .{};
    p.init(panel, 0);
    p.held = true;
    var pf: [20]u8 = @splat(0xa5);
    try testing.expectEqual(Link.Write.taken, p.write(&pf, 0));
    _ = p.step(0, false, &tx);
    try expectOnWire(&p, &pf, tx[0..20]);
    try testing.expectEqual(@as(?u16, null), p.counterSent());
}

test "the mute's release taken: said once, by the transfer whose frame the controller takes, before it opens" {
    var l: Link = .{};
    l.init(erp, 0);
    l.mute = Mute.start(false, false, 0);
    _ = pollUntil(&l, 0, 20_000 * ms);
    try testing.expect(l.askMute(true, 20_001 * ms));
    // the first transfer to carry the request takes it (the timer has ended)
    const d = erpTransfer(&l, 20_002 * ms, true);
    try testing.expect(d.mute_taken and !d.mute_opened);
    // not again, though every transfer carries it, and not at the opening
    var t: u64 = 20_004 * ms;
    var taken: u32 = 0;
    while (t <= 22_010 * ms) : (t += 2 * ms) {
        if (erpTransfer(&l, t, true).mute_taken) taken += 1;
    }
    try testing.expectEqual(@as(u32, 0), taken);
    try testing.expect(l.mute.open);
    // a frame whose transfer's reply failed is not taken
    var m: Link = .{};
    m.init(erp, 0);
    m.mute = Mute.start(false, false, 0);
    _ = pollUntil(&m, 0, 20_000 * ms);
    try testing.expect(m.askMute(true, 20_001 * ms));
    try testing.expect(!erpTransfer(&m, 20_002 * ms, false).mute_taken);
    try testing.expect(erpTransfer(&m, 20_004 * ms, true).mute_taken);
}
