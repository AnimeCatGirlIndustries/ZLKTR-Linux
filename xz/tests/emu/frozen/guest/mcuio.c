// SPDX-License-Identifier: GPL-3.0-only
/*
 * mcuio: talk to one microcontroller's device node (/dev/mcu-<label>, xz-linux's mculink driver) the
 * way the deck program does, for the emulator check.
 *
 *   mcuio dump <label> <n> <timeout_ms>   read up to n frames; one line each:
 *                                         "<seq> <len> <t_ns> b0 .. b7 .. <last byte>"
 *   mcuio records <label> <n> <timeout_ms> read up to n records of any kind, in the order
 *                                         read: frames as dump prints them, a state as
 *                                         "state <state> <reason> <seq> <t_ns>"
 *   mcuio state <label>                   the first record after opening, which is the
 *                                         device's state: the same "state ..." line
 *   mcuio send <label> <len> <byte>       write one frame: bytes byte, byte+1, ...
 *   mcuio sequence <label> <len> <count> <reader>  write count distinct frames without blocking,
 *                                         each when poll says the node is writable (bytes 0-1
 *                                         the frame number, big endian); with reader 1 a
 *                                         second thread reads the node all the while.
 *                                         Prints "written N refused R read F"
 *   mcuio trysend <label> <len> <byte>    the same without waiting: "sent" or the error, then
 *                                         "writable" or "full" as poll says after it
 *   mcuio wait <label> <timeout_ms>       poll for a frame without reading it: "readable" or
 *                                         "timeout" (the state record every open begins
 *                                         with is read first)
 *   mcuio short <label>                   read with a buffer one byte too small; prints errno name
 *   mcuio uevents <timeout_ms>            the kernel's device events for the nodes until the
 *                                         time is up: "<action> <subsystem> <devname>" each
 *
 * A read is a 16-byte little-endian header (u64 t_ns, u32 seq, u16 len, u16 kind) and then
 * len bytes: a frame (kind 0) or the device's state (kind 1: state, reason, two zero bytes).
 * xz-linux's xz docs, mculink/spec/README.md#devmcu-label.
 */
#include <errno.h>
#include <pthread.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <linux/netlink.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define HEADER 16
#define MAX_FRAME 256
#define KIND_STATE 1

static void on_alarm(int s) { (void)s; }

static uint16_t kind_of(const unsigned char *r) { uint16_t k; memcpy(&k, r + 14, 2); return k; }

static void print_state(const unsigned char *r)
{
    uint64_t t; uint32_t seq;
    memcpy(&t, r, 8); memcpy(&seq, r + 8, 4);
    printf("state %u %u %u %llu\n", r[HEADER], r[HEADER + 1], seq, (unsigned long long)t);
}

/* Device events from the kernel, for the nodes' subsystem, until the time is up. */
static int uevents(int ms)
{
    struct sockaddr_nl addr = { .nl_family = AF_NETLINK, .nl_groups = 1 };
    char buf[4096];
    int s = socket(AF_NETLINK, SOCK_DGRAM, NETLINK_KOBJECT_UEVENT);
    if (s < 0 || bind(s, (struct sockaddr *)&addr, sizeof addr) < 0) { perror("uevent socket"); return 1; }
    printf("listening\n"); fflush(stdout);
    struct pollfd p = { .fd = s, .events = POLLIN };
    struct timespec a, b;
    clock_gettime(CLOCK_MONOTONIC, &a);
    for (;;) {
        clock_gettime(CLOCK_MONOTONIC, &b);
        long left = ms - ((b.tv_sec - a.tv_sec) * 1000 + (b.tv_nsec - a.tv_nsec) / 1000000);
        if (left <= 0 || poll(&p, 1, left) <= 0) return 0;
        ssize_t n = recv(s, buf, sizeof buf - 1, 0);
        if (n <= 0) continue;
        buf[n] = 0;
        const char *action = "", *subsystem = "", *devname = "";
        for (char *q = buf; q < buf + n; q += strlen(q) + 1) {
            if (!strncmp(q, "ACTION=", 7)) action = q + 7;
            if (!strncmp(q, "SUBSYSTEM=", 10)) subsystem = q + 10;
            if (!strncmp(q, "DEVNAME=", 8)) devname = q + 8;
        }
        if (!strncmp(devname, "mcu-", 4)) { printf("%s %s %s\n", action, subsystem, devname); fflush(stdout); }
    }
}

static volatile int sequence_done;
static int sequence_fd;
static long sequence_read;

static void *sequence_reader(void *unused)
{
    unsigned char rec[HEADER + 512];
    (void)unused;
    struct pollfd p = { .fd = sequence_fd, .events = POLLIN };
    while (!sequence_done) {
        if (poll(&p, 1, 50) > 0 && (p.revents & POLLIN)) {
            ssize_t n = read(sequence_fd, rec, sizeof rec);
            if (n > HEADER && kind_of(rec) == 0) sequence_read++;
        }
    }
    return 0;
}

static int sequence(const char *path, unsigned len, unsigned count, int reader)
{
    unsigned char f[512];
    if (len > sizeof f || len < 2) return 2;
    sequence_fd = open(path, (reader ? O_RDWR : O_WRONLY) | O_NONBLOCK);
    if (sequence_fd < 0) { perror(path); return 1; }
    pthread_t th;
    if (reader && pthread_create(&th, 0, sequence_reader, 0)) return 1;
    unsigned written = 0, refused = 0;
    struct pollfd p = { .fd = sequence_fd, .events = POLLOUT };
    while (written < count) {
        if (poll(&p, 1, 5000) <= 0) break;
        for (unsigned k = 0; k < len; k++) f[k] = (unsigned char)(written * 7 + k);
        f[0] = written >> 8; f[1] = written & 0xff;
        if (write(sequence_fd, f, len) == (ssize_t)len) written++;
        else if (errno == EAGAIN) refused++;
        else { printf("%s\n", strerror(errno)); break; }
    }
    sequence_done = 1;
    if (reader) pthread_join(th, 0);
    printf("written %u refused %u read %ld\n", written, refused, sequence_read);
    return 0;
}

