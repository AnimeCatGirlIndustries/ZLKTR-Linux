// SPDX-License-Identifier: GPL-2.0-only
//! xzt: what the kernel's emulator cases need on the guest that BusyBox's shell cannot do.
//! One static program with a verb per job; built by xzemu for arm-linux-musleabihf and put in
//! the test root as /bin/xzt (xz/docs/kernel/notes/emu-cases.md).
//!
//!   xzt agent PORT                        the command agent: one command a connection (below)
//!   xzt link read LABEL N MS [frames]     read up to N records of /dev/mcu-LABEL (or N frames,
//!                                         printing states too) within MS; a line each:
//!                                           frame SEQ LEN T_NS HEX
//!                                           state STATE REASON SEQ T_NS
//!                                         then "end N" with how many it read
//!   xzt link write LABEL HEX [nb]         one write; "sent" or the error's name, then
//!                                         "writable" or "full" as poll says after it
//!   xzt link given LABEL LEN [asked]      the frame a program last wrote to the node, LEN its
//!                                         write length: HEX or the error's name (asked: asks
//!                                         with the node open, and calls once answered)
//!   xzt link asked LABEL                  the node's records, as `read` prints them, up to
//!                                         the first frame, 60 s for each; then asks, and
//!                                         once answered
//!                                         reads on until 200 ms bring none, or the 64th:
//!                                         "end N"
//!   xzt link wait LABEL MS|asked          the state record every open begins with and what
//!                                         else arrives in 200 ms (the reply standing), then
//!                                         poll for a record: "readable" or "timeout"
//!                                         (asked: asks as it begins to poll, for as long as
//!                                         an answer may take, and waits for the answer after)
//!   xzt link short LABEL                  a read one byte too small for the smallest record
//!   xzt link second LABEL                 a second open for reading while one is open, then
//!                                         an open for writing: the two results
//!   xzt link sequence LABEL LEN COUNT     COUNT distinct frames written without blocking,
//!                                         each when poll says writable (bytes 0-1 its number),
//!                                         another thread reading the node all the while:
//!                                         "written W refused R read F"
//!   xzt link burst LABEL LEN MS           distinct frames written without blocking one straight
//!                                         after another for MS, never waiting to be writable,
//!                                         poll asked before each (bytes 0-3 the attempt's
//!                                         number, the check bytes ff ff):
//!                                         "attempts A refused R writable-refused X full-taken Y taken N..."
//!                                         X: refused though poll said writable; Y: taken
//!                                         though poll said full (the frame went in between)
//!   xzt mute NODE r|w get|up|down|up-wait|down-wait|up-open|N [HOLD]  the mute call (-wait:
//!                                         the one that returns when a transfer has carried it;
//!                                         up-open: the waiting call with 2, which returns when
//!                                         the mute is open): "ok MS" (how long the call took),
//!                                         for up-open "ok MS AT V" (AT the CLOCK_MONOTONIC ns
//!                                         it returned at, V the state read just after), "ok V"
//!                                         for get, or the error's name; the node is then kept
//!                                         open HOLD ms
//!   xzt erp NODE r|w get|HEX [HOLD]     the power controller's state call: get prints the
//!                                         108 bytes; HEX sets them: "ok" or the error's name;
//!                                         the node is then kept open HOLD ms
//!   xzt uevents MS PREFIX                 the kernel's device events whose DEVNAME starts
//!                                         with PREFIX: "ACTION SUBSYSTEM DEVNAME" each
//!   xzt ask                               asks the case to act and returns once it has: the
//!                                         machine's two words, asked and done (xz-emu's
//!                                         interface, "acknowledgement"). Nothing is printed
//!                                         but why it was not answered, in 60 s. One asker at
//!                                         a time. On anything but the emulated machine it is
//!                                         refused and the words are not touched
//!   xzt midi PATH N                       N bytes from a raw MIDI node, asked for once its
//!                                         input runs (the kernel starts it at the first read
//!                                         or poll, not at the open): "HEX", short of N when
//!                                         60 s bring none
//!   xzt input PATH asked N QUIET_MS       an input device's events, as below: N times, asks
//!                                         and reads until a key has come and QUIET_MS more
//!                                         brought none, three times that at the most; no key
//!                                         in 60 s ends it with 1
//!   xzt input PATH MS COUNT               an input device's events: "TYPE CODE VALUE" each,
//!                                         after "listening" once it is open; for MS, or until
//!                                         the device is gone, or until COUNT
//!                                         keys and relative moves have come (a held key's
//!                                         repeats not counted, nor any other type: a key's
//!                                         scan code) and a second more is quiet,
//!                                         which may pass MS; MS ends one short of COUNT
//!   xzt spi DEV HZ HEX                    one full-duplex transfer, mode 1: "rx HEX"
//!   xzt ubi mkvol CTRL NAME BYTES         a dynamic volume: "vol ID"
//!   xzt ubi rmvol CTRL ID
//!   xzt ubi direct VOL                    allow direct writes to a volume's LEBs
//!   xzt ubi write VOL OFFSET HEXBYTE LEN  LEN bytes of one value at OFFSET, by pwrite
//!   xzt sleeps CPU PRIO COUNT MS          COUNT sleeps of MS, pinned and SCHED_FIFO:
//!                                         "pinned P fifo F count N median_us M worst_us W over10ms K"
//!   xzt drm CARD HOLD_MS|asked FLIPS      the first connected connector's preferred mode on the
//!                                         first CRTC, from a dumb buffer of a known picture
//!                                         (pixel x, y: x & 255 red, y & 255 green, 0x40 blue),
//!                                         held HOLD_MS (asked: asks, and holds until
//!                                         answered), then FLIPS page flips between it and a
//!                                         second buffer, each waiting for its event:
//!                                           mode W H VREFRESH crtc C connector N
//!                                           flip SEQUENCE SEC USEC ASKED_US (one an event;
//!                                           ASKED_US: this flip was asked so long after the
//!                                           event before it, 0 for the first)
//!   xzt flips CARD CM CHANNEL CPUS OWN FRAME_NS ROUNDS HELD MORE [IDLE_MS]
//!                                         a flip's event against the IPU's own registers
//!                                         (CM: the address of its control registers, read
//!                                         through /dev/mem; CHANNEL: the plane's). Each
//!                                         flip is an atomic commit of the plane's buffer
//!                                         that returns when the flip is done, made by this
//!                                         program on processor OWN above every other
//!                                         thread. After each, the channel's buffer-ready
//!                                         bits and its current-buffer bit are read until the
//!                                         IPU has taken the buffer (no ready bit, the
//!                                         current buffer the other one), for up to a frame
//!                                         and a quarter. An event is early when a ready bit
//!                                         is seen still set more than a quarter of a frame
//!                                         after it: the buffer not yet taken, by a reading,
//!                                         not by when this program came to look.
//!                                         ROUNDS flips at rest; after each of the first HELD
//!                                         a flip asked just after a frame's end whose
//!                                         interrupt thread has not yet run, because every
//!                                         processor it may run on (CPUS, with commas) is
//!                                         kept busy above it meanwhile: from half a frame
//!                                         before a frame's end, through MORE further whole
//!                                         frames, to 0.6 of a frame after the last end; the
//!                                         flip is asked 0.1 of a frame after that last end.
//!                                         A held flip asked later than 0.3 of a frame after
//!                                         it made no race and is void. The program first
//!                                         moves itself to the root control group, which has
//!                                         every processor. With IDLE_MS, nothing is asked
//!                                         for that long before each flip at rest: long
//!                                         enough, and the kernel has switched the display's
//!                                         interrupt off.
//!                                           rest DONE_US READY CLEAR_US TOGGLE_US SET_US
//!                                           held ASKED_US WAITED_US DONE_US READY CLEAR_US TOGGLE_US SET_US
//!                                           (DONE_US: the commit back so long after the
//!                                           event's own time; READY: the ready bits then;
//!                                           CLEAR_US, TOGGLE_US: no ready bit, and the
//!                                           current buffer changed, first seen so long after
//!                                           the event's time, -1 never; SET_US: a ready bit
//!                                           last seen set so long after it, -1 never;
//!                                           ASKED_US: the flip asked so long after the
//!                                           frame's end; WAITED_US: done so long after that)
//!                                           placement processor OWN ok|ERROR fifo ok|ERROR
//!                                             busy-threads PLACED of ASKED
//!                                           flips N early E early-at-rest R void V placed P
//!   xzt listen DEV MS FILE                record a capture device for MS to FILE (S24_LE, two
//!                                         channels, 44,100 Hz): "start NS" (the first frame,
//!                                         on the kernel's clock), "floor P", "at NS peak P
//!                                         frame F" for each block well above the floor
//!   xzt level DEV LEVEL                   play LEVEL left and -LEVEL right until killed, as the
//!                                         deck's streams are: two periods of 128 frames;
//!                                         silence asked for over the whole buffer and a
//!                                         stop one period past it. "holding" once it plays
//!   xzt pcm DEV p|c FRAMES               a stream of the sound card's PCM node, S24_LE, two
//!                                         channels, 44,100 Hz, periods of 1,024 frames, by
//!                                         the kernel's ioctls: played, frame i is left
//!                                         0x100000 + i and right 0x200000 + i (24 bits);
//!                                         captured, the last chunk's first frames are printed:
//!                                           params RATE CHANNELS PERIOD BUFFER
//!                                           wrote N | read N, then "frame L R" for 8,
//!                                           or the call's error and how far it got
//!   xzt gpio DEV                          a GPIO chip's named lines, by the kernel's ioctls:
//!                                         "LABEL OFFSET NAME" for each
//!   xzt wdt PATH TIMEOUT KICKS MS         set the timeout, kick KICKS times MS apart, then
//!                                         stop kicking and leave without the magic close
//!   xzt kexec ZIMAGE ROOT TREE            the next kernel put in memory with its root image and
//!                                         its flattened tree, each at the place given below
//!                                         (KEXEC_*): nothing printed, or the error's name
//!   xzt kexec start                       that kernel started, this one's devices shut down first
//!
//! The agent: a client connects, sends one command line ended by a newline, and gets back what
//! `/bin/sh -c` wrote to its standard output and error, then "\x00XZT:<status>\n". Each
//! connection is a process of its own, so commands run side by side. Nothing is authenticated:
//! it exists only in this test root, on the emulator's user network.

const std = @import("std");

// ---- the C library (musl, static) ----
const C = struct {
    extern "c" fn open(path: [*:0]const u8, flags: c_int, ...) c_int;
    extern "c" fn close(fd: c_int) c_int;
    extern "c" fn read(fd: c_int, buf: [*]u8, n: usize) isize;
    extern "c" fn write(fd: c_int, buf: [*]const u8, n: usize) isize;
    extern "c" fn pwrite(fd: c_int, buf: [*]const u8, n: usize, off: i64) isize;
    extern "c" fn ioctl(fd: c_int, req: c_ulong, ...) c_int;
    extern "c" fn poll(fds: [*]PollFd, n: c_ulong, ms: c_int) c_int;
    extern "c" fn fcntl(fd: c_int, cmd: c_int, ...) c_int;
    extern "c" fn __errno_location() *c_int;
    extern "c" fn socket(domain: c_int, kind: c_int, proto: c_int) c_int;
    extern "c" fn bind(fd: c_int, addr: *const anyopaque, len: u32) c_int;
    extern "c" fn listen(fd: c_int, backlog: c_int) c_int;
    extern "c" fn accept(fd: c_int, addr: ?*anyopaque, len: ?*u32) c_int;
    extern "c" fn setsockopt(fd: c_int, level: c_int, name: c_int, val: *const anyopaque, len: u32) c_int;
    extern "c" fn recv(fd: c_int, buf: [*]u8, n: usize, flags: c_int) isize;
    extern "c" fn fork() c_int;
    extern "c" fn execv(path: [*:0]const u8, argv: [*:null]const ?[*:0]const u8) c_int;
    extern "c" fn waitpid(pid: c_int, status: *c_int, options: c_int) c_int;
    extern "c" fn dup2(a: c_int, b: c_int) c_int;
    extern "c" fn signal(sig: c_int, handler: usize) usize;
    extern "c" fn _exit(code: c_int) noreturn;
    // musl on 32-bit ARM: the 64-bit time calls (the plain names are the 32-bit ones)
    extern "c" fn __clock_gettime64(clock: c_int, ts: *Timespec) c_int;
    extern "c" fn __clock_nanosleep_time64(clock: c_int, flags: c_int, req: *const Timespec, rem: ?*Timespec) c_int;
    extern "c" fn sched_setaffinity(pid: c_int, size: usize, mask: *const [32]u8) c_int;
    // musl leaves sched_setscheduler unimplemented (ENOSYS): the system call itself
    extern "c" fn syscall(number: c_long, ...) c_long;
    extern "c" fn sched_getcpu() c_int;
    extern "c" fn pthread_create(t: *usize, attr: ?*const anyopaque, f: *const fn (?*anyopaque) callconv(.c) ?*anyopaque, arg: ?*anyopaque) c_int;
    extern "c" fn pthread_join(t: usize, ret: ?*?*anyopaque) c_int;
    extern "c" fn mmap(addr: ?*anyopaque, len: usize, prot: c_int, flags: c_int, fd: c_int, off: i64) usize;

    extern "c" fn lseek(fd: c_int, off: i64, whence: c_int) i64;
    extern "c" fn sync() void;
};

const PollFd = extern struct { fd: c_int, events: i16, revents: i16 };
const Timespec = extern struct { sec: i64, nsec: c_long };

const O_RDONLY = 0;
const O_WRONLY = 1;
const O_CREAT = 0o100;
const O_TRUNC = 0o1000;
const O_RDWR = 2;
const O_NONBLOCK = 0o4000;
const O_CLOEXEC = 0o2000000;
const O_SYNC = 0o4010000;
const F_SETFL = 4;
const POLLIN: i16 = 1;
const POLLOUT: i16 = 4;
const POLLHUP: i16 = 16;
const CLOCK_MONOTONIC = 1;
const TIMER_ABSTIME = 1;
const SIGCHLD = 17;
const SIGPIPE = 13;
const SIG_IGN: usize = 1;
const SIG_DFL: usize = 0;

// ---- output ----
var out_buf: [65536]u8 = undefined;
var out_len: usize = 0;

fn flush() void {
    var at: usize = 0;
    while (at < out_len) {
        const n = C.write(1, out_buf[at..].ptr, out_len - at);
        if (n <= 0) break;
        at += @intCast(n);
    }
    out_len = 0;
}

fn say(comptime fmt: []const u8, args: anytype) void {
    if (out_len > out_buf.len - 4096) flush();
    const s = std.fmt.bufPrint(out_buf[out_len..], fmt, args) catch {
        flush();
        return;
    };
    out_len += s.len;
}

fn hex(bytes: []const u8) void {
    const digits = "0123456789abcdef";
    for (bytes) |b| {
        if (out_len > out_buf.len - 8) flush();
        out_buf[out_len] = digits[b >> 4];
        out_buf[out_len + 1] = digits[b & 15];
        out_len += 2;
    }
}

fn errno() c_int {
    return C.__errno_location().*;
}

fn errName(e: c_int) []const u8 {
    return switch (e) {
        1 => "EPERM",
        2 => "ENOENT",
        4 => "EINTR",
        5 => "EIO",
        9 => "EBADF",
        11 => "EAGAIN",
        14 => "EFAULT",
        16 => "EBUSY",
        19 => "ENODEV",
        22 => "EINVAL",
        25 => "ENOTTY",
        61 => "ENODATA",
        28 => "ENOSPC",
        32 => "EPIPE",
        74 => "EBADMSG",
        77 => "EBADFD",
        86 => "ESTRPIPE",
        95 => "EOPNOTSUPP",
        110 => "ETIMEDOUT",
        117 => "EUCLEAN",
        else => "E?",
    };
}

fn fail(comptime fmt: []const u8, args: anytype) u8 {
    say(fmt, args);
    say("\n", .{});
    flush();
    return 1;
}

fn now() i64 {
    var ts: Timespec = undefined;
    _ = C.__clock_gettime64(CLOCK_MONOTONIC, &ts);
    return ts.sec * 1_000_000_000 + ts.nsec;
}

fn num(comptime T: type, s: [*:0]const u8) T {
    return std.fmt.parseInt(T, std.mem.span(s), 0) catch 0;
}

fn eql(a: [*:0]const u8, b: []const u8) bool {
    return std.mem.eql(u8, std.mem.span(a), b);
}

fn unhex(s: []const u8, out: []u8) ?usize {
    if (s.len % 2 != 0 or s.len / 2 > out.len) return null;
    var i: usize = 0;
    while (i < s.len / 2) : (i += 1) out[i] = std.fmt.parseInt(u8, s[2 * i .. 2 * i + 2], 16) catch return null;
    return s.len / 2;
}

fn node(label: [*:0]const u8, buf: []u8) [*:0]const u8 {
    const s = std.fmt.bufPrint(buf, "/dev/mcu-{s}\x00", .{std.mem.span(label)}) catch unreachable;
    return @ptrCast(s.ptr);
}

// ---- the agent ----
fn agent(port: u16) u8 {
    const s = C.socket(2, 1, 0); // AF_INET, SOCK_STREAM
    if (s < 0) return fail("socket: {s}", .{errName(errno())});
    const one: c_int = 1;
    _ = C.setsockopt(s, 1, 2, &one, 4); // SOL_SOCKET, SO_REUSEADDR
    var addr: [16]u8 = @splat(0);
    addr[0] = 2; // sin_family, little endian
    addr[2] = @intCast(port >> 8);
    addr[3] = @intCast(port & 0xff);
    if (C.bind(s, &addr, 16) < 0) return fail("bind: {s}", .{errName(errno())});
    if (C.listen(s, 16) < 0) return fail("listen: {s}", .{errName(errno())});
    _ = C.signal(SIGCHLD, SIG_IGN); // the connections' processes are not waited for
    _ = C.signal(SIGPIPE, SIG_IGN);
    while (true) {
        const c = C.accept(s, null, null);
        if (c < 0) continue;
        const pid = C.fork();
        if (pid == 0) {
            _ = C.close(s);
            C._exit(serve(c));
        }
        _ = C.close(c);
    }
}

fn serve(c: c_int) u8 {
    _ = C.signal(SIGCHLD, SIG_DFL);
    var cmd: [65536]u8 = undefined;
    var n: usize = 0;
    while (n < cmd.len - 1) {
        const got = C.recv(c, cmd[n..].ptr, cmd.len - 1 - n, 0);
        if (got <= 0) break;
        n += @intCast(got);
        if (std.mem.indexOfScalar(u8, cmd[0..n], '\n')) |end| {
            n = end;
            break;
        }
    }
    cmd[n] = 0;
    const pid = C.fork();
    if (pid == 0) {
        _ = C.signal(SIGPIPE, SIG_DFL);
        const nul = C.open("/dev/null", O_RDONLY);
        _ = C.dup2(nul, 0);
        _ = C.dup2(c, 1);
        _ = C.dup2(c, 2);
        _ = C.close(c);
        const argv = [_:null]?[*:0]const u8{ "sh", "-c", @ptrCast(&cmd) };
        _ = C.execv("/bin/sh", &argv);
        C._exit(127);
    }
    var status: c_int = 0;
    var code: c_int = 255;
    if (pid > 0 and C.waitpid(pid, &status, 0) == pid) {
        const st: u32 = @bitCast(status);
        code = if (st & 0x7f == 0) @intCast((st >> 8) & 0xff) else @intCast(128 + (st & 0x7f));
    }
    var tail: [32]u8 = undefined;
    const t = std.fmt.bufPrint(&tail, "\x00XZT:{d}\n", .{code}) catch unreachable;
    _ = C.write(c, t.ptr, t.len);
    _ = C.close(c);
    return 0;
}

// ---- the link nodes ----
const HEADER = 16;
const KIND_STATE = 1;

fn le(comptime T: type, b: []const u8) T {
    return std.mem.readInt(T, b[0..@sizeOf(T)], .little);
}

fn printRecord(r: []const u8) void {
    const t = le(u64, r[0..]);
    const seq = le(u32, r[8..]);
    const len = le(u16, r[12..]);
    const kind = le(u16, r[14..]);
    if (kind == KIND_STATE) {
        say("state {d} {d} {d} {d}\n", .{ r[HEADER], r[HEADER + 1], seq, t });
    } else {
        say("frame {d} {d} {d} ", .{ seq, len, t });
        hex(r[HEADER .. HEADER + len]);
        say("\n", .{});
    }
}