int main(int argc, char **argv)
{
    unsigned char r[HEADER + MAX_FRAME];
    char path[64];

    if (argc < 3) {
        fprintf(stderr, "usage: mcuio dump|records <label> <n> <timeout_ms> | state <label> | send <label> <len> <byte> | "
                        "trysend <label> <len> <byte> | wait <label> <timeout_ms> | short <label> | uevents <timeout_ms>\n");
        return 2;
    }
    if (!strcmp(argv[1], "uevents"))
        return uevents(atoi(argv[2]));
    snprintf(path, sizeof path, "/dev/mcu-%s", argv[2]);
    if (argc >= 6 && !strcmp(argv[1], "sequence")) {
        char seqpath[64];
        snprintf(seqpath, sizeof seqpath, "/dev/mcu-%s", argv[2]);
        return sequence(seqpath, atoi(argv[3]), atoi(argv[4]), atoi(argv[5]));
    }
    /* a node has one reader: a sender must not open it for reading, which would start the
     * reader's stream again with the device's state */
    int fd = open(path, strcmp(argv[1], "send") && strcmp(argv[1], "trysend") ? O_RDONLY : O_WRONLY);
    if (fd < 0) { perror(path); return 1; }

    if (!strcmp(argv[1], "state")) {
        ssize_t got = read(fd, r, sizeof r);
        if (got != HEADER + 4 || kind_of(r) != KIND_STATE) { printf("bad first read %zd\n", got); return 1; }
        print_state(r);
        return 0;
    }
    if (argc >= 5 && (!strcmp(argv[1], "dump") || !strcmp(argv[1], "records"))) {
        int all = !strcmp(argv[1], "records");
        struct sigaction sa;
        memset(&sa, 0, sizeof sa); sa.sa_handler = on_alarm; sigaction(SIGALRM, &sa, 0);
        int n = atoi(argv[3]), ms = atoi(argv[4]);
        /* ualarm takes under a second only; a timer takes any length */
        struct itimerval it = { .it_value = { .tv_sec = ms / 1000, .tv_usec = (ms % 1000) * 1000 } };
        setitimer(ITIMER_REAL, &it, 0);
        for (int i = 0; i < n; i++) {
            ssize_t got = read(fd, r, sizeof r);
            if (got < HEADER) { printf("end\n"); return 0; }
            uint64_t t; uint32_t seq; uint16_t len;
            memcpy(&t, r, 8); memcpy(&seq, r + 8, 4); memcpy(&len, r + 12, 2);
            if (got != HEADER + len) { printf("bad read %zd for len %u\n", got, len); return 1; }
            if (kind_of(r) == KIND_STATE) {
                /* dump counts and prints frames only */
                if (all) print_state(r); else i--;
                continue;
            }
            printf("%u %u %llu", seq, len, (unsigned long long)t);
            for (int k = 0; k < 8; k++) printf(" %02x", r[HEADER + k]);
            printf(" .. %02x\n", r[HEADER + len - 1]);
        }
        return 0;
    }
    if (argc >= 5 && !strcmp(argv[1], "send")) {
        unsigned len = atoi(argv[3]), b = strtoul(argv[4], 0, 0);
        if (len > sizeof r) len = sizeof r;
        for (unsigned k = 0; k < len; k++) r[k] = b + k;
        if (write(fd, r, len) != (ssize_t)len) { printf("%s\n", strerror(errno)); return 1; }
        printf("sent\n");
        return 0;
    }
    if (argc >= 5 && !strcmp(argv[1], "trysend")) {
        /* one non-blocking write: "sent" or the error; then whether the node is writable */
        unsigned len = atoi(argv[3]), b = strtoul(argv[4], 0, 0);
        if (len > sizeof r) len = sizeof r;
        for (unsigned k = 0; k < len; k++) r[k] = b + k;
        fcntl(fd, F_SETFL, O_NONBLOCK);
        ssize_t n = write(fd, r, len);
        struct pollfd p = { .fd = fd, .events = POLLOUT };
        poll(&p, 1, 0);
        printf("%s %s\n", n == (ssize_t)len ? "sent" : strerror(errno), (p.revents & POLLOUT) ? "writable" : "full");
        return 0;
    }
    if (argc >= 4 && !strcmp(argv[1], "wait")) {
        /* every open begins with the device's state: that is not what is waited for */
        fcntl(fd, F_SETFL, O_NONBLOCK);
        ssize_t first = read(fd, r, sizeof r);
        if (first != HEADER + 4 || kind_of(r) != KIND_STATE) { printf("bad first read %zd\n", first); return 1; }
        struct pollfd p = { .fd = fd, .events = POLLIN };
        int n = poll(&p, 1, atoi(argv[3]));
        printf("%s\n", n > 0 && (p.revents & POLLIN) ? "readable" : "timeout");
        return 0;
    }
    if (!strcmp(argv[1], "short")) {
        /* the shortest reply is 20 bytes, so this buffer is too small for any device */
        fcntl(fd, F_SETFL, O_NONBLOCK);
        ssize_t got = read(fd, r, HEADER + 19);
        printf("%s\n", got < 0 ? strerror(errno) : "read succeeded");
        return 0;
    }
    return 2;
}