fn linkRead(label: [*:0]const u8, want: u32, ms: i64, frames_only: bool) u8 {
    var pb: [64]u8 = undefined;
    const fd = C.open(node(label, &pb), O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    const deadline = now() + ms * 1_000_000;
    var r: [HEADER + 512]u8 = undefined;
    var counted: u32 = 0;
    var total: u32 = 0;
    while (counted < want) {
        const left = @divTrunc(deadline - now(), 1_000_000);
        if (left <= 0) break;
        var p = [1]PollFd{.{ .fd = fd, .events = POLLIN, .revents = 0 }};
        if (C.poll(&p, 1, @intCast(left)) <= 0) continue;
        const got = C.read(fd, &r, r.len);
        if (got < 0) {
            if (errno() == 11) continue;
            say("error {s}\n", .{errName(errno())});
            break;
        }
        if (got < HEADER or @as(usize, @intCast(got)) != HEADER + le(u16, r[12..])) {
            say("bad read {d}\n", .{got});
            break;
        }
        printRecord(r[0..@intCast(got)]);
        total += 1;
        if (!frames_only or le(u16, r[14..]) != KIND_STATE) counted += 1;
    }
    say("end {d}\n", .{total});
    flush();
    return 0;
}

fn writableNow(fd: c_int) bool {
    var p = [1]PollFd{.{ .fd = fd, .events = POLLOUT, .revents = 0 }};
    return C.poll(&p, 1, 0) > 0 and (p[0].revents & POLLOUT) != 0;
}

fn linkWrite(label: [*:0]const u8, hx: [*:0]const u8, nonblock: bool) u8 {
    var pb: [64]u8 = undefined;
    var frame: [512]u8 = undefined;
    const len = unhex(std.mem.span(hx), &frame) orelse return fail("bad hex", .{});
    const fd = C.open(node(label, &pb), O_WRONLY | (if (nonblock) @as(c_int, O_NONBLOCK) else 0));
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    const n = C.write(fd, &frame, len);
    if (n == @as(isize, @intCast(len))) say("sent", .{}) else say("{s}", .{errName(errno())});
    say(" {s}\n", .{if (writableNow(fd)) "writable" else "full"});
    flush();
    return 0;
}

/// The frame a program last gave the node's device, `len` bytes of it asked for.
/// `held`: with the node open it asks the case, and makes the call once answered.
fn linkGiven(label: [*:0]const u8, len: u32, held: bool) u8 {
    var pb: [64]u8 = undefined;
    var frame: [512]u8 = undefined;
    if (len > frame.len) return fail("at most {d} bytes", .{frame.len});
    const fd = C.open(node(label, &pb), O_RDONLY);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    if (held and !answer(ask() orelse return 1)) return 1;
    const cmd: c_ulong = 0x8000d806 | @as(c_ulong, len) << 16; // MCULINK_IOC_GIVEN(len)
    if (C.ioctl(fd, cmd, &frame) < 0) say("{s}\n", .{errName(errno())}) else say("{x}\n", .{frame[0..len]});
    flush();
    return 0;
}

/// `linkRead`'s records about a request to the case: the reply standing, the request, and what
/// the case's answer brought.
fn linkAsked(label: [*:0]const u8) u8 {
    var pb: [64]u8 = undefined;
    const fd = C.open(node(label, &pb), O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var r: [HEADER + 512]u8 = undefined;
    var total: u32 = 0;
    var answered = false;
    // a device that never falls quiet, or brings no frame, ends here
    while (total < 64) {
        var p = [1]PollFd{.{ .fd = fd, .events = POLLIN, .revents = 0 }};
        if (C.poll(&p, 1, if (answered) 200 else answer_ms) <= 0) break;
        const got = C.read(fd, &r, r.len);
        if (got < HEADER or @as(usize, @intCast(got)) != HEADER + le(u16, r[12..])) return fail("bad read {d}", .{got});
        printRecord(r[0..@intCast(got)]);
        total += 1;
        if (!answered and le(u16, r[14..]) != KIND_STATE) {
            if (!answer(ask() orelse return 1)) return 1;
            answered = true;
        }
    }
    say("end {d}\n", .{total});
    flush();
    return 0;
}
/// `ms` null: asks as the wait begins.
fn linkWait(label: [*:0]const u8, ms: ?c_int) u8 {
    var pb: [64]u8 = undefined;
    const fd = C.open(node(label, &pb), O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var r: [HEADER + 512]u8 = undefined;
    const first = C.read(fd, &r, r.len);
    if (first != HEADER + 4 or le(u16, r[14..]) != KIND_STATE) return fail("first read {d}", .{first});
    var p = [1]PollFd{.{ .fd = fd, .events = POLLIN, .revents = 0 }};
    // what an open is owed: the reply standing, which a device that is clocked delivers at once
    const settled = now() + 200 * 1_000_000;
    while (now() < settled) {
        if (C.poll(&p, 1, 20) > 0) _ = C.read(fd, &r, r.len);
    }
    p[0].revents = 0;
    const asked = if (ms == null) ask() orelse return 1 else null;
    const n = C.poll(&p, 1, ms orelse answer_ms);
    say("{s}\n", .{if (n > 0 and (p[0].revents & POLLIN) != 0) "readable" else "timeout"});
    flush();
    if (asked) |a| if (!answer(a)) return 1;
    return 0;
}

fn linkShort(label: [*:0]const u8) u8 {
    var pb: [64]u8 = undefined;
    const fd = C.open(node(label, &pb), O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    // the state record (4 bytes) is the smallest; a buffer one byte short of it
    var r: [HEADER + 512]u8 = undefined;
    const got = C.read(fd, &r, HEADER + 3);
    say("{s}\n", .{if (got < 0) errName(errno()) else "read"});
    flush();
    return 0;
}

fn linkSecond(label: [*:0]const u8) u8 {
    var pb: [64]u8 = undefined;
    const path = node(label, &pb);
    const a = C.open(path, O_RDONLY);
    if (a < 0) return fail("first {s}", .{errName(errno())});
    const b = C.open(path, O_RDONLY);
    say("second-reader {s}\n", .{if (b < 0) errName(errno()) else "opened"});
    const w = C.open(path, O_WRONLY);
    say("writer {s}\n", .{if (w < 0) errName(errno()) else "opened"});
    flush();
    return 0;
}

var seq_fd: c_int = -1;
var seq_done = std.atomic.Value(bool).init(false);
var seq_read: u32 = 0;

fn seqReader(_: ?*anyopaque) callconv(.c) ?*anyopaque {
    var r: [HEADER + 512]u8 = undefined;
    while (!seq_done.load(.acquire)) {
        var p = [1]PollFd{.{ .fd = seq_fd, .events = POLLIN, .revents = 0 }};
        if (C.poll(&p, 1, 50) > 0 and (p[0].revents & POLLIN) != 0) {
            const n = C.read(seq_fd, &r, r.len);
            if (n > HEADER and le(u16, r[14..]) != KIND_STATE) seq_read += 1;
        }
    }
    return null;
}

fn linkSequence(label: [*:0]const u8, len: usize, count: u32) u8 {
    var pb: [64]u8 = undefined;
    seq_fd = C.open(node(label, &pb), O_RDWR | O_NONBLOCK);
    if (seq_fd < 0) return fail("open {s}", .{errName(errno())});
    var th: usize = 0;
    if (C.pthread_create(&th, null, seqReader, null) != 0) return fail("thread", .{});
    var f: [512]u8 = undefined;
    var written: u32 = 0;
    var refused: u32 = 0;
    while (written < count) {
        var p = [1]PollFd{.{ .fd = seq_fd, .events = POLLOUT, .revents = 0 }};
        if (C.poll(&p, 1, 5000) <= 0) break;
        for (0..len) |k| f[k] = @truncate(written *% 7 +% @as(u32, @intCast(k)));
        f[0] = @truncate(written >> 8);
        f[1] = @truncate(written);
        const n = C.write(seq_fd, &f, len);
        if (n == @as(isize, @intCast(len))) {
            written += 1;
        } else if (errno() == 11) {
            refused += 1;
        } else {
            say("{s}\n", .{errName(errno())});
            break;
        }
    }
    seq_done.store(true, .release);
    _ = C.pthread_join(th, null);
    say("written {d} refused {d} read {d}\n", .{ written, refused, seq_read });
    flush();
    return 0;
}

/// Distinct frames written one straight after another for `ms`, without blocking and without
/// waiting to be writable; each attempt's number is the frame's first four bytes. Poll is
/// asked before each write. Says which attempts were taken, how many were refused with
/// EAGAIN, how many of those poll had called writable, and how many were taken though poll
/// had said full.
fn linkBurst(label: [*:0]const u8, len: usize, ms: i64) u8 {
    var pb: [64]u8 = undefined;
    const fd = C.open(node(label, &pb), O_WRONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var f: [512]u8 = undefined;
    var went: [256]u32 = undefined;
    var n_taken: usize = 0;
    var attempt: u32 = 0;
    var refused: u32 = 0;
    var writable_refused: u32 = 0;
    var full_taken: u32 = 0;
    const deadline = now() + ms * 1_000_000;
    while (now() < deadline and n_taken < went.len) : (attempt += 1) {
        for (0..len) |k| f[k] = @truncate(attempt *% 5 +% @as(u32, @intCast(k)));
        std.mem.writeInt(u32, f[0..4], attempt, .big);
        // a far end refuses these (their check bytes are ff ff); and bytes 0 and 1, where a
        // microcontroller's requests are, stay zero for the first 65,536 attempts
        f[len - 4] = 0xff;
        f[len - 3] = 0xff;
        f[len - 2] = 0xff;
        const writable = writableNow(fd);
        const n = C.write(fd, &f, len);
        if (n == @as(isize, @intCast(len))) {
            if (!writable) full_taken += 1;
            went[n_taken] = attempt;
            n_taken += 1;
        } else if (errno() == 11) {
            refused += 1;
            if (writable) writable_refused += 1;
        } else {
            say("{s}\n", .{errName(errno())});
            break;
        }
    }
    say("attempts {d} refused {d} writable-refused {d} full-taken {d} taken", .{ attempt, refused, writable_refused, full_taken });
    for (went[0..n_taken]) |t| say(" {d}", .{t});
    say("\n", .{});
    flush();
    return 0;
}

// ---- the mute call ----
const IOC_MUTE: c_ulong = 0x4004d801;
const IOC_MUTE_STATE: c_ulong = 0x8004d802;

const IOC_MUTE_WAIT: c_ulong = 0x4004d805;
const IOC_ERP_SET: c_ulong = 0x406cd803;
const IOC_ERP_GET: c_ulong = 0x806cd804;

fn hold(ms: i64) void {
    if (ms <= 0) return;
    const ts = Timespec{ .sec = @divTrunc(ms, 1000), .nsec = @intCast(@mod(ms, 1000) * 1_000_000) };
    _ = C.__clock_nanosleep_time64(CLOCK_MONOTONIC, 0, &ts, null);
}

fn mute(path: [*:0]const u8, mode: [*:0]const u8, what: [*:0]const u8, hold_ms: i64) u8 {
    const fd = C.open(path, if (eql(mode, "w")) O_WRONLY else O_RDONLY);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var v: i32 = 0;
    if (eql(what, "get")) {
        if (C.ioctl(fd, IOC_MUTE_STATE, &v) < 0) return fail("{s}", .{errName(errno())});
        say("ok {d}\n", .{v});
    } else {
        const open = eql(what, "up-open");
        const wait = open or eql(what, "up-wait") or eql(what, "down-wait");
        v = if (open) 2 else if (eql(what, "up") or eql(what, "up-wait")) 1 else if (eql(what, "down") or wait) 0 else num(i32, what);
        const t0 = now();
        if (C.ioctl(fd, if (wait) IOC_MUTE_WAIT else IOC_MUTE, &v) < 0) return fail("{s}", .{errName(errno())});
        const t1 = now();
        if (open) {
            var after: i32 = 0;
            if (C.ioctl(fd, IOC_MUTE_STATE, &after) < 0) return fail("{s}", .{errName(errno())});
            say("ok {d} {d} {d}\n", .{ @divTrunc(t1 - t0, 1_000_000), t1, after });
        } else say("ok {d}\n", .{@divTrunc(t1 - t0, 1_000_000)});
    }
    flush();
    hold(hold_ms);
    return 0;
}

fn erpState(path: [*:0]const u8, mode: [*:0]const u8, what: [*:0]const u8, hold_ms: i64) u8 {
    const fd = C.open(path, if (eql(mode, "w")) O_WRONLY else O_RDONLY);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var state: [108]u8 = undefined;
    if (eql(what, "get")) {
        if (C.ioctl(fd, IOC_ERP_GET, &state) < 0) return fail("{s}", .{errName(errno())});
        hex(&state);
        say("\n", .{});
    } else {
        const len = unhex(std.mem.span(what), &state) orelse return fail("bad hex", .{});
        if (len != state.len) return fail("not 108 bytes", .{});
        if (C.ioctl(fd, IOC_ERP_SET, &state) < 0) return fail("{s}", .{errName(errno())});
        say("ok\n", .{});
    }
    flush();
    hold(hold_ms);
    return 0;
}

// ---- device events ----
fn uevents(ms: i64, prefix: [*:0]const u8) u8 {
    const s = C.socket(16, 2, 15); // AF_NETLINK, SOCK_DGRAM, NETLINK_KOBJECT_UEVENT
    if (s < 0) return fail("socket {s}", .{errName(errno())});
    var addr: [12]u8 = @splat(0);
    addr[0] = 16;
    addr[8] = 1; // nl_groups = 1
    if (C.bind(s, &addr, 12) < 0) return fail("bind {s}", .{errName(errno())});
    say("listening\n", .{});
    flush();
    const want = std.mem.span(prefix);
    const deadline = now() + ms * 1_000_000;
    var buf: [8192]u8 = undefined;
    while (true) {
        const left = @divTrunc(deadline - now(), 1_000_000);
        if (left <= 0) break;
        var p = [1]PollFd{.{ .fd = s, .events = POLLIN, .revents = 0 }};
        if (C.poll(&p, 1, @intCast(left)) <= 0) continue;
        const n = C.recv(s, &buf, buf.len, 0);
        if (n <= 0) continue;
        var action: []const u8 = "";
        var subsystem: []const u8 = "";
        var devname: []const u8 = "";
        var it = std.mem.splitScalar(u8, buf[0..@intCast(n)], 0);
        while (it.next()) |field| {
            if (std.mem.startsWith(u8, field, "ACTION=")) action = field[7..];
            if (std.mem.startsWith(u8, field, "SUBSYSTEM=")) subsystem = field[10..];
            if (std.mem.startsWith(u8, field, "DEVNAME=")) devname = field[8..];
        }
        if (devname.len > 0 and std.mem.startsWith(u8, devname, want)) {
            say("{s} {s} {s}\n", .{ action, subsystem, devname });
            flush();
        }
    }
    flush();
    return 0;
}

// ---- input events (struct input_event on 32-bit ARM: two longs, u16, u16, s32) ----
const EV_KEY = 1;
const EV_REL = 2;
const KEY_REPEAT = 2;
/// How long nothing more must come after the last event asked for: one that should not
/// have come at all is still heard.
const input_quiet_ms = 1000;

/// The machine's acknowledgement: a guest program asks by the next number, and what drives the
/// machine sets `done` to it once it has acted. The machine drops any other write.
const Ack = extern struct { asked: u32, done: u32 };
const ack_at = 0x02301000;
/// The only machine that has them: on the unit nobody knows what an access there does.
const ack_model = "Pioneer DJ XDJ-XZ (QEMU xdj-xz)";
/// How long a case may take to answer, and an event it has already made to come: a bound on a
/// case that is gone, in the guest's time.
const answer_ms = 60_000;
var ack_words: ?*volatile Ack = null;

/// Asks: the request's number, or null, said why, where the machine has no acknowledgement.
fn ask() ?u32 {
    const words = ack_words orelse blk: {
        var model: [64]u8 = undefined;
        const at = C.open("/proc/device-tree/model", O_RDONLY | O_CLOEXEC);
        const len = if (at < 0) 0 else C.read(at, &model, model.len);
        if (at >= 0) _ = C.close(at);
        if (len <= 0 or !std.mem.eql(u8, std.mem.trimEnd(u8, model[0..@intCast(len)], "\x00"), ack_model)) {
            _ = fail("not the emulated machine: it has no acknowledgement to ask by", .{});
            return null;
        }
        const mem = C.open("/dev/mem", O_RDWR | O_SYNC | O_CLOEXEC);
        const page = if (mem < 0) std.math.maxInt(usize) else C.mmap(null, 4096, 3, 1, mem, ack_at); // PROT_READ|WRITE, MAP_SHARED
        if (page == std.math.maxInt(usize)) {
            _ = fail("the acknowledgement's words {s}", .{errName(errno())});
            return null;
        }
        ack_words = @ptrFromInt(page);
        break :blk ack_words.?;
    };
    const n = words.asked + 1;
    words.asked = n;
    if (words.asked == n) return n;
    _ = fail("this emulator has no acknowledgement: asked reads {d} after a write of {d}", .{ words.asked, n });
    return null;
}

/// Whether request `n` was answered in time; said if not.
fn answer(n: u32) bool {
    const deadline = now() + answer_ms * 1_000_000;
    while (ack_words.?.done < n) {
        if (now() > deadline) {
            _ = fail("not acknowledged: asked {d}, done {d}", .{ n, ack_words.?.done });
            return false;
        }
        hold(1);
    }
    return true;
}

fn midi(path: [*:0]const u8, want: usize) u8 {
    var buf: [64]u8 = undefined;
    if (want > buf.len) return fail("at most {d} bytes", .{buf.len});
    const fd = C.open(path, O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var p = [1]PollFd{.{ .fd = fd, .events = POLLIN, .revents = 0 }};
    _ = C.poll(&p, 1, 0);
    if (!answer(ask() orelse return 1)) return 1;
    var got: usize = 0;
    while (got < want and C.poll(&p, 1, answer_ms) > 0) {
        const n = C.read(fd, buf[got..].ptr, want - got);
        if (n <= 0) return fail("read {s}", .{errName(errno())});
        got += @intCast(n);
    }
    hex(buf[0..got]);
    say("\n", .{});
    flush();
    return 0;
}

fn inputAsked(path: [*:0]const u8, asks: u32, quiet_ms: i64) u8 {
    const fd = C.open(path, O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    say("listening\n", .{});
    var e: [16]u8 = undefined;
    for (0..asks) |_| {
        if (!answer(ask() orelse return 1)) return 1;
        var deadline = now() + answer_ms * 1_000_000;
        var last: ?i64 = null; // however many keys follow the first
        while (now() < deadline) {
            var p = [1]PollFd{.{ .fd = fd, .events = POLLIN, .revents = 0 }};
            if (C.poll(&p, 1, @intCast(@divTrunc(deadline - now(), 1_000_000) + 1)) <= 0) continue;
            while (C.read(fd, &e, 16) == 16) {
                const kind = le(u16, e[8..]);
                const value = le(i32, e[12..]);
                say("{d} {d} {d}\n", .{ kind, le(u16, e[10..]), value });
                if (kind != EV_KEY or value == KEY_REPEAT) continue;
                last = last orelse now() + 3 * quiet_ms * 1_000_000;
                deadline = @min(now() + quiet_ms * 1_000_000, last.?);
            }
            if (p[0].revents & POLLHUP != 0) return fail("the device is gone", .{});
        }
        if (last == null) return fail("no key in {d} s", .{answer_ms / 1000});
    }
    flush();
    return 0;
}
fn input(path: [*:0]const u8, ms: i64, count: u32) u8 {
    const fd = C.open(path, O_RDONLY | O_NONBLOCK);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    say("listening\n", .{});
    flush();
    var deadline = now() + ms * 1_000_000;
    var got: u32 = 0;
    var e: [16]u8 = undefined;
    while (true) {
        const left = @divTrunc(deadline - now(), 1_000_000);
        if (left <= 0) break;
        var p = [1]PollFd{.{ .fd = fd, .events = POLLIN, .revents = 0 }};
        if (C.poll(&p, 1, @intCast(left)) <= 0) continue;
        while (C.read(fd, &e, 16) == 16) {
            const kind = le(u16, e[8..]);
            const value = le(i32, e[12..]);
            say("{d} {d} {d}\n", .{ kind, le(u16, e[10..]), value });
            flush();
            if (kind != EV_REL and (kind != EV_KEY or value == KEY_REPEAT)) continue;
            got += 1;
            if (got >= count) deadline = now() + input_quiet_ms * 1_000_000;
        }
        // the device is gone: nothing more can come
        if (p[0].revents & POLLHUP != 0) break;
    }
    flush();
    return 0;
}

// ---- spidev ----
fn spi(path: [*:0]const u8, hz: u32, hx: [*:0]const u8) u8 {
    var tx: [256]u8 = undefined;
    var rx: [256]u8 = @splat(0);
    const len = unhex(std.mem.span(hx), &tx) orelse return fail("bad hex", .{});
    const fd = C.open(path, O_RDWR);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var mode: u8 = 1;
    if (C.ioctl(fd, 0x40016b01, &mode) < 0) return fail("mode {s}", .{errName(errno())}); // SPI_IOC_WR_MODE
    var t: [32]u8 = @splat(0);
    std.mem.writeInt(u64, t[0..8], @intFromPtr(&tx), .little);
    std.mem.writeInt(u64, t[8..16], @intFromPtr(&rx), .little);
    std.mem.writeInt(u32, t[16..20], @intCast(len), .little);
    std.mem.writeInt(u32, t[20..24], hz, .little);
    t[26] = 8; // bits_per_word
    if (C.ioctl(fd, 0x40206b00, &t) < 0) return fail("transfer {s}", .{errName(errno())}); // SPI_IOC_MESSAGE(1)
    say("rx ", .{});
    hex(rx[0..len]);
    say("\n", .{});
    flush();
    return 0;
}

// ---- UBI ----
const UBI_IOCATT: c_ulong = 0x40186f40;
const UBI_IOCMKVOL: c_ulong = 0x40986f00;
const UBI_IOCRMVOL: c_ulong = 0x40046f01;
const UBI_IOCSETVOLPROP: c_ulong = 0x40104f06;

fn ubi(args: []const [*:0]const u8) u8 {
    if (args.len < 2) return fail("ubi: attach|mkvol|rmvol|direct|write", .{});
    if (eql(args[0], "attach") and args.len == 2) {
        const fd = C.open("/dev/ubi_ctrl", O_RDONLY);
        if (fd < 0) return fail("open {s}", .{errName(errno())});
        // struct ubi_attach_req: the number UBI gives the device, the MTD partition's, the rest its defaults
        var req: [24]u8 = @splat(0);
        std.mem.writeInt(i32, req[0..4], -1, .little); // UBI_DEV_NUM_AUTO
        std.mem.writeInt(i32, req[4..8], num(i32, args[1]), .little);
        if (C.ioctl(fd, UBI_IOCATT, &req) < 0) return fail("attach {s}", .{errName(errno())});
        say("ubi {d}\n", .{std.mem.readInt(i32, req[0..4], .little)});
        flush();
        return 0;
    }
    if (eql(args[0], "mkvol") and args.len == 4) {
        const fd = C.open(args[1], O_RDONLY);
        if (fd < 0) return fail("open {s}", .{errName(errno())});
        var req: [152]u8 = @splat(0);
        std.mem.writeInt(i32, req[0..4], -1, .little); // UBI_VOL_NUM_AUTO
        std.mem.writeInt(i32, req[4..8], 1, .little); // alignment
        std.mem.writeInt(i64, req[8..16], num(i64, args[3]), .little);
        req[16] = 3; // UBI_DYNAMIC_VOLUME
        const name = std.mem.span(args[2]);
        std.mem.writeInt(i16, req[18..20], @intCast(name.len), .little);
        @memcpy(req[24 .. 24 + name.len], name);
        if (C.ioctl(fd, UBI_IOCMKVOL, &req) < 0) return fail("mkvol {s}", .{errName(errno())});
        say("vol {d}\n", .{std.mem.readInt(i32, req[0..4], .little)});
    } else if (eql(args[0], "rmvol") and args.len == 3) {
        const fd = C.open(args[1], O_RDONLY);
        if (fd < 0) return fail("open {s}", .{errName(errno())});
        var id: i32 = num(i32, args[2]);
        if (C.ioctl(fd, UBI_IOCRMVOL, &id) < 0) return fail("rmvol {s}", .{errName(errno())});
        say("ok\n", .{});
    } else if (eql(args[0], "direct")) {
        const fd = C.open(args[1], O_RDWR);
        if (fd < 0) return fail("open {s}", .{errName(errno())});
        var req: [16]u8 = @splat(0);
        req[0] = 1; // UBI_VOL_PROP_DIRECT_WRITE
        req[8] = 1;
        if (C.ioctl(fd, UBI_IOCSETVOLPROP, &req) < 0) return fail("setvolprop {s}", .{errName(errno())});
        say("ok\n", .{});
    } else if (eql(args[0], "write") and args.len == 5) {
        const fd = C.open(args[1], O_RDWR);
        if (fd < 0) return fail("open {s}", .{errName(errno())});
        var buf: [131072]u8 = undefined;
        const len = @min(num(usize, args[4]), buf.len);
        @memset(buf[0..len], num(u8, args[3]));
        const n = C.pwrite(fd, &buf, len, num(i64, args[2]));
        if (n != @as(isize, @intCast(len))) return fail("write {s}", .{errName(errno())});
        say("ok\n", .{});
    } else return fail("ubi: what?", .{});
    flush();
    return 0;
}

// ---- timing ----
fn sleeps(cpu: u8, prio: c_int, count: usize, ms: i64) u8 {
    var mask: [32]u8 = @splat(0);
    mask[cpu / 8] |= @as(u8, 1) << @intCast(cpu % 8);
    const pinned = C.sched_setaffinity(0, mask.len, &mask) == 0 and C.sched_getcpu() == cpu;
    const fifo = C.syscall(156, @as(c_int, 0), @as(c_int, 1), &prio) == 0; // sched_setscheduler on ARM EABI, SCHED_FIFO
    var late: [4096]i64 = undefined;
    const n = @min(count, late.len);
    var next = now();
    for (0..n) |i| {
        next += ms * 1_000_000;
        const ts = Timespec{ .sec = @divTrunc(next, 1_000_000_000), .nsec = @intCast(@mod(next, 1_000_000_000)) };
        _ = C.__clock_nanosleep_time64(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, null);
        late[i] = @divTrunc(now() - next, 1000);
        next = now();
    }
    std.mem.sort(i64, late[0..n], {}, std.sort.asc(i64));
    var over: usize = 0;
    for (late[0..n]) |l| {
        if (l > 10_000) over += 1;
    }
    say("pinned {d} fifo {d} count {d} median_us {d} worst_us {d} over10ms {d}\n", .{ @intFromBool(pinned), @intFromBool(fifo), n, late[n / 2], late[n - 1], over });
    flush();
    return 0;
}

// ---- GPIO: the names of a chip's lines ----
fn gpio(path: [*:0]const u8) u8 {
    const fd = C.open(path, O_RDONLY);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var chip: [68]u8 align(8) = @splat(0); // struct gpiochip_info: name[32], label[32], lines
    if (C.ioctl(fd, 0x8044b401, &chip) < 0) return fail("chipinfo {s}", .{errName(errno())}); // GPIO_GET_CHIPINFO_IOCTL
    const label = std.mem.sliceTo(chip[32..64], 0);
    const lines = std.mem.readInt(u32, chip[64..68], .little);
    var i: u32 = 0;
    while (i < lines) : (i += 1) {
        var info: [256]u8 align(8) = @splat(0); // struct gpio_v2_line_info: name[32], consumer[32], offset, ...
        std.mem.writeInt(u32, info[64..68], i, .little);
        if (C.ioctl(fd, 0xc100b405, &info) < 0) return fail("lineinfo {d} {s}", .{ i, errName(errno()) }); // GPIO_V2_GET_LINEINFO_IOCTL
        const name = std.mem.sliceTo(info[0..32], 0);
        if (name.len > 0) say("{s} {d} {s}\n", .{ label, i, name });
    }
    flush();
    _ = C.close(fd);
    return 0;
}

// ---- the watchdog ----
fn wdt(path: [*:0]const u8, timeout: i32, kicks: u32, ms: i64) u8 {
    const fd = C.open(path, O_WRONLY);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var t: i32 = timeout;
    if (C.ioctl(fd, 0xc0045706, &t) < 0) return fail("settimeout {s}", .{errName(errno())}); // WDIOC_SETTIMEOUT
    say("timeout {d}\n", .{t});
    flush();
    for (0..kicks) |_| {
        _ = C.write(fd, "k", 1);
        const ts = Timespec{ .sec = @divTrunc(ms, 1000), .nsec = @intCast(@mod(ms, 1000) * 1_000_000) };
        _ = C.__clock_nanosleep_time64(CLOCK_MONOTONIC, 0, &ts, null);
    }
    _ = C.write(fd, "k", 1);
    say("last kick at {d}\n", .{now()});
    flush();
    _ = C.close(fd); // no magic close: the watchdog goes on and is not kicked
    return 0;
}

// ---- the sound card: a PCM stream by the kernel's ioctls ----
const PCM_HW_PARAMS: c_ulong = 0xc25c4111;
const PCM_PREPARE: c_ulong = 0x4140;
const PCM_SW_PARAMS: c_ulong = 0xc0684113;
const PCM_WRITEI: c_ulong = 0x400c4150;
const PCM_READI: c_ulong = 0x800c4151;
const FORMAT_S24_LE = 6;

fn interval(p: []u8, which: usize, lo: u32, hi: u32) void {
    const at = 260 + (which - 8) * 12;
    put32(p, at, lo);
    put32(p, at + 4, hi);
    put32(p, at + 8, 0);
}

/// The hardware parameters of a stream of the card's: S24_LE, two channels, 44,100 Hz.
fn pcmParams(p: *[604]u8, period: u32, periods: u32) void {
    p.* = @splat(0);
    // every mask and interval open, then what this stream is
    for (0..8) |m| @memset(p[4 + m * 32 .. 4 + m * 32 + 32], 0xff);
    for (8..20) |i| interval(p, i, 0, 0xffffffff);
    @memset(p[4..100], 0);
    put32(p, 4, 1 << 3); // access: RW_INTERLEAVED
    put32(p, 36, 1 << FORMAT_S24_LE);
    put32(p, 68, 1); // subformat: STD
    interval(p, 10, 2, 2); // channels
    interval(p, 11, 44100, 44100); // rate
    interval(p, 13, period, period);
    interval(p, 15, periods, periods);
    put32(p, 512, 0xffffffff); // rmask
}

/// struct snd_pcm_sw_params on a 32-bit machine.
const SwParams = extern struct {
    tstamp_mode: i32 = 0,
    period_step: u32 = 1,
    sleep_min: u32 = 0,
    avail_min: u32,
    xfer_align: u32 = 1,
    start_threshold: u32,
    stop_threshold: u32,
    silence_threshold: u32 = 0,
    silence_size: u32 = 0,
    boundary: u32 = 0,
    proto: u32 = 0,
    tstamp_type: u32 = 0,
    reserved: [56]u8 = @splat(0),
};

/// Play a steady level until killed or stopped, to see how the sound ends.
fn level(dev: [*:0]const u8, at: i32) u8 {
    const period = 128;
    const fd = C.open(dev, O_RDWR);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var p: [604]u8 = undefined;
    pcmParams(&p, period, 2);
    if (C.ioctl(fd, PCM_HW_PARAMS, &p) < 0) return fail("hw_params {s}", .{errName(errno())});
    var sw: SwParams = .{ .avail_min = period, .start_threshold = 2 * period, .stop_threshold = 2 * period };
    if (C.ioctl(fd, PCM_SW_PARAMS, &sw) < 0) return fail("sw_params {s}", .{errName(errno())});
    // the first call gives the boundary, which is what asks for silence over the whole buffer
    sw.silence_size = sw.boundary;
    sw.stop_threshold = 3 * period;
    if (C.ioctl(fd, PCM_SW_PARAMS, &sw) < 0) return fail("sw_params {s}", .{errName(errno())});
    if (C.ioctl(fd, PCM_PREPARE, @as(usize, 0)) < 0) return fail("prepare {s}", .{errName(errno())});
    var buf: [period * 2]i32 = undefined;
    for (&buf, 0..) |*v, i| v.* = (if (i % 2 == 0) at else -at) & 0xffffff;
    var n: u32 = 0;
    while (true) : (n +|= 1) {
        var x: [12]u8 = @splat(0);
        put32(&x, 4, @intCast(@intFromPtr(&buf)));
        put32(&x, 8, period);
        if (C.ioctl(fd, PCM_WRITEI, &x) < 0) return fail("write {s} after {d}", .{ errName(errno()), n });
        if (n == 64) {
            say("holding\n", .{});
            flush();
        }
    }
}

fn pcm(dev: [*:0]const u8, dir: [*:0]const u8, frames: u32) u8 {
    const playback = eql(dir, "p");
    const fd = C.open(dev, O_RDWR);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var p: [604]u8 = undefined;
    pcmParams(&p, 1024, 4);
    if (C.ioctl(fd, PCM_HW_PARAMS, &p) < 0) return fail("hw_params {s}", .{errName(errno())});
    say("params {d} {d} {d} {d}\n", .{ get32(&p, 260 + 3 * 12), get32(&p, 260 + 2 * 12), get32(&p, 260 + 5 * 12), get32(&p, 260 + 9 * 12) });
    flush();
    if (C.ioctl(fd, PCM_PREPARE, @as(usize, 0)) < 0) return fail("prepare {s}", .{errName(errno())});
    var buf: [1024 * 2]i32 = undefined;
    var done: u32 = 0;
    var first: [16]i32 = undefined;
    while (done < frames) {
        const n = @min(frames - done, 1024);
        if (playback) {
            for (0..n) |k| {
                const i: i32 = @intCast(done + k);
                buf[2 * k] = (0x100000 + i) & 0xffffff;
                buf[2 * k + 1] = (0x200000 + i) & 0xffffff;
            }
        }
        var x: [12]u8 = @splat(0);
        put32(&x, 4, @intCast(@intFromPtr(&buf)));
        put32(&x, 8, n);
        if (C.ioctl(fd, if (playback) PCM_WRITEI else PCM_READI, &x) < 0) {
            say("{s} after {d}\n", .{ errName(errno()), done });
            flush();
            return 1;
        }
        const moved = get32(&x, 0);
        if (!playback) @memcpy(&first, buf[0..16]); // the last chunk's first frames
        done += moved;
    }
    say("{s} {d}\n", .{ if (playback) "wrote" else "read", done });
    if (!playback) {
        for (0..8) |k| say("frame {d} {d}\n", .{ first[2 * k] & 0xffffff, first[2 * k + 1] & 0xffffff });
    }
    flush();
    return 0;
}

/// Record a capture device to a file while something else happens, to see what an event puts
/// on the DSP's record output: S24_LE, two channels, 44,100 Hz, for `ms`. The file is the
/// samples as read (two 32-bit words a frame, little endian). Printed: "start NS", the
/// kernel's monotonic time of the first frame (the time the first read returned, less the
/// frames it held); "floor P", the largest sample of the first half second; then a line
/// "at NS peak P frame F" for every block of 1,024 frames whose largest sample is more than
/// four times the floor (and at least 64), NS being the block's first frame; "frames N" last.
fn listen(dev: [*:0]const u8, ms: i64, out_path: [*:0]const u8) u8 {
    const fd = C.open(dev, O_RDWR);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    const out = C.open(out_path, O_WRONLY | O_CREAT | O_TRUNC, @as(c_uint, 0o644));
    if (out < 0) return fail("create {s}", .{errName(errno())});
    var p: [604]u8 = undefined;
    pcmParams(&p, 1024, 4);
    if (C.ioctl(fd, PCM_HW_PARAMS, &p) < 0) return fail("hw_params {s}", .{errName(errno())});
    if (C.ioctl(fd, PCM_PREPARE, @as(usize, 0)) < 0) return fail("prepare {s}", .{errName(errno())});
    const frame_ns: i64 = 22676; // 1e9 / 44100, rounded
    var buf: [1024 * 2]i32 = undefined;
    var frames: i64 = 0;
    var start: i64 = 0;
    var floor: i32 = 0;
    const want: i64 = @divTrunc(ms * 441, 10);
    while (frames < want) {
        var x: [12]u8 = @splat(0);
        put32(&x, 4, @intCast(@intFromPtr(&buf)));
        put32(&x, 8, 1024);
        if (C.ioctl(fd, PCM_READI, &x) < 0) {
            say("{s} after {d}\n", .{ errName(errno()), frames });
            flush();
            return 1;
        }
        const n: usize = get32(&x, 0);
        if (frames == 0) {
            start = now() - @as(i64, @intCast(n)) * frame_ns;
            say("start {d}\n", .{start});
        }
        var peak: i32 = 0;
        for (buf[0 .. 2 * n]) |w| {
            const v: i32 = (w << 8) >> 8; // 24 bits, sign extended
            const a: i32 = if (v < 0) -v else v;
            if (a > peak) peak = a;
        }
        if (frames < 22050) {
            if (peak > floor) floor = peak;
            if (frames + @as(i64, @intCast(n)) >= 22050) say("floor {d}\n", .{floor});
        } else if (peak > 4 * floor and peak >= 64) {
            say("at {d} peak {d} frame {d}\n", .{ start + frames * frame_ns, peak, frames });
        }
        _ = C.write(out, @ptrCast(&buf), 8 * n);
        frames += @intCast(n);
    }
    say("frames {d}\n", .{frames});
    flush();
    return 0;
}

// ---- the display: a mode set and page flips through the kernel's DRM interface ----
const DRM_GETRESOURCES: c_ulong = 0xc04064a0;
const DRM_GETCONNECTOR: c_ulong = 0xc05064a7;
const DRM_SETCRTC: c_ulong = 0xc06864a2;
const DRM_ADDFB: c_ulong = 0xc01c64ae;
const DRM_PAGE_FLIP: c_ulong = 0xc01864b0;
const DRM_CREATE_DUMB: c_ulong = 0xc02064b2;
const DRM_MAP_DUMB: c_ulong = 0xc01064b3;
const DRM_SET_CLIENT_CAP: c_ulong = 0x4010640d;
const DRM_GETPLANERESOURCES: c_ulong = 0xc01064b5;
const DRM_GETPLANE: c_ulong = 0xc02064b6;
const DRM_OBJ_GETPROPERTIES: c_ulong = 0xc02064b9;
const DRM_GETPROPERTY: c_ulong = 0xc04064aa;
const DRM_ATOMIC: c_ulong = 0xc03864bc;

fn put32(b: []u8, at: usize, v: u32) void {
    std.mem.writeInt(u32, b[at..][0..4], v, .little);
}
fn get32(b: []const u8, at: usize) u32 {
    return std.mem.readInt(u32, b[at..][0..4], .little);
}
fn put64(b: []u8, at: usize, v: u64) void {
    std.mem.writeInt(u64, b[at..][0..8], v, .little);
}

fn dumb(fd: c_int, w: u32, h: u32, colour: u32) ?u32 {
    var req: [32]u8 = @splat(0);
    put32(&req, 0, h);
    put32(&req, 4, w);
    put32(&req, 8, 32);
    if (C.ioctl(fd, DRM_CREATE_DUMB, &req) < 0) return null;
    const handle = get32(&req, 16);
    const pitch = get32(&req, 20);
    const size: usize = @intCast(std.mem.readInt(u64, req[24..32], .little));
    var fb: [28]u8 = @splat(0);
    put32(&fb, 4, w);
    put32(&fb, 8, h);
    put32(&fb, 12, pitch);
    put32(&fb, 16, 32);
    put32(&fb, 20, 24);
    put32(&fb, 24, handle);
    if (C.ioctl(fd, DRM_ADDFB, &fb) < 0) return null;
    var map: [16]u8 = @splat(0);
    put32(&map, 0, handle);
    if (C.ioctl(fd, DRM_MAP_DUMB, &map) < 0) return null;
    const addr = C.mmap(null, size, 3, 1, fd, @intCast(std.mem.readInt(u64, map[8..16], .little))); // PROT_READ|WRITE, MAP_SHARED
    if (addr == std.math.maxInt(usize)) return null;
    const px: [*]u32 = @ptrFromInt(addr);
    for (0..h) |y| {
        for (0..w) |x| {
            const pattern: u32 = @as(u32, @intCast(x & 255)) << 16 | @as(u32, @intCast(y & 255)) << 8 | 0x40;
            px[y * (pitch / 4) + x] = if (colour == 0) pattern else colour;
        }
    }
    return get32(&fb, 0);
}

const Screen = struct { fd: c_int, crtc: u32, fb_a: u32, fb_b: u32 };

/// The first connected connector's preferred mode set on the first CRTC from a buffer of the
/// known picture, and a second buffer to flip to. Says the mode's line; null after saying why.
fn screen(card: [*:0]const u8) ?Screen {
    const fd = C.open(card, O_RDWR | O_CLOEXEC);
    if (fd < 0) return gone("open {s}", .{errName(errno())});
    var res: [64]u8 = @splat(0);
    if (C.ioctl(fd, DRM_GETRESOURCES, &res) < 0) return gone("resources {s}", .{errName(errno())});
    var crtcs: [8]u32 = undefined;
    var conns: [8]u32 = undefined;
    if (get32(&res, 36) == 0 or get32(&res, 40) == 0) return gone("no crtc or connector", .{});
    put32(&res, 32, 0); // no framebuffers asked
    put32(&res, 44, 0); // no encoders asked
    put32(&res, 36, @min(get32(&res, 36), 8));
    put32(&res, 40, @min(get32(&res, 40), 8));
    put64(&res, 8, @intFromPtr(&crtcs));
    put64(&res, 16, @intFromPtr(&conns));
    if (C.ioctl(fd, DRM_GETRESOURCES, &res) < 0) return gone("resources {s}", .{errName(errno())});
    var mode: [68]u8 = undefined;
    var conn: u32 = 0;
    for (conns[0..get32(&res, 40)]) |id| {
        var c: [80]u8 = @splat(0);
        put32(&c, 48, id);
        if (C.ioctl(fd, DRM_GETCONNECTOR, &c) < 0) continue;
        var modes: [16][68]u8 = undefined;
        const n = @min(get32(&c, 32), 16);
        if (get32(&c, 60) != 1 or n == 0) continue; // connected, with a mode
        var again: [80]u8 = @splat(0);
        put32(&again, 48, id);
        put32(&again, 32, n);
        put64(&again, 8, @intFromPtr(&modes));
        if (C.ioctl(fd, DRM_GETCONNECTOR, &again) < 0) continue;
        mode = modes[0];
        conn = id;
        break;
    }
    if (conn == 0) return gone("no connected connector with a mode", .{});
    const w: u32 = std.mem.readInt(u16, mode[4..6], .little);
    const h: u32 = std.mem.readInt(u16, mode[14..16], .little);
    const fb_a = dumb(fd, w, h, 0) orelse return gone("buffer {s}", .{errName(errno())});
    const fb_b = dumb(fd, w, h, 0x00203040) orelse return gone("buffer {s}", .{errName(errno())});
    var set: [104]u8 = @splat(0);
    put64(&set, 0, @intFromPtr(&conn));
    put32(&set, 8, 1);
    put32(&set, 12, crtcs[0]);
    put32(&set, 16, fb_a);
    put32(&set, 32, 1); // mode_valid
    @memcpy(set[36..104], &mode);
    if (C.ioctl(fd, DRM_SETCRTC, &set) < 0) return gone("setcrtc {s}", .{errName(errno())});
    say("mode {d} {d} {d} crtc {d} connector {d}\n", .{ w, h, get32(&mode, 24), crtcs[0], conn });
    flush();
    return .{ .fd = fd, .crtc = crtcs[0], .fb_a = fb_a, .fb_b = fb_b };
}

fn gone(comptime fmt: []const u8, args: anytype) ?Screen {
    _ = fail(fmt, args);
    return null;
}

fn sleepUntil(t: i64) void {
    const ts = Timespec{ .sec = @divTrunc(t, 1_000_000_000), .nsec = @intCast(@mod(t, 1_000_000_000)) };
    _ = C.__clock_nanosleep_time64(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, null);
}

/// A page flip to `fb`, asked with its event.
fn flipTo(s: Screen, fb: u32) bool {
    var flip: [24]u8 = @splat(0);
    put32(&flip, 0, s.crtc);
    put32(&flip, 4, fb);
    put32(&flip, 8, 1); // DRM_MODE_PAGE_FLIP_EVENT
    return C.ioctl(s.fd, DRM_PAGE_FLIP, &flip) >= 0;
}

/// Switch the card's first CRTC off, and the panel and its backlight with it: a program's end
/// leaves them as they are.
fn screenOff(card: [*:0]const u8) u8 {
    const fd = C.open(card, O_RDWR | O_CLOEXEC);
    if (fd < 0) return fail("open {s}", .{errName(errno())});
    var crtcs: [8]u32 = undefined;
    var res: [64]u8 = @splat(0);
    put64(&res, 8, @intFromPtr(&crtcs));
    put32(&res, 36, crtcs.len);
    if (C.ioctl(fd, DRM_GETRESOURCES, &res) < 0) return fail("resources {s}", .{errName(errno())});
    var set: [104]u8 = @splat(0); // no framebuffer, no connector, no mode
    put32(&set, 12, crtcs[0]);
    if (C.ioctl(fd, DRM_SETCRTC, &set) < 0) return fail("setcrtc {s}", .{errName(errno())});
    return 0;
}

const FlipEvent = struct { sequence: u32, sec: u32, usec: u32 };

/// The flip's event once the card is readable, waited for up to two seconds.
fn flipWait(s: Screen) bool {
    var p = [1]PollFd{.{ .fd = s.fd, .events = POLLIN, .revents = 0 }};
    return C.poll(&p, 1, 2000) > 0;
}

fn flipEvent(s: Screen) ?FlipEvent {
    var ev: [64]u8 = undefined;
    const n = C.read(s.fd, &ev, ev.len);
    if (n < 32 or get32(&ev, 0) != 2) return null; // DRM_EVENT_FLIP_COMPLETE
    return .{ .sequence = get32(&ev, 24), .sec = get32(&ev, 16), .usec = get32(&ev, 20) };
}

/// `hold_ms` null: held until the case has answered.
fn drm(card: [*:0]const u8, hold_ms: ?i64, flips: u32) u8 {
    const s = screen(card) orelse return 1;
    if (hold_ms) |ms| sleepUntil(now() + ms * 1_000_000) else if (!answer(ask() orelse return 1)) return 1;
    var before: i64 = 0; // the time of the event before
    for (0..flips) |i| {
        if (!flipTo(s, if (i % 2 == 0) s.fb_b else s.fb_a)) return fail("flip {s}", .{errName(errno())});
        const asked = if (before == 0) 0 else @divTrunc(now() - before, 1000);
        if (!flipWait(s)) return fail("no flip event", .{});
        if (flipEvent(s)) |e| {
            say("flip {d} {d} {d} {d}\n", .{ e.sequence, e.sec, e.usec, asked });
            before = @as(i64, e.sec) * 1_000_000_000 + @as(i64, e.usec) * 1000;
        }
    }
    flush();
    return 0;
}

// ---- a flip's event against the IPU's own registers ----
// The IPU's control registers, from their start: the buffer the channel scans out, and the
// buffers marked ready for it. A ready bit is set by the driver at a flip and cleared by the
// IPU when it takes the buffer, at a frame's end.
const IPU_CHA_CUR_BUF = 0x23c;
const IPU_CHA_BUF0_RDY = 0x268;
const IPU_CHA_BUF1_RDY = 0x270;
var hog_from: i64 = 0;
var hog_until: i64 = 0;
var hogs_placed = std.atomic.Value(u32).init(0);

fn onCpu(pid: c_int, cpu: u8) bool {
    var mask: [32]u8 = @splat(0);
    mask[cpu / 8] |= @as(u8, 1) << @intCast(cpu % 8);
    return C.sched_setaffinity(pid, mask.len, &mask) == 0;
}

fn setFifo(prio: c_int) bool {
    return C.syscall(156, @as(c_int, 0), @as(c_int, 1), &prio) == 0; // sched_setscheduler on ARM EABI, SCHED_FIFO
}

/// Keeps the processor it is given from `hog_from` to `hog_until`, above every interrupt thread
/// and below the thread that flips.
fn hog(arg: ?*anyopaque) callconv(.c) ?*anyopaque {
    const cpu: *const u8 = @ptrCast(arg.?);
    if (onCpu(0, cpu.*) and setFifo(98)) _ = hogs_placed.fetchAdd(1, .monotonic);
    sleepUntil(hog_from);
    while (now() < hog_until) {}
    return null;
}

const PlaneFb = struct { plane: u32, prop: u32 };

/// The plane the screen's CRTC scans its first buffer out of, and that plane's FB_ID property:
/// what an atomic commit of a new buffer names.
fn planeFb(s: Screen) ?PlaneFb {
    var cap: [16]u8 = @splat(0);
    put64(&cap, 0, 3); // DRM_CLIENT_CAP_ATOMIC
    put64(&cap, 8, 1);
    if (C.ioctl(s.fd, DRM_SET_CLIENT_CAP, &cap) < 0) return null;
    var planes: [16]u32 = undefined;
    var res: [16]u8 = @splat(0);
    put64(&res, 0, @intFromPtr(&planes));
    put32(&res, 8, planes.len);
    if (C.ioctl(s.fd, DRM_GETPLANERESOURCES, &res) < 0) return null;
    for (planes[0..@min(get32(&res, 8), planes.len)]) |id| {
        var pl: [32]u8 = @splat(0);
        put32(&pl, 0, id);
        if (C.ioctl(s.fd, DRM_GETPLANE, &pl) < 0) continue;
        if (get32(&pl, 4) != s.crtc or get32(&pl, 8) != s.fb_a) continue;
        var ids: [48]u32 = undefined;
        var values: [48]u64 = undefined;
        var op: [32]u8 = @splat(0);
        put64(&op, 0, @intFromPtr(&ids));
        put64(&op, 8, @intFromPtr(&values));
        put32(&op, 16, ids.len);
        put32(&op, 20, id);
        put32(&op, 24, 0xeeeeeeee); // DRM_MODE_OBJECT_PLANE
        if (C.ioctl(s.fd, DRM_OBJ_GETPROPERTIES, &op) < 0) continue;
        for (ids[0..@min(get32(&op, 16), ids.len)]) |prop| {
            var gp: [64]u8 = @splat(0);
            put32(&gp, 16, prop);
            if (C.ioctl(s.fd, DRM_GETPROPERTY, &gp) < 0) continue;
            if (std.mem.eql(u8, std.mem.sliceTo(gp[24..56], 0), "FB_ID")) return .{ .plane = id, .prop = prop };
        }
    }
    return null;
}

/// An atomic commit of `fb` on the plane, with its event, returning when the flip is done:
/// the commit runs in this thread, and no worker of the kernel's has a part in it.
fn commitFb(s: Screen, to: PlaneFb, fb: u32) bool {
    var objs = [1]u32{to.plane};
    var counts = [1]u32{1};
    var props = [1]u32{to.prop};
    var values = [1]u64{fb};
    var a: [56]u8 = @splat(0);
    put32(&a, 0, 1); // DRM_MODE_PAGE_FLIP_EVENT, without DRM_MODE_ATOMIC_NONBLOCK
    put32(&a, 4, 1);
    put64(&a, 8, @intFromPtr(&objs));
    put64(&a, 16, @intFromPtr(&counts));
    put64(&a, 24, @intFromPtr(&props));
    put64(&a, 32, @intFromPtr(&values));
    return C.ioctl(s.fd, DRM_ATOMIC, &a) >= 0;
}

/// The plane's channel in the IPU's registers.
const Channel = struct {
    reg: [*]volatile u32,
    word: u32,
    bit: u32,

    fn ready(c: Channel) bool {
        return (c.reg[(IPU_CHA_BUF0_RDY + c.word) / 4] | c.reg[(IPU_CHA_BUF1_RDY + c.word) / 4]) & c.bit != 0;
    }
    fn current(c: Channel) bool {
        return c.reg[(IPU_CHA_CUR_BUF + c.word) / 4] & c.bit != 0;
    }
};

const Taken = struct { at: i64, done_us: i64, ready: bool, clear_us: i64, toggle_us: i64, set_us: i64 };

/// After a commit has returned and before its event is read: the event's own time, and how
/// long after it the IPU takes the buffer: no ready bit, and the current buffer no longer
/// `before`. Watched for a frame and a quarter. `set_us` is the last reading that still had
/// a ready bit: the buffer was not taken before then, whenever this thread came to look.
fn taken(s: Screen, c: Channel, before: bool, frame_ns: i64) ?Taken {
    const done = now();
    var t: Taken = .{ .at = 0, .done_us = 0, .ready = c.ready(), .clear_us = -1, .toggle_us = -1, .set_us = -1 };
    const e = flipEvent(s) orelse return null;
    const at = @as(i64, e.sec) * 1_000_000_000 + @as(i64, e.usec) * 1000;
    t.at = at;
    t.done_us = @divTrunc(done - at, 1000);
    if (t.ready) t.set_us = @max(0, t.done_us);
    const until = at + frame_ns + @divTrunc(frame_ns, 4);
    while (true) {
        const n = now();
        const ready = c.ready();
        if (ready and t.clear_us < 0) t.set_us = @max(0, @divTrunc(n - at, 1000));
        if (t.clear_us < 0 and !ready) t.clear_us = @max(0, @divTrunc(n - at, 1000));
        if (t.toggle_us < 0 and c.current() != before) t.toggle_us = @max(0, @divTrunc(n - at, 1000));
        if ((t.clear_us >= 0 and t.toggle_us >= 0) or n >= until) break;
    }
    return t;
}

fn flipsHeld(card: [*:0]const u8, cm: u32, channel: u32, cpus: [*:0]const u8, own: u8, frame_ns: i64, rounds: u32, held: u32, more: u32, idle_ms: i64) u8 {
    const mem = C.open("/dev/mem", O_RDONLY | O_SYNC | O_CLOEXEC);
    if (mem < 0) return fail("open /dev/mem {s}", .{errName(errno())});
    const page = C.mmap(null, 4096, 1, 1, mem, cm & ~@as(u32, 0xfff)); // PROT_READ, MAP_SHARED
    if (page == std.math.maxInt(usize)) return fail("map {s}", .{errName(errno())});
    const c: Channel = .{ .reg = @ptrFromInt(page + (cm & 0xfff)), .word = (channel / 32) * 4, .bit = @as(u32, 1) << @intCast(channel % 32) };
    const s = screen(card) orelse return 1;
    const to = planeFb(s) orelse return fail("no plane with the buffer, or no FB_ID: {s}", .{errName(errno())});
    // out of whatever group of processes this was started in, which may not have every
    // processor (the deck's root starts a shell in one confined to two): the root group has
    const procs = C.open("/sys/fs/cgroup/cgroup.procs", O_WRONLY);
    if (procs >= 0) {
        _ = C.write(procs, "0\n", 2);
        _ = C.close(procs);
    }
    // this thread on its own processor, above the threads that keep the others busy
    const own_cpu = onCpu(0, own);
    const own_cpu_errno = errno();
    const own_fifo = setFifo(99);
    const own_fifo_errno = errno();
    const own_placed = own_cpu and own_fifo;
    var hog_cpus: [8]u8 = undefined;
    var n_hogs: usize = 0;
    var it = std.mem.splitScalar(u8, std.mem.span(cpus), ',');
    while (it.next()) |cpu| {
        if (n_hogs == hog_cpus.len) break;
        hog_cpus[n_hogs] = std.fmt.parseInt(u8, cpu, 10) catch continue;
        n_hogs += 1;
    }
    if (n_hogs == 0 and held > 0) return fail("no processor to keep busy", .{});
    const late = @divTrunc(frame_ns, 4000); // a quarter of a frame, in microseconds
    var early: u32 = 0;
    var early_at_rest: u32 = 0;
    var voided: u32 = 0;
    var done: u32 = 0;
    // the first picture, a flip too where the display was on, is taken before the next is asked:
    // its commit returns at a frame's end, and the IPU takes the buffer a little after that
    sleepUntil(now() + 2 * frame_ns);
    var fb = s.fb_b;
    for (0..rounds) |i| {
        // at rest: the event gives the frames' phase
        if (idle_ms > 0) sleepUntil(now() + idle_ms * 1_000_000);
        var before = c.current();
        if (!commitFb(s, to, fb)) return fail("flip {s}", .{errName(errno())});
        fb = if (fb == s.fb_a) s.fb_b else s.fb_a;
        const rest = taken(s, c, before, frame_ns) orelse return fail("not a flip event", .{});
        say("rest {d} {d} {d} {d} {d}\n", .{ rest.done_us, @intFromBool(rest.ready), rest.clear_us, rest.toggle_us, rest.set_us });
        if (rest.set_us > late) early_at_rest += 1;
        done += 1;
        if (i >= held) continue;
        // the next frame's end the busy threads can be in place for, half a frame before it
        var end = rest.at + frame_ns;
        while (end - @divTrunc(frame_ns, 2) < now() + 1_000_000) end += frame_ns;
        hog_from = end - @divTrunc(frame_ns, 2);
        // the last frame's end the interrupt's thread is kept from: the flip follows that one
        end += frame_ns * more;
        hog_until = end + @divTrunc(frame_ns * 6, 10);
        var th: [8]usize = undefined;
        for (0..n_hogs) |h| {
            if (C.pthread_create(&th[h], null, hog, &hog_cpus[h]) != 0) return fail("thread", .{});
        }
        // the frame has ended and its interrupt's thread waits behind the busy ones: a flip
        // now is taken at a later frame's end, and its event belongs there
        sleepUntil(end + @divTrunc(frame_ns, 10));
        const asked = now();
        before = c.current();
        if (!commitFb(s, to, fb)) return fail("flip {s}", .{errName(errno())});
        const got = now();
        fb = if (fb == s.fb_a) s.fb_b else s.fb_a;
        const t = taken(s, c, before, frame_ns) orelse return fail("not a flip event", .{});
        for (th[0..n_hogs]) |x| _ = C.pthread_join(x, null);
        say("held {d} {d} {d} {d} {d} {d} {d}\n", .{ @divTrunc(asked - end, 1000), @divTrunc(got - asked, 1000), t.done_us, @intFromBool(t.ready), t.clear_us, t.toggle_us, t.set_us });
        // asked later than this, the busy threads had left or were leaving: no race was made
        if (asked - end > @divTrunc(frame_ns * 3, 10)) {
            voided += 1;
        } else if (t.set_us > late) {
            early += 1;
        }
        done += 1;
    }
    const placed = own_placed and hogs_placed.load(.monotonic) == @min(held, rounds) * n_hogs;
    say("placement processor {d} {s} fifo {s} busy-threads {d} of {d}\n", .{
        own,
        if (own_cpu) "ok" else errName(own_cpu_errno),
        if (own_fifo) "ok" else errName(own_fifo_errno),
        hogs_placed.load(.monotonic),
        @min(held, rounds) * n_hogs,
    });
    say("flips {d} early {d} early-at-rest {d} void {d} placed {d}\n", .{ done, early, early_at_rest, voided, @intFromBool(placed) });
    flush();
    return 0;
}

// where a kexec puts the three: the kernel where a loader would, low in the first 128 MiB it unpacks
// itself into, and the other two above what it unpacks to
const KEXEC_KERNEL = 0x1000_8000;
const KEXEC_ROOT = 0x1400_0000;
const KEXEC_TREE = 0x1600_0000;
const SYS_reboot = 88;
const SYS_kexec_load = 347;

const Segment = extern struct { from: usize, len: usize, to: usize, room: usize };

fn kexecLoad(files: [3][*:0]const u8) u8 {
    var segments: [3]Segment = undefined;
    for (&segments, files, [_]usize{ KEXEC_KERNEL, KEXEC_ROOT, KEXEC_TREE }) |*s, path, to| {
        const fd = C.open(path, O_RDONLY);
        if (fd < 0) return fail("{s}: {s}", .{ path, errName(errno()) });
        const len: usize = @intCast(C.lseek(fd, 0, 2));
        const from = C.mmap(null, len, 1, 2, fd, 0);
        if (from == std.math.maxInt(usize)) return fail("{s}: {s}", .{ path, errName(errno()) });
        s.* = .{ .from = from, .len = len, .to = to, .room = std.mem.alignForward(usize, len, 4096) };
    }
    if (C.syscall(SYS_kexec_load, @as(usize, KEXEC_KERNEL), @as(usize, 3), &segments, @as(usize, 0)) != 0) return fail("{s}", .{errName(errno())});
    return 0;
}

/// Restart with a word, as a program does to choose how the machine comes back (RESTART2).
fn restart(word: [*:0]const u8) u8 {
    C.sync();
    _ = C.syscall(SYS_reboot, @as(c_uint, 0xfee1dead), @as(c_uint, 672274793), @as(c_uint, 0xa1b2c3d4), word);
    return fail("{s}", .{errName(errno())});
}

fn kexecStart() u8 {
    C.sync();
    _ = C.syscall(SYS_reboot, @as(c_uint, 0xfee1dead), @as(c_uint, 672274793), @as(c_uint, 0x45584543), @as(usize, 0));
    return fail("{s}", .{errName(errno())});
}

pub fn main(init: std.process.Init.Minimal) u8 {
    const a = init.args.vector;
    if (a.len < 2) return fail("usage: xzt VERB ... (see xz/tests/emu/guest/xzt.zig)", .{});
    const verb = a[1];
    const rest = a[2..];
    if (eql(verb, "agent") and rest.len == 1) return agent(num(u16, rest[0]));
    if (eql(verb, "link") and rest.len >= 2) {
        const what = rest[0];
        const label = rest[1];
        if (eql(what, "read") and rest.len >= 4) return linkRead(label, num(u32, rest[2]), num(i64, rest[3]), rest.len > 4);
        if (eql(what, "given") and rest.len >= 3) return linkGiven(label, num(u32, rest[2]), rest.len > 3);
        if (eql(what, "write") and rest.len >= 3) return linkWrite(label, rest[2], rest.len > 3);
        if (eql(what, "asked")) return linkAsked(label);
        if (eql(what, "wait") and rest.len == 3) return linkWait(label, if (eql(rest[2], "asked")) null else num(c_int, rest[2]));
        if (eql(what, "short")) return linkShort(label);
        if (eql(what, "second")) return linkSecond(label);
        if (eql(what, "sequence") and rest.len == 4) return linkSequence(label, num(usize, rest[2]), num(u32, rest[3]));
        if (eql(what, "burst") and rest.len == 4) return linkBurst(label, num(usize, rest[2]), num(i64, rest[3]));
    }
    if (eql(verb, "listen") and rest.len == 3) return listen(rest[0], num(i64, rest[1]), rest[2]);
    if (eql(verb, "mute") and (rest.len == 3 or rest.len == 4)) return mute(rest[0], rest[1], rest[2], if (rest.len == 4) num(i64, rest[3]) else 0);
    if (eql(verb, "erp") and (rest.len == 3 or rest.len == 4)) return erpState(rest[0], rest[1], rest[2], if (rest.len == 4) num(i64, rest[3]) else 0);
    if (eql(verb, "uevents") and rest.len == 2) return uevents(num(i64, rest[0]), rest[1]);
    if (eql(verb, "ask") and rest.len == 0) return if (answer(ask() orelse return 1)) 0 else 1;
    if (eql(verb, "midi") and rest.len == 2) return midi(rest[0], num(usize, rest[1]));
    if (eql(verb, "input") and rest.len == 4 and eql(rest[1], "asked")) return inputAsked(rest[0], num(u32, rest[2]), num(i64, rest[3]));
    if (eql(verb, "input") and rest.len == 3) return input(rest[0], num(i64, rest[1]), num(u32, rest[2]));
    if (eql(verb, "spi") and rest.len == 3) return spi(rest[0], num(u32, rest[1]), rest[2]);
    if (eql(verb, "ubi")) return ubi(rest);
    if (eql(verb, "sleeps") and rest.len == 4) return sleeps(num(u8, rest[0]), num(c_int, rest[1]), num(usize, rest[2]), num(i64, rest[3]));
    if (eql(verb, "level") and rest.len == 2) return level(rest[0], @bitCast(num(u32, rest[1])));
    if (eql(verb, "pcm") and rest.len == 3) return pcm(rest[0], rest[1], num(u32, rest[2]));
    if (eql(verb, "drm") and rest.len == 2 and eql(rest[1], "off")) return screenOff(rest[0]);
    if (eql(verb, "drm") and rest.len == 3) return drm(rest[0], if (eql(rest[1], "asked")) null else num(i64, rest[1]), num(u32, rest[2]));
    if (eql(verb, "flips") and (rest.len == 9 or rest.len == 10)) return flipsHeld(rest[0], num(u32, rest[1]), num(u32, rest[2]), rest[3], num(u8, rest[4]), num(i64, rest[5]), num(u32, rest[6]), num(u32, rest[7]), num(u32, rest[8]), if (rest.len == 10) num(i64, rest[9]) else 0);
    if (eql(verb, "kexec") and rest.len == 3) return kexecLoad(.{ rest[0], rest[1], rest[2] });
    if (eql(verb, "kexec") and rest.len == 1 and eql(rest[0], "start")) return kexecStart();
    if (eql(verb, "restart") and rest.len == 1) return restart(rest[0]);
    if (eql(verb, "gpio") and rest.len == 1) return gpio(rest[0]);
    if (eql(verb, "wdt") and rest.len == 4) return wdt(rest[0], num(i32, rest[1]), num(u32, rest[2]), num(i64, rest[3]));
    return fail("xzt: no such verb or wrong arguments", .{});
}
