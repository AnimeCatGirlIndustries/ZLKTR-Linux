// SPDX-License-Identifier: GPL-2.0
/*
 * mculink: the links to the deck's microcontrollers, one device per microcontroller.
 *
 * The XDJ-XZ's SoC is SPI master to five microcontrollers. Each has a node
 * in the device tree whose compatible says what kind it is; for each one that binds, this
 * driver (built in) makes /dev/mcu-<label> and moves that microcontroller's frames. The
 * interface is xz/docs/mculink/spec/README.md, each microcontroller's protocol beside it.
 *
 * Two halves. link.zig decides: when a device transfers, what a read returns, what is
 * sent, when a device is not answering. This file makes every kernel call: the SPI driver, the line's
 * interrupt, the timer, the device node, the power switch's input device, the power-off
 * handler, the locks, debugfs. It holds no policy and one table: what each kind of
 * microcontroller is.
 *
 * Locking: each device has a mutex, held around every call into link.zig, so that half is
 * single-threaded per device. It is not held across the SPI transfer: a reader or writer
 * never waits for the bus. A device's transfers come only from its work item, which never
 * runs twice at once.
 */
#include <linux/module.h>
#include <linux/atomic.h>
#include <linux/debugfs.h>
#include <linux/fs.h>
#include <linux/gpio/consumer.h>
#include <linux/delay.h>
#include <linux/hrtimer.h>
#include <linux/input.h>
#include <linux/interrupt.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/kthread.h>
#include <linux/sched.h>
#include <linux/mfd/syscon.h>
#include <linux/miscdevice.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/poll.h>
#include <linux/reboot.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/spi/spi.h>
#include <linux/string.h>
#include <linux/types.h>
#include <linux/uaccess.h>
#include <linux/unaligned.h>
#include <linux/vmalloc.h>
#include <linux/wait.h>
#include <linux/workqueue.h>

#define MCULINK_MAX		8	/* devices; the XZ has five. link.zig's max_links */
#define MCULINK_MAX_FRAME	256	/* link.zig's max_frame */
#define MCULINK_HEADER		16
#define MCULINK_LABEL		16

/*
 * What a kind of microcontroller is, by its compatible: link.zig's Kind, field for field.
 * The numbers are stock's on the unit (xz/docs/mculink/spec/README.md, the table of
 * kinds): this table is the one place they are written.
 */
struct mculink_kind {
	u32 read_len;	/* the reply: what a frame record carries */
	u32 write_len;	/* a frame the program writes */
	u32 check_len;	/* bytes of the reply its check covers */
	u32 period_ns;	/* polled every so often; 0: written, or gated by its ready line */
	u32 rearm_ns;	/* framed by its chip select: the least time from a transfer's end to
			 * the next one's start, while its port arms again; 0: gated */
	bool power;	/* the power controller: the power switch, the last frame */
	u8 standby_byte0;	/* the mixer, a jog: byte 0 of a frame of zeros with the standby
				 * request before the power goes; 0: no such request */
	bool written;	/* transfers once for each frame written, never otherwise */
	u16 counter_at;	/* where the frame's counter is, high byte first; 0: none */
};

/*
 * The power controller arms its port again 0.4 to 0.85 ms after its select goes high (its
 * firmware run in a harness by the kernel position, 2026-12-05); a transfer begun sooner
 * reads back zeros and its frame is not taken.
 */
static const struct mculink_kind kind_power = {
	.read_len = 36, .write_len = 116, .check_len = 32, .period_ns = 2 * NSEC_PER_MSEC,
	.rearm_ns = NSEC_PER_MSEC, .power = true,
};
/*
 * The panel microcontroller's port on this bus is its update port (the schematic's "For Update
 * from i.MX"; panel.md): nothing on the deck needs a transfer on it, so it is written, never
 * polled. Its firmware reads the select once per scan tick (at least 120 us apart, up to 144 us
 * in the firmware harness), arms the port at the third high reading after a low one and
 * enables it at the fourth: 0.55 ms at the latest in the harness, up to 1 ms in stock's trace
 * (the harness, the kernel position, 2026-12-06). Twice that. The select's least low time,
 * so that a reading sees it, is the tree's spi-cs-hold-delay-ns.
 */
static const struct mculink_kind kind_panel = {
	.read_len = 20, .write_len = 20, .check_len = 16, .rearm_ns = 2 * NSEC_PER_MSEC, .written = true,
};
/* the mixer's and a jog's counters, stock's on the wire (notes/write-ring.md): the driver's */
static const struct mculink_kind kind_mixer = {
	.read_len = 56, .write_len = 96, .check_len = 52, .standby_byte0 = 0xa0, .counter_at = 8,
};
static const struct mculink_kind kind_jog = {
	.read_len = 24, .write_len = 148, .check_len = 20, .standby_byte0 = 0x80, .counter_at = 78,
};

/* How long the power-off waits for the power controller to remove the supply. */
#define MCULINK_POWER_OFF_WAIT_MS	3000

/* How long the power-off waits for the mixer and the jogs to answer their standby request,
 * all asked at once: stock waits for each answer with no limit; the mixer gives it 11 passes
 * of its system task after the request, about 11 ms (mixer.md), a jog in its reply two
 * transfers after the frame (jog.md). One that does not answer is said and does not hold
 * the power-off longer. */
#define MCULINK_STANDBY_WAIT_MS		500

/* How long MCULINK_IOC_OUTPUTS_WAIT with 2 waits for the mute to open: a cold start's
 * 12.68 s after the resets' release (power-controller.md, "The mute"), and margin. */
#define MCULINK_OPEN_WAIT_MS		20000

/*
 * Whether this boot followed a supply-on or a warm reset, and whether a run since the supply-on
 * saw the power controller's mute open: two bits of the SRC's GPR10, which only a power-on
 * reset clears (i.MX 6Dual/6Quad reference manual, rev. 2, 60.7.16 SRC_GPR10, p. 5085: bits
 * 31 to 28 and 24 to 0 "Read/write bits, for general purpose. NOTE: Reset only by POR").
 * The power controller's power-down and its supply-on are the SoC's only power-on reset; a
 * restart, a kexec and the watchdog keep the bits, as the controller keeps its state.
 *
 * Bits 0 and 1, of the 25 low general-purpose bits. Not the others: bit 30 is the ROM's
 * PERSIST_SECONDARY_BOOT and bit 29 its PERSIST_BLOCK_REWRITE (8.4.7, Table 8-7 "Persistent
 * Bits", p. 387), bit 30 also the recovery tree's reboot mode and xz-uboot's secondary boot;
 * 27 to 25 the cores' error status (Table 8-7); bit 28 U-Boot's boot-mode switch, which sends
 * the ROM to GPR9 for its boot configuration. GPR9 is "Reserved for Internal Use" (60.7.15,
 * p. 5084) and GPR1 to GPR8 hold the cores' entry points and arguments (Table 8-7), which the
 * kernel writes. Each bit is read, modified and written alone.
 *
 *   COLD_SEEN  set by the power controller's first binding of a boot: found clear, the boot
 *              followed a supply-on; found set, a warm reset
 *   RELEASED   set when the controller takes the mute's release (it opens 2 s later whatever
 *              the SoC does next, a restart included); cleared at a cold boot's first binding
 */
#define MCULINK_SRC_GPR10		0x44
#define MCULINK_GPR10_COLD_SEEN		BIT(0)
#define MCULINK_GPR10_RELEASED		BIT(1)

/* How long a state may wait to go out on the wire before the link is taken as not answering:
 * the power controller is polled every 2 ms. */
#define MCULINK_SENT_WAIT_MS		500

/* link.zig's stall_ns, for the log line: a gated line asserted this long after a transfer
 * without going away is clocked again */
#define MCULINK_STALL_MS		500

/*
 * What a program sets of the power controller's frame, which the driver composes: link.zig's
 * PowerState, field for field. The argument of MCULINK_IOC_POWER_SET and _GET.
 */
struct mculink_power_state {
	__u8 lights[2][52];	/* the two decks' light blocks, sent bytes 0 to 51 and 52 to 103 */
	__u8 mute_off;		/* byte 109 bit 0, bMuteOff. 1: the analogue mute's release is requested */
	__u8 standby_light;	/* 1: the standby light is lit */
	__u8 reserved[2];	/* zero */
};

/* link.zig */
int mculink_link_add(u32 index, const struct mculink_kind *kind, u64 now);
void mculink_link_opened(u32 index);
void mculink_link_gate(u32 index, u32 period_ns, bool grid);
void mculink_link_level(u32 index, u8 level);
void mculink_link_remove(u32 index);
int mculink_link_step(u32 index, u64 now, bool line, bool anew, u8 *tx_out, s64 *wake_ns, bool *stalled);
int mculink_link_done(u32 index, bool ok, const u8 *rx, u64 start, u64 edge, u64 after);
int mculink_link_switch(u32 index);
bool mculink_link_power_off(u32 index);
int mculink_link_outputs(u32 index, bool up, u64 now);
int mculink_link_outputs_state(u32 index);
bool mculink_link_outputs_waited(u32 index, u32 v);
int mculink_link_mute_start(u32 index, bool warm, bool released, u64 before_ns);
int mculink_link_power_set(u32 index, const struct mculink_power_state *state, u64 now);
int mculink_link_power_get(u32 index, struct mculink_power_state *out);
void mculink_link_released(u32 index, u64 now);
void mculink_link_held(u32 index);
int mculink_link_counter(u32 index);
bool mculink_link_standby(u32 index, u64 now);
bool mculink_link_standby_prepared(u32 index);
int mculink_link_write(u32 index, const u8 *frame, u32 len, u64 now);
bool mculink_link_writable(u32 index);
int mculink_link_read(u32 index, u8 *out, u32 cap);
bool mculink_link_readable(u32 index);
void mculink_link_counters(u32 index, u64 out[6]);
void mculink_link_realigned(u32 index, bool ok, u64 after);

/*
 * A gated link's pace, as set in debugfs: it is the label's, so it stands while the link is
 * unbound and bound again, until the next boot (the driver is built in).
 */
struct mculink_gate {
	char label[MCULINK_LABEL];	/* empty: the slot is free */
	u32 period_us;			/* 0: none, each assertion of the line at once */
	u32 grid;			/* 1: a grid of marks; 0: the least time from start to start */
};

struct mculink_dev {
	struct spi_device *spi;		/* NULL: the slot is free */
	struct gpio_desc *line;		/* the ready line; NULL on a polled or a written device */
	struct mculink_gate *gate;	/* a gated device's pace; NULL on another */
	int irq;
	struct input_dev *key;		/* the power switch; NULL but on the power controller */
	u32 index;
	bool live;			/* bound; false from the start of remove */
	u32 generation;			/* grows each time the slot is bound */
	bool power;			/* the power controller: the only node that takes the power calls */
	bool standby;			/* the mixer, a jog: its link goes on at a power-off, for the standby request */
	u32 prepared_ms;		/* at a power-off: 1 + ms from the standby request to its answer; 0 not yet */
	bool counter;			/* its frames carry the driver's counter */
	struct regmap *src;		/* the power controller: the SRC, for GPR10's two bits; or NULL */
	bool reader;			/* a file of this binding is open for reading; under lock */
	u32 writers;			/* files of this binding open for writing; under lock */
	char label[MCULINK_LABEL];
	char name[4 + MCULINK_LABEL];	/* "mcu-<label>" */
	struct miscdevice misc;
	/* the first transfers after binding, kept for debugfs (mculink_first_keep()) */
	struct dentry *first_file;
	struct debugfs_blob_wrapper first_blob;
	u8 *first;
	u32 first_n, first_rec, first_len;
	struct mutex lock;		/* around every call into link.zig */
	wait_queue_head_t readers;
	atomic64_t edge_ns;		/* when the line was asserted, until a transfer takes it */
	atomic_t asserts;		/* asserting edges of the line seen, ever */
	int asserts_at_transfer;	/* that count just before the last transfer began */
	struct work_struct work;	/* a gated or a written device's transfers, on mculink_wq */
	/*
	 * A polled device's transfers (the power controller) run on a worker of their own at the
	 * lowest real-time priority, so a gated device clocked at every assertion of its line
	 * cannot keep them from their period: the power controller's link carries the power
	 * switch and the power-off.
	 */
	struct kthread_worker *kw;
	struct kthread_work kwork;
	struct hrtimer timer;
	u8 *tx;				/* MCULINK_MAX_FRAME each, DMA-safe */
	u8 *rx;
};

static struct mculink_dev devs[MCULINK_MAX];
static struct mculink_gate mculink_gates[MCULINK_MAX];	/* under devs_lock */
static DEFINE_MUTEX(devs_lock);		/* probe and remove pick and release slots */
static struct workqueue_struct *mculink_wq;
static struct dentry *mculink_debugfs;
static u8 mculink_level = 2;		/* the trial's: the decks' lights, 0 to 3; 2 as shipped */

static void mculink_first_keep(struct mculink_dev *d, bool ok, u64 after, int len);

/*
 * The compiler's memory helpers for link.o. On 32-bit ARM, code not built by the kernel's
 * own compiler flags calls these EABI names for a copy or a fill; the kernel has memcpy and
 * memset but not these, so they are supplied here. Note the EABI's argument order for a
 * fill: (dest, n, value).
 */
void __aeabi_memcpy(void *dest, const void *src, size_t n);
void __aeabi_memcpy4(void *dest, const void *src, size_t n);
void __aeabi_memcpy8(void *dest, const void *src, size_t n);
void __aeabi_memmove(void *dest, const void *src, size_t n);
void __aeabi_memmove4(void *dest, const void *src, size_t n);
void __aeabi_memmove8(void *dest, const void *src, size_t n);
void __aeabi_memset(void *dest, size_t n, int c);
void __aeabi_memset4(void *dest, size_t n, int c);
void __aeabi_memset8(void *dest, size_t n, int c);
void __aeabi_memclr(void *dest, size_t n);
void __aeabi_memclr4(void *dest, size_t n);
void __aeabi_memclr8(void *dest, size_t n);

void __aeabi_memcpy(void *dest, const void *src, size_t n) { memcpy(dest, src, n); }
void __aeabi_memcpy4(void *dest, const void *src, size_t n) { memcpy(dest, src, n); }
void __aeabi_memcpy8(void *dest, const void *src, size_t n) { memcpy(dest, src, n); }
void __aeabi_memmove(void *dest, const void *src, size_t n) { memmove(dest, src, n); }
void __aeabi_memmove4(void *dest, const void *src, size_t n) { memmove(dest, src, n); }
void __aeabi_memmove8(void *dest, const void *src, size_t n) { memmove(dest, src, n); }
void __aeabi_memset(void *dest, size_t n, int c) { memset(dest, c, n); }
void __aeabi_memset4(void *dest, size_t n, int c) { memset(dest, c, n); }
void __aeabi_memset8(void *dest, size_t n, int c) { memset(dest, c, n); }
void __aeabi_memclr(void *dest, size_t n) { memset(dest, 0, n); }
void __aeabi_memclr4(void *dest, size_t n) { memset(dest, 0, n); }
void __aeabi_memclr8(void *dest, size_t n) { memset(dest, 0, n); }

/* ---- the bus: interrupt, timer, work ----------------------------------------------------- */

static bool mculink_line(struct mculink_dev *d)
{
	return d->line && gpiod_get_value_cansleep(d->line) > 0;
}

/*
 * The power switch moved, or was read for the first time. Switched off is a press of
 * KEY_POWER: a key, because nothing may hold it down, and whoever reads the device
 * late still finds the level in the node's "switch" attribute.
 *
 * Switched on again after that press, before the kernel powers off (`back`): the power
 * controller has been waiting 100 s for the power-down since the switch went off, and on
 * the switch going on it gives itself the power-down 3 to 4 ms later, whatever the SoC does,
 * and cuts the supply 318 ms after that (the firmware, executed: power-controller.md). The
 * machine then starts again from a hard reset with nothing unmounted. With the root on UBIFS
 * a cut in the middle of a write is the risk, so the filesystems are synced and remounted
 * read-only now: emergency_sync() and emergency_remount() queue that work and return at once.
 */
static void mculink_switch_changed(struct mculink_dev *d, int on, bool back)
{
	dev_info(&d->spi->dev, "the power switch is %s\n", on ? "on" : "off");
	/* a reader of the switch attribute may wait for this in poll() */
	sysfs_notify(&d->misc.this_device->kobj, NULL, "switch");
	if (back) {
		dev_warn(&d->spi->dev, "the power switch is back on after off: the power controller cuts the supply in about 0.3 s; syncing and remounting the filesystems read-only\n");
		emergency_sync();
		emergency_remount();
		return;
	}
	if (on || !d->key)
		return;
	input_report_key(d->key, KEY_POWER, 1);
	input_sync(d->key);
	input_report_key(d->key, KEY_POWER, 0);
	input_sync(d->key);
}

/*
 * The power controller took the mute's release with a frame (link.zig, Mute): from now it
 * opens 2 s later whatever the SoC does, so it is marked in GPR10 now, for a warm start that
 * comes before the opening to find it open too.
 */
static void mculink_mute_taken(struct mculink_dev *d)
{
	if (d->src)
		regmap_update_bits(d->src, MCULINK_SRC_GPR10, MCULINK_GPR10_RELEASED, MCULINK_GPR10_RELEASED);
	dev_info(&d->spi->dev, "the power controller has taken the mute's release: it opens 2 s on\n");
}

/*
 * The power controller's mute opened, by its firmware's timing: the waiting outputs calls with
 * 2 are woken. Checked on every transfer of the power controller, which is polled every 2 ms
 * from binding to the power-off whether its transfers work or not: the opening is seen within
 * one period of its time, with no timer of its own.
 */
static void mculink_mute_opened(struct mculink_dev *d)
{
	dev_info(&d->spi->dev, "the analogue mute is open, by the power controller's timing\n");
	wake_up_interruptible(&d->readers);
}

/* the power-off's standby request: when it was made, and its answers' wait */
static ktime_t mculink_standby_asked;
static bool mculink_standby_asking;
static DECLARE_WAIT_QUEUE_HEAD(mculink_standby_wq);

static void mculink_work(struct work_struct *work);
static void mculink_kwork(struct kthread_work *work);

/* run the device's transfer path: on its own real-time worker if polled, else on mculink_wq */
static void mculink_kick(struct mculink_dev *d)
{
	if (d->kw)
		kthread_queue_work(d->kw, &d->kwork);
	else
		queue_work(mculink_wq, &d->work);
}

/* wait for a transfer on the bus to end and keep the path from running again */
static void mculink_cancel(struct mculink_dev *d)
{
	if (d->kw)
		kthread_cancel_work_sync(&d->kwork);
	else
		cancel_work_sync(&d->work);
}

static irqreturn_t mculink_line_irq(int irq, void *data)
{
	struct mculink_dev *d = data;

	/*
	 * The line was asserted. If it is not any more, a transfer has answered that assertion
	 * before this handler ran (it is a thread, and may be late): the time now is not the next
	 * frame's, and there is nothing to clock. One late by more, the line back already, stands
	 * for the new assertion.
	 */
	if ((gpiod_cansleep(d->line) ? gpiod_get_value_cansleep(d->line) : gpiod_get_value(d->line)) <= 0)
		return IRQ_HANDLED;
	/* the time a frame is stamped with: the first assertion since the last transfer */
	atomic64_cmpxchg(&d->edge_ns, 0, ktime_get_ns());
	/* the line asserted anew: link.zig clocks a gated device once per assertion */
	atomic_inc(&d->asserts);
	mculink_kick(d);
	return IRQ_HANDLED;
}

static enum hrtimer_restart mculink_timer(struct hrtimer *timer)
{
	struct mculink_dev *d = container_of(timer, struct mculink_dev, timer);

	mculink_kick(d);
	return HRTIMER_NORESTART;
}

/*
 * Run when the device's line is asserted, when a frame is written, and when the time link.zig
 * asked for is up (a polled device: its period). Transfers for as long as link.zig says so,
 * then arms the timer if it wants to be run again without an event.
 */
static void mculink_run(struct mculink_dev *d)
{
	s64 wake = -1;

	while (d->live) {
		struct spi_transfer t = { };
		u64 start, edge, after;
		int len, ret, queued, moved, on;
		bool waiting, anew, stalled, prepared = false;

		mutex_lock(&d->lock);
		start = ktime_get_ns();
		/* a written frame that goes out with this transfer frees the slot for a writer */
		waiting = !mculink_link_writable(d->index);
		/* an asserting edge since the last transfer began: the line was asserted anew */
		anew = atomic_read(&d->asserts) != d->asserts_at_transfer;
		if (d->gate)
			mculink_link_gate(d->index, READ_ONCE(d->gate->period_us) * NSEC_PER_USEC,
					  READ_ONCE(d->gate->grid));
		if (d->power)
			mculink_link_level(d->index, READ_ONCE(mculink_level));
		len = mculink_link_step(d->index, start, mculink_line(d), anew, d->tx, &wake, &stalled);
		/* no transfer, but the device's state may have changed: that is a record too */
		queued = !len && mculink_link_readable(d->index);
		mutex_unlock(&d->lock);
		if (!len) {
			if (queued)
				wake_up_interruptible(&d->readers);
			break;
		}

		if (len < 0) {
			/*
			 * The device has slipped by -len bits (its replies pass once moved by that
			 * many): one word of that many bits, zeros out, brings its frame back onto
			 * ours. The reply is not a frame.
			 */
			u8 zero = 0, scratch;

			t.tx_buf = &zero;
			t.rx_buf = &scratch;
			t.len = 1;
			t.bits_per_word = -len;
			ret = spi_sync_transfer(d->spi, &t, 1);
			after = ktime_get_ns();
			mutex_lock(&d->lock);
			mculink_link_realigned(d->index, ret == 0, after);
			mutex_unlock(&d->lock);
			dev_warn(&d->spi->dev, "its frame had slipped %d bits: %d bits clocked to bring it back%s\n",
				 -len, -len, ret ? " (the transfer failed)" : "");
			continue;
		}

		if (stalled)
			dev_warn_ratelimited(&d->spi->dev, "its ready line has stayed asserted %u ms since the last transfer without going away: clocked again\n",
					     MCULINK_STALL_MS);
		/*
		 * An edge from here on is an assertion after this transfer began: the line was
		 * asserted when it was decided, so a later asserting edge follows its going away.
		 */
		d->asserts_at_transfer = atomic_read(&d->asserts);
		/* one full-duplex transfer, 8-bit words: wire order both ways */
		t.tx_buf = d->tx;
		t.rx_buf = d->rx;
		t.len = len;
		ret = spi_sync_transfer(d->spi, &t, 1);
		edge = atomic64_xchg(&d->edge_ns, 0);
		after = ktime_get_ns();

		mutex_lock(&d->lock);
		moved = mculink_link_done(d->index, ret == 0, d->rx, start, edge, after);
		mculink_first_keep(d, ret == 0, after, len);
		on = mculink_link_switch(d->index);
		/* a frame, or a failure that changed the device's state */
		queued = mculink_link_readable(d->index);
		/*
		 * At a power-off, the first reply that says "standby prepared". The acquire pairs
		 * with the power-off's release: the request's time is written before it is asked.
		 */
		if (d->standby && smp_load_acquire(&mculink_standby_asking) && !d->prepared_ms &&
		    mculink_link_standby_prepared(d->index)) {
			WRITE_ONCE(d->prepared_ms, 1 + ktime_ms_delta(ktime_get(), mculink_standby_asked));
			prepared = true;
		}
		mutex_unlock(&d->lock);
		if (moved & 1)
			mculink_switch_changed(d, on, moved & 2);
		if (moved & 8)
			mculink_mute_taken(d);
		if (moved & 4)
			mculink_mute_opened(d);
		if (prepared)
			wake_up(&mculink_standby_wq);
		/* readers and writers wait on one queue: a record to read, or the slot free */
		if (queued || waiting)
			wake_up_interruptible(&d->readers);
	}
	if (wake >= 0 && d->live)
		hrtimer_start(&d->timer, ns_to_ktime(wake), HRTIMER_MODE_REL);
}

static void mculink_work(struct work_struct *work)
{
	mculink_run(container_of(work, struct mculink_dev, work));
}

static void mculink_kwork(struct kthread_work *work)
{
	mculink_run(container_of(work, struct mculink_dev, kwork));
}

/* ---- a gated link's pace, for the measurement that is to choose it ------------------------ */

#define MCULINK_GATE_MAX_US	100000

static int mculink_gate_period_get(void *data, u64 *val)
{
	*val = READ_ONCE(((struct mculink_gate *)data)->period_us);
	return 0;
}

/* holds from the link's next transfer */
static int mculink_gate_period_set(void *data, u64 val)
{
	if (val > MCULINK_GATE_MAX_US)
		return -EINVAL;
	WRITE_ONCE(((struct mculink_gate *)data)->period_us, val);
	return 0;
}
DEFINE_DEBUGFS_ATTRIBUTE(mculink_gate_period_fops, mculink_gate_period_get, mculink_gate_period_set, "%llu\n");

static int mculink_gate_grid_get(void *data, u64 *val)
{
	*val = READ_ONCE(((struct mculink_gate *)data)->grid);
	return 0;
}

static int mculink_gate_grid_set(void *data, u64 val)
{
	if (val > 1)
		return -EINVAL;
	WRITE_ONCE(((struct mculink_gate *)data)->grid, val);
	return 0;
}
DEFINE_DEBUGFS_ATTRIBUTE(mculink_gate_grid_fops, mculink_gate_grid_get, mculink_gate_grid_set, "%llu\n");

static int mculink_level_get(void *data, u64 *val)
{
	*val = READ_ONCE(mculink_level);
	return 0;
}

static int mculink_level_set(void *data, u64 val)
{
	if (val > 3)
		return -EINVAL;
	WRITE_ONCE(mculink_level, val);
	return 0;
}
DEFINE_DEBUGFS_ATTRIBUTE(mculink_level_fops, mculink_level_get, mculink_level_set, "%llu\n");

/* The label's pace, with its two files the first time the label is bound. Under devs_lock. */
static struct mculink_gate *mculink_gate_of(const char *label)
{
	char name[MCULINK_LABEL + 8];
	int i;

	for (i = 0; i < MCULINK_MAX; i++) {
		struct mculink_gate *g = &mculink_gates[i];

		if (!strcmp(g->label, label))
			return g;
		if (g->label[0])
			continue;
		strscpy(g->label, label, sizeof(g->label));
		snprintf(name, sizeof(name), "%s.period", label);
		debugfs_create_file_unsafe(name, 0600, mculink_debugfs, g, &mculink_gate_period_fops);
		snprintf(name, sizeof(name), "%s.grid", label);
		debugfs_create_file_unsafe(name, 0600, mculink_debugfs, g, &mculink_gate_grid_fops);
		return g;
	}
	return NULL;	/* more labels than links, over many bindings: unpaced */
}

/* ---- the first transfers after binding, for looking at how a microcontroller starts ------- */

/*
 * With debugfs, every transfer from binding is kept until MCULINK_FIRST of them are: when it
 * ended, its number, whether it went, one flag for what was sent (whether it was all
 * zeros), and the whole reply, check or no check. A realignment's partial transfer is not
 * recorded. The node's own queue holds the
 * latest 64 good replies and the program opens it seconds after binding, so how a
 * microcontroller answers in its first seconds is seen nowhere else.
 *
 * A record, little endian: u64 the time the transfer ended (CLOCK_MONOTONIC, ns), u32 its
 * number from 0, u16 the reply's length, u8 1 if the transfer went, u8 1 if what was sent
 * was not all zeros; then the reply.
 */
#define MCULINK_FIRST		16384
#define MCULINK_FIRST_HEADER	16

static void mculink_first_init(struct mculink_dev *d, const struct mculink_kind *kind)
{
	d->first = NULL;
	d->first_file = NULL;
	d->first_n = 0;
	if (!IS_ENABLED(CONFIG_DEBUG_FS))
		return;
	d->first_len = kind->read_len;
	d->first_rec = MCULINK_FIRST_HEADER + kind->read_len;
	d->first = vzalloc(array_size(MCULINK_FIRST, d->first_rec));
	d->first_blob.data = d->first;
	d->first_blob.size = 0;
}

/* called with the device's lock held, after a transfer of `len` bytes */
static void mculink_first_keep(struct mculink_dev *d, bool ok, u64 after, int len)
{
	u8 *r;

	if (!d->first || d->first_n >= MCULINK_FIRST)
		return;
	r = d->first + (size_t)d->first_n * d->first_rec;
	put_unaligned_le64(after, r);
	put_unaligned_le32(d->first_n, r + 8);
	put_unaligned_le16(d->first_len, r + 12);
	r[14] = ok;
	r[15] = memchr_inv(d->tx, 0, len) != NULL;
	memcpy(r + MCULINK_FIRST_HEADER, d->rx, d->first_len);
	d->first_n++;
	d->first_blob.size = (size_t)d->first_n * d->first_rec;
}

/* ---- the device node --------------------------------------------------------------------- */

/* An open file: the device, and which binding of it. A slot can be bound again after an
 * unbind; a file opened before that belongs to the device that went. */
struct mculink_file {
	struct mculink_dev *dev;
	u32 generation;
};

static bool mculink_file_live(struct mculink_file *f)
{
	return f->dev->live && f->dev->generation == f->generation;
}

static int mculink_open(struct inode *inode, struct file *file)
{
	/* the misc core leaves the miscdevice in private_data */
	struct mculink_dev *d = container_of(file->private_data, struct mculink_dev, misc);
	struct mculink_file *f = kmalloc(sizeof(*f), GFP_KERNEL);

	if (!f)
		return -ENOMEM;
	f->dev = d;
	f->generation = d->generation;
	/* one reader a node: records leave one queue, and an open empties it and resets what
	 * its reader has been told. Writers are not counted */
	mutex_lock(&d->lock);
	if (file->f_mode & FMODE_READ) {
		if (d->reader) {
			mutex_unlock(&d->lock);
			kfree(f);
			return -EBUSY;
		}
		d->reader = true;
		/* the reader of a node just opened is told the device's state first, then the
		 * present reply: what was queued before is passed over */
		mculink_link_opened(d->index);
	}
	/* the first writer holds the node: its frames' counter moves (link.zig, stamp) */
	if ((file->f_mode & FMODE_WRITE) && !d->writers++)
		mculink_link_held(d->index);
	mutex_unlock(&d->lock);
	file->private_data = f;
	return nonseekable_open(inode, file);
}

static int mculink_release(struct inode *inode, struct file *file)
{
	struct mculink_file *f = file->private_data;
	struct mculink_dev *d = f->dev;
	bool last = false;

	/* a file of an earlier binding frees nothing of this one */
	mutex_lock(&d->lock);
	if (f->generation == d->generation) {
		if (file->f_mode & FMODE_READ)
			d->reader = false;
		/*
		 * The last writer has gone, by a stop or by a death: the power controller is sent
		 * the state the driver holds by itself again (the mute's release not requested,
		 * the lights dark), so a program that died leaves no outputs asked up.
		 */
		if ((file->f_mode & FMODE_WRITE) && !--d->writers && d->live) {
			mculink_link_released(d->index, ktime_get_ns());
			last = true;
		}
	}
	mutex_unlock(&d->lock);
	if (last)
		mculink_kick(d);
	kfree(f);
	return 0;
}

static ssize_t mculink_read(struct file *file, char __user *ubuf, size_t len, loff_t *pos)
{
	struct mculink_file *f = file->private_data;
	struct mculink_dev *d = f->dev;
	u8 record[MCULINK_HEADER + MCULINK_MAX_FRAME];
	int n;

	for (;;) {
		if (!mculink_file_live(f))
			return -ENODEV;
		mutex_lock(&d->lock);
		n = mculink_link_read(d->index, record, min_t(size_t, len, sizeof(record)));
		mutex_unlock(&d->lock);
		if (n != -EAGAIN)
			break;
		if (file->f_flags & O_NONBLOCK)
			return -EAGAIN;
		if (wait_event_interruptible(d->readers, mculink_link_readable(d->index) ||
					     !mculink_file_live(f)))
			return -ERESTARTSYS;
	}
	if (n < 0)
		return n;
	if (copy_to_user(ubuf, record, n))
		return -EFAULT;
	return n;
}

static ssize_t mculink_write(struct file *file, const char __user *ubuf, size_t len, loff_t *pos)
{
	struct mculink_file *f = file->private_data;
	struct mculink_dev *d = f->dev;
	u8 frame[MCULINK_MAX_FRAME];
	size_t n;
	int ret;

	if (!mculink_file_live(f))
		return -ENODEV;
	/*
	 * link.zig judges every length, so that the power controller's node refuses a write
	 * (EOPNOTSUPP) whatever its length. A write longer than any frame is not copied: it is
	 * handed over as one byte longer than the buffer, a wrong length whose bytes are not read.
	 */
	n = min_t(size_t, len, sizeof(frame) + 1);
	if (n <= sizeof(frame) && copy_from_user(frame, ubuf, n))
		return -EFAULT;
	/* taken only while no frame written before it waits to go out: each frame goes out
	 * once, in order, and a writer is paced by the bus */
	for (;;) {
		mutex_lock(&d->lock);
		ret = mculink_link_write(d->index, frame, n, ktime_get_ns());
		mutex_unlock(&d->lock);
		if (ret != -EAGAIN)
			break;
		if (file->f_flags & O_NONBLOCK)
			return -EAGAIN;
		if (wait_event_interruptible(d->readers, mculink_link_writable(d->index) ||
					     !mculink_file_live(f)))
			return -ERESTARTSYS;
		if (!mculink_file_live(f))
			return -ENODEV;
	}
	if (ret)
		return ret;
	mculink_kick(d);
	return len;
}

static __poll_t mculink_poll(struct file *file, poll_table *wait)
{
	struct mculink_file *f = file->private_data;
	struct mculink_dev *d = f->dev;

	poll_wait(file, &d->readers, wait);
	if (!mculink_file_live(f))
		return EPOLLIN | EPOLLRDNORM | EPOLLHUP;
	return (mculink_link_writable(d->index) ? EPOLLOUT | EPOLLWRNORM : 0) |
	       (mculink_link_readable(d->index) ? EPOLLIN | EPOLLRDNORM : 0);
}

/*
 * The power controller's state, on its node only: its frame is composed by the driver from
 * these fields and is never written whole.
 *
 *   MCULINK_IOC_OUTPUTS        write an int: 1 up (bMuteOff set: the mute's release requested),
 *                              0 down (bMuteOff cleared: the request taken back; it closes
 *                              no mute the controller has released, the firmware has no
 *                              request to mute). The file must be open for writing.
 *                              Returns at once: the frame is set and goes out with the next
 *                              transfer
 *   MCULINK_IOC_OUTPUTS_STATE  read an int: bit 0 what was asked (bMuteOff, 1 up), bit 1 set once a
 *                              transfer has carried it to the controller; bit 2 the mute
 *                              open, by the controller's own timing (it releases the mute 2 s
 *                              after the request and not before 10 s from its start, and once
 *                              it has released it a request taken back closes nothing); bit 3
 *                              a warm start, the controller's state carried over from the
 *                              run before. Bits 2 and 3 are right from the node's creation
 *   MCULINK_IOC_OUTPUTS_WAIT   0 or 1: as MCULINK_IOC_OUTPUTS, for a caller that is leaving:
 *                              returns only once a transfer has carried it. ETIMEDOUT if the
 *                              link carried nothing in MCULINK_SENT_WAIT_MS. 2: as 1 (up),
 *                              returning once the mute is open (bit 2); ETIMEDOUT after
 *                              MCULINK_OPEN_WAIT_MS. EINTR on a signal (the frame is set all
 *                              the same)
 *   MCULINK_IOC_POWER_SET      write a struct mculink_power_state: every field at once; the
 *                              file must be open for writing. Returns when it is set; the
 *                              node is writable (EPOLLOUT) again once it has gone out
 *   MCULINK_IOC_POWER_GET      read the state as it stands
 */
#define MCULINK_IOC_OUTPUTS		_IOW(0xd8, 1, __s32)
#define MCULINK_IOC_OUTPUTS_STATE	_IOR(0xd8, 2, __s32)
#define MCULINK_IOC_POWER_SET		_IOW(0xd8, 3, struct mculink_power_state)
#define MCULINK_IOC_POWER_GET		_IOR(0xd8, 4, struct mculink_power_state)
#define MCULINK_IOC_OUTPUTS_WAIT	_IOW(0xd8, 5, __s32)

static long mculink_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct mculink_file *f = file->private_data;
	struct mculink_dev *d = f->dev;
	struct mculink_power_state state;
	__s32 v = 0;
	long left;
	int ret;

	switch (cmd) {
	case MCULINK_IOC_OUTPUTS:
	case MCULINK_IOC_OUTPUTS_WAIT:
	case MCULINK_IOC_POWER_SET:
	case MCULINK_IOC_OUTPUTS_STATE:
	case MCULINK_IOC_POWER_GET:
		break;
	default:
		return -ENOTTY;
	}
	/* any node but the power controller's: ENOTTY, before the open mode or the argument */
	if (!d->power)
		return -ENOTTY;
	switch (cmd) {
	case MCULINK_IOC_OUTPUTS:
	case MCULINK_IOC_OUTPUTS_WAIT:
		if (!(file->f_mode & FMODE_WRITE))
			return -EBADF;
		if (get_user(v, (__s32 __user *)arg))
			return -EFAULT;
		if (v != 0 && v != 1 && !(v == 2 && cmd == MCULINK_IOC_OUTPUTS_WAIT))
			return -EINVAL;
		break;
	case MCULINK_IOC_POWER_SET:
		if (!(file->f_mode & FMODE_WRITE))
			return -EBADF;
		if (copy_from_user(&state, (void __user *)arg, sizeof(state)))
			return -EFAULT;
		break;
	default:	/* the two reads take any open mode */
		break;
	}
	if (!mculink_file_live(f))
		return -ENODEV;
	mutex_lock(&d->lock);
	switch (cmd) {
	case MCULINK_IOC_OUTPUTS:
	case MCULINK_IOC_OUTPUTS_WAIT:
		ret = mculink_link_outputs(d->index, v != 0, ktime_get_ns()) ? -ENOTTY : 0;
		break;
	case MCULINK_IOC_POWER_SET:
		/* another kind's node: ENOTTY; a field out of range: EINVAL */
		ret = mculink_link_outputs_state(d->index) < 0 ? -ENOTTY :
		      mculink_link_power_set(d->index, &state, ktime_get_ns());
		break;
	case MCULINK_IOC_OUTPUTS_STATE:
		v = mculink_link_outputs_state(d->index);
		ret = v < 0 ? -ENOTTY : 0;
		break;
	default:
		ret = mculink_link_power_get(d->index, &state) ? -ENOTTY : 0;
		break;
	}
	mutex_unlock(&d->lock);
	if (ret)
		return ret;
	switch (cmd) {
	case MCULINK_IOC_OUTPUTS:
	case MCULINK_IOC_POWER_SET:
		/* a polled device: the frame goes out with the next transfer */
		mculink_kick(d);
		return 0;
	case MCULINK_IOC_OUTPUTS_WAIT:
		mculink_kick(d);
		left = wait_event_interruptible_timeout(d->readers, mculink_link_outputs_waited(d->index, v) ||
							!mculink_file_live(f),
							msecs_to_jiffies(v == 2 ? MCULINK_OPEN_WAIT_MS :
									 MCULINK_SENT_WAIT_MS));
		if (left < 0)
			return -EINTR;
		if (!mculink_file_live(f))
			return -ENODEV;
		if (!left)
			return -ETIMEDOUT;
		return 0;
	case MCULINK_IOC_OUTPUTS_STATE:
		return put_user(v, (__s32 __user *)arg) ? -EFAULT : 0;
	default:
		return copy_to_user((void __user *)arg, &state, sizeof(state)) ? -EFAULT : 0;
	}
}

static const struct file_operations mculink_fops = {
	.owner = THIS_MODULE,
	.open = mculink_open,
	.release = mculink_release,
	.read = mculink_read,
	.write = mculink_write,
	.poll = mculink_poll,
	.unlocked_ioctl = mculink_ioctl,
	.compat_ioctl = compat_ptr_ioctl,
};

/* ---- the power controller: the switch's level, and the power-off -------------------------- */

/* the node's device (the misc core leaves the miscdevice as its data) */
static struct mculink_dev *mculink_of(struct device *dev)
{
	return container_of(dev_get_drvdata(dev), struct mculink_dev, misc);
}

/* the power switch's level (/sys/class/misc/mcu-power/switch) */
static ssize_t switch_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mculink_dev *d = mculink_of(dev);
	int on;

	mutex_lock(&d->lock);
	on = mculink_link_switch(d->index);
	mutex_unlock(&d->lock);
	return sysfs_emit(buf, "%s\n", on < 0 ? "unknown" : on ? "on" : "off");
}
static DEVICE_ATTR_RO(switch);

/*
 * The counter the driver put in the frame last sent (/sys/class/misc/mcu-<label>/counter):
 * the mixer's and the jogs'. "none" before any frame carried one.
 */
static ssize_t counter_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mculink_dev *d = mculink_of(dev);
	int c;

	mutex_lock(&d->lock);
	c = mculink_link_counter(d->index);
	mutex_unlock(&d->lock);
	return c < 0 ? sysfs_emit(buf, "none\n") : sysfs_emit(buf, "%d\n", c);
}
static DEVICE_ATTR_RO(counter);

/* the link's counts, on every variant (/sys/class/misc/mcu-<label>/stats) */
static ssize_t stats_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mculink_dev *d = mculink_of(dev);
	u64 c[6];

	mutex_lock(&d->lock);
	mculink_link_counters(d->index, c);
	mutex_unlock(&d->lock);
	return sysfs_emit(buf, "transfers %llu errors %llu dropped %llu bad-check %llu realigned %llu stalled %llu\n",
			  c[0], c[1], c[2], c[3], c[4], c[5]);
}
static DEVICE_ATTR_RO(stats);

static struct attribute *mculink_attrs[] = {
	&dev_attr_switch.attr,
	&dev_attr_counter.attr,
	&dev_attr_stats.attr,
	NULL,
};

/* the switch on the power controller's node, the counter on a node whose frames carry one */
static umode_t mculink_attr_visible(struct kobject *kobj, struct attribute *attr, int n)
{
	struct mculink_dev *d = mculink_of(kobj_to_dev(kobj));

	if (attr == &dev_attr_switch.attr)
		return d->power ? attr->mode : 0;
	if (attr == &dev_attr_counter.attr)
		return d->counter ? attr->mode : 0;
	return attr->mode;
}

static const struct attribute_group mculink_group = {
	.attrs = mculink_attrs,
	.is_visible = mculink_attr_visible,
};
__ATTRIBUTE_GROUPS(mculink);

/* every standby device has answered its request (or is gone) */
static bool mculink_standby_all_prepared(void)
{
	int i;

	for (i = 0; i < MCULINK_MAX; i++) {
		struct mculink_dev *m = &devs[i];

		if (m->spi && m->live && m->standby && !READ_ONCE(m->prepared_ms))
			return false;
	}
	return true;
}

/*
 * The kernel is powering off: from here the power controller is sent the last frame on every
 * transfer, and this waits for the supply to go. The work item and its timer carry the
 * transfers as before. The controller obeys the frame whatever its switch says: it closes
 * the mute at once and removes the supply 310 ms later; with the switch on the machine then
 * stands by, its standby light lit, until the second key or the switch starts it again.
 * There is nothing to do but go on sending: a supply still there after the wait is a
 * controller that has not taken the frame (a link out of step, a controller already asked
 * for something else), which is said once.
 */
static int mculink_power_off_prepare(struct sys_off_data *data)
{
	struct mculink_dev *d = data->cb_data;
	int i;

	/*
	 * Stock's order: the mixer and the jogs are asked to stand by and answer "standby
	 * prepared" (the mixer then holds the DSP in reset, which powers the converters down; a
	 * jog puts out its backlight, ring and lights and drops its display); then the power
	 * controller's last frame. Only here: the mixer lets the DSP go again at no request and a
	 * jog's display comes back only at its reset, so a restart, a kexec and a halt must never
	 * ask them. All are asked at once; the transfer path wakes this wait with each answer, the
	 * reply that says so (no polling), and the wait is bounded by MCULINK_STANDBY_WAIT_MS, so
	 * that a device that does not answer is said and does not keep the machine from its
	 * power-off.
	 */
	for (i = 0; i < MCULINK_MAX; i++)
		WRITE_ONCE(devs[i].prepared_ms, 0);
	mculink_standby_asked = ktime_get();
	/* pairs with the transfer path's acquire: the time is seen whenever the request is */
	smp_store_release(&mculink_standby_asking, true);
	for (i = 0; i < MCULINK_MAX; i++) {
		struct mculink_dev *m = &devs[i];

		if (!m->spi || !m->live || !m->standby)
			continue;
		mutex_lock(&m->lock);
		mculink_link_standby(m->index, ktime_get_ns());
		mutex_unlock(&m->lock);
		mculink_kick(m);
	}
	wait_event_timeout(mculink_standby_wq, mculink_standby_all_prepared(),
			   msecs_to_jiffies(MCULINK_STANDBY_WAIT_MS));
	for (i = 0; i < MCULINK_MAX; i++) {
		struct mculink_dev *m = &devs[i];
		u32 ms = READ_ONCE(m->prepared_ms);

		if (!m->spi || !m->live || !m->standby)
			continue;
		if (ms)
			dev_info(&m->spi->dev, "power-off: the %s is prepared for standby after %u ms\n",
				 m->label, ms - 1);
		else
			dev_warn(&m->spi->dev, "power-off: the %s did not answer the standby request in %d ms\n",
				 m->label, MCULINK_STANDBY_WAIT_MS);
	}
	mutex_lock(&d->lock);
	mculink_link_power_off(d->index);
	mutex_unlock(&d->lock);
	dev_info(&d->spi->dev, "power-off: the last frame is going to the power controller\n");
	mculink_kick(d);
	msleep(MCULINK_POWER_OFF_WAIT_MS);
	dev_err(&d->spi->dev, "power-off: the supply is still on after %d ms: the power controller has not taken the last frame; it is still being sent\n",
		MCULINK_POWER_OFF_WAIT_MS);
	for (;;)
		msleep(1000);
	return NOTIFY_DONE;
}

/*
 * With a power-off handler registered the kernel powers off; with none it turns a power-off
 * into a halt and the prepare step above, which does the work and does not return, is never
 * run. So this is registered, and has nothing left to do.
 */
static int mculink_power_off(struct sys_off_data *data)
{
	return NOTIFY_DONE;
}

/* ---- binding ----------------------------------------------------------------------------- */

/*
 * How long before the kernel's clock zero the power controller released the resets, as far as
 * anything says: the loader's record of its jump to the kernel, /bootstage/stage@3 ("kernel
 * jump"), whose "mark" is the loader's timer_get_us() at the jump (a u32, microseconds since
 * its GPT timer started early in its board_f, a TFTP fetch included; 0 if never reached:
 * xz-uboot's board/pioneerdj/xdj_xz/stage.c). The boot ROM's time before the loader's timer
 * starts is not counted (nothing on the i.MX6 counts from the reset's release), nor the
 * kernel's own before its clock starts: this is no earlier than the truth, so the mute's
 * opening is placed no sooner than the controller's. Without the record (the emulator's
 * direct start), 0.
 */
static u64 mculink_reset_release_before_ns(void)
{
	struct device_node *np = of_find_node_by_path("/bootstage/stage@3");
	const char *name;
	u32 mark = 0;

	if (!np)
		return 0;
	if (of_property_read_string(np, "name", &name) || strcmp(name, "kernel jump") ||
	    of_property_read_u32(np, "mark", &mark))
		mark = 0;
	of_node_put(np);
	return (u64)mark * NSEC_PER_USEC;
}

/* Whether this boot is cold or warm, as the power controller's first binding of it found GPR10;
 * a later binding of the same boot (an unbind and a bind) keeps that answer. */
static bool mculink_boot_known;
static bool mculink_boot_warm;

/*
 * The power controller's mute at binding (link.zig, Mute): cold or warm and whether a run since
 * the supply-on saw the mute open, from GPR10's two bits (MCULINK_GPR10_*), and when the resets
 * were released. The SRC is the tree's `pioneerdj,src` phandle; without it, or unreadable, the
 * boot is taken as cold with the mute closed, which places the opening later, never sooner.
 */
static void mculink_mute_start(struct mculink_dev *d)
{
	struct device *dev = &d->spi->dev;
	struct device_node *np = of_parse_phandle(dev->of_node, "pioneerdj,src", 0);
	u64 before = mculink_reset_release_before_ns();
	bool warm = false, released = false;
	unsigned int v;

	if (np) {
		struct regmap *map = device_node_to_regmap(np);

		of_node_put(np);
		if (!IS_ERR(map))
			d->src = map;
	}
	if (d->src && !regmap_read(d->src, MCULINK_SRC_GPR10, &v)) {
		if (!mculink_boot_known) {
			mculink_boot_known = true;
			mculink_boot_warm = v & MCULINK_GPR10_COLD_SEEN;
			if (!mculink_boot_warm) {
				/* a supply-on: the controller's timer and mute started afresh with it */
				regmap_update_bits(d->src, MCULINK_SRC_GPR10,
						   MCULINK_GPR10_COLD_SEEN | MCULINK_GPR10_RELEASED,
						   MCULINK_GPR10_COLD_SEEN);
				v &= ~MCULINK_GPR10_RELEASED;
			}
		}
		warm = mculink_boot_warm;
		released = v & MCULINK_GPR10_RELEASED;
	} else {
		d->src = NULL;
		dev_warn(dev, "no SRC GPR10 (pioneerdj,src): this start is taken as cold, the mute closed\n");
	}
	mculink_link_mute_start(d->index, warm, released, before);
	dev_info(dev, "a %s start, the mute %s; the resets released %llu ms before the kernel's clock began, as the loader says\n",
		 warm ? "warm" : "cold", released ? "open" : "closed",
		 div_u64(before, NSEC_PER_MSEC));
}

static int mculink_probe(struct spi_device *spi)
{
	struct device *dev = &spi->dev;
	const struct mculink_kind *kind = of_device_get_match_data(dev);
	struct mculink_dev *d = NULL;
	const char *label;
	int i, ret;

	if (!kind)
		return -ENODEV;
	if (of_property_read_string(dev->of_node, "label", &label))
		return dev_err_probe(dev, -EINVAL, "no label\n");
	if (strlen(label) >= MCULINK_LABEL)
		return dev_err_probe(dev, -EINVAL, "label \"%s\" is too long\n", label);

	mutex_lock(&devs_lock);
	for (i = 0; i < MCULINK_MAX; i++) {
		if (devs[i].spi && !strcmp(devs[i].label, label)) {
			mutex_unlock(&devs_lock);
			return dev_err_probe(dev, -EBUSY, "label \"%s\" is taken\n", label);
		}
		if (!devs[i].spi && !d)
			d = &devs[i];
	}
	if (!d) {
		mutex_unlock(&devs_lock);
		return dev_err_probe(dev, -ENOSPC, "more than %d devices\n", MCULINK_MAX);
	}
	d->index = d - devs;
	d->spi = spi;
	d->generation++;
	d->reader = false;
	d->power = kind->power;
	d->standby = kind->standby_byte0 != 0;
	d->counter = kind->counter_at != 0;
	d->src = NULL;
	d->writers = 0;
	/* a gated device: neither polled nor written */
	d->gate = kind->period_ns || kind->written ? NULL : mculink_gate_of(label);
	strscpy(d->label, label, sizeof(d->label));
	snprintf(d->name, sizeof(d->name), "mcu-%s", label);
	mutex_unlock(&devs_lock);

	d->line = NULL;
	d->irq = 0;
	d->key = NULL;
	/* a gated device: neither polled nor written */
	if (!kind->period_ns && !kind->written) {
		d->line = devm_gpiod_get(dev, "ready", GPIOD_IN);
		if (IS_ERR(d->line)) {
			ret = dev_err_probe(dev, PTR_ERR(d->line), "ready line\n");
			goto release;
		}
		d->irq = gpiod_to_irq(d->line);
		if (d->irq < 0) {
			ret = dev_err_probe(dev, d->irq, "the line has no interrupt\n");
			goto release;
		}
	}
	if (kind->power) {
		d->key = devm_input_allocate_device(dev);
		if (!d->key) {
			ret = -ENOMEM;
			goto release;
		}
		d->key->name = "xdj-xz power switch";
		d->key->phys = "mculink/power";
		d->key->id.bustype = BUS_SPI;
		input_set_capability(d->key, EV_KEY, KEY_POWER);
		ret = input_register_device(d->key);
		if (ret) {
			dev_err_probe(dev, ret, "input device\n");
			goto release;
		}
	}
	spi->bits_per_word = 8;
	ret = spi_setup(spi);
	if (ret) {
		dev_err_probe(dev, ret, "spi_setup\n");
		goto release;
	}
	d->tx = devm_kzalloc(dev, MCULINK_MAX_FRAME, GFP_KERNEL);
	d->rx = devm_kzalloc(dev, MCULINK_MAX_FRAME, GFP_KERNEL);
	if (!d->tx || !d->rx) {
		ret = -ENOMEM;
		goto release;
	}
	atomic64_set(&d->edge_ns, 0);
	atomic_set(&d->asserts, 0);
	d->asserts_at_transfer = 0;
	INIT_WORK(&d->work, mculink_work);
	kthread_init_work(&d->kwork, mculink_kwork);
	d->kw = NULL;
	if (kind->period_ns) {
		d->kw = kthread_run_worker(0, "mculink-%s", d->label);
		if (IS_ERR(d->kw)) {
			ret = PTR_ERR(d->kw);
			d->kw = NULL;
			goto release;
		}
		sched_set_fifo_low(d->kw->task);
	}
	hrtimer_setup(&d->timer, mculink_timer, CLOCK_MONOTONIC, HRTIMER_MODE_REL);

	ret = mculink_link_add(d->index, kind, ktime_get_ns());
	if (ret)
		goto release;
	/* the mute's state is the node's from its creation: before the node */
	if (kind->power)
		mculink_mute_start(d);
	mculink_first_init(d, kind);
	d->live = true;

	/* the device node before the interrupt: a frame may arrive at once */
	d->misc.minor = MISC_DYNAMIC_MINOR;
	d->misc.name = d->name;
	d->misc.fops = &mculink_fops;
	d->misc.mode = 0600;
	d->misc.groups = mculink_groups;
	ret = misc_register(&d->misc);
	if (ret) {
		dev_err_probe(dev, ret, "device node\n");
		goto unlink;
	}
	if (d->first) {
		char name[MCULINK_LABEL + 8];

		snprintf(name, sizeof(name), "%s.first", d->label);
		d->first_file = debugfs_create_blob(name, 0400, mculink_debugfs, &d->first_blob);
	}
	spi_set_drvdata(spi, d);
	if (d->line) {
		/* its assertion only: nothing is owed at the release, which the transfer's end
		 * brings and the next decision reads */
		ret = request_any_context_irq(d->irq, mculink_line_irq,
					      gpiod_is_active_low(d->line) ? IRQF_TRIGGER_FALLING :
									     IRQF_TRIGGER_RISING,
					      dev_name(dev), d);
		if (ret < 0) {
			dev_err_probe(dev, ret, "interrupt\n");
			goto unnode;
		}
	}
	if (kind->power) {
		ret = devm_register_sys_off_handler(dev, SYS_OFF_MODE_POWER_OFF_PREPARE,
							    SYS_OFF_PRIO_DEFAULT,
							    mculink_power_off_prepare, d);
		if (!ret)
			ret = devm_register_sys_off_handler(dev, SYS_OFF_MODE_POWER_OFF,
							    SYS_OFF_PRIO_DEFAULT, mculink_power_off, d);
		if (ret) {
			dev_err_probe(dev, ret, "the power-off handler\n");
			if (d->line)
				free_irq(d->irq, d);
			goto unnode;
		}
	}
	if (kind->period_ns)
		dev_info(dev, "/dev/%s: %u bytes read, %u written, every %u us, %u Hz, mode %u\n", d->name,
			 kind->read_len, kind->write_len, kind->period_ns / 1000, spi->max_speed_hz,
			 (unsigned int)(spi->mode & SPI_MODE_X_MASK));
	else if (kind->written)
		dev_info(dev, "/dev/%s: %u bytes read, %u written, a transfer for each frame written, %u Hz, mode %u\n",
			 d->name, kind->read_len, kind->write_len, spi->max_speed_hz,
			 (unsigned int)(spi->mode & SPI_MODE_X_MASK));
	else
		dev_info(dev, "/dev/%s: %u bytes read, %u written, ready line, %u Hz, mode %u\n", d->name,
			 kind->read_len, kind->write_len, spi->max_speed_hz,
			 (unsigned int)(spi->mode & SPI_MODE_X_MASK));
	/*
	 * A polled device starts now; a gated one's line may already be asserted; a written one
	 * waits for a frame.
	 */
	mculink_kick(d);
	return 0;

unnode:
	debugfs_remove(d->first_file);
	misc_deregister(&d->misc);
unlink:
	vfree(d->first);
	d->first = NULL;
	d->live = false;
	mutex_lock(&d->lock);
	mculink_link_remove(d->index);
	mutex_unlock(&d->lock);
release:
	if (d->kw) {
		kthread_destroy_worker(d->kw);
		d->kw = NULL;
	}
	mutex_lock(&devs_lock);
	d->spi = NULL;
	mutex_unlock(&devs_lock);
	return ret;
}

static void mculink_remove(struct spi_device *spi)
{
	struct mculink_dev *d = spi_get_drvdata(spi);

	d->live = false;
	if (d->line)
		free_irq(d->irq, d);
	hrtimer_cancel(&d->timer);
	mculink_cancel(d);
	hrtimer_cancel(&d->timer);
	if (d->kw) {
		kthread_destroy_worker(d->kw);
		d->kw = NULL;
	}
	debugfs_remove(d->first_file);
	vfree(d->first);
	d->first = NULL;
	misc_deregister(&d->misc);
	/* whoever still holds the node open is told: reads and writes are ENODEV from here */
	wake_up_interruptible(&d->readers);
	mutex_lock(&d->lock);
	mculink_link_remove(d->index);
	mutex_unlock(&d->lock);
	mutex_lock(&devs_lock);
	d->spi = NULL;
	mutex_unlock(&devs_lock);
}

/*
 * The system is going down (a restart, a kexec, a halt or a power-off): the link stops at a
 * frame's end, so no transfer is cut part way by the reset or the next kernel. The slips
 * seen on the unit after restarts (the power controller 6 bits, the panel 3) have no
 * established cause: both firmwares frame a transfer by the chip select and throw a cut one
 * away at the next arming (panel.md). The power controller's link, the mixer's and the jogs'
 * keep running at a power-off: their standby requests, then the last frame, are sent after
 * this, and the controller closes its mute itself, 310 ms before it takes the supply away.
 */
static void mculink_shutdown(struct spi_device *spi)
{
	struct mculink_dev *d = spi_get_drvdata(spi);

	if ((d->key || d->standby) && system_state == SYSTEM_POWER_OFF)
		return;
	d->live = false;
	hrtimer_cancel(&d->timer);
	/* waits for a transfer on the bus to end: the work runs it whole */
	mculink_cancel(d);
	hrtimer_cancel(&d->timer);
}

static const struct of_device_id mculink_of_match[] = {
	{ .compatible = "pioneerdj,xdj-xz-power-mcu", .data = &kind_power },
	{ .compatible = "pioneerdj,xdj-xz-panel-mcu", .data = &kind_panel },
	{ .compatible = "pioneerdj,xdj-xz-mixer-mcu", .data = &kind_mixer },
	{ .compatible = "pioneerdj,xdj-xz-jog-mcu", .data = &kind_jog },
	{ }
};
MODULE_DEVICE_TABLE(of, mculink_of_match);

static const struct spi_device_id mculink_spi_ids[] = {
	{ "xdj-xz-power-mcu", (kernel_ulong_t)&kind_power },
	{ "xdj-xz-panel-mcu", (kernel_ulong_t)&kind_panel },
	{ "xdj-xz-mixer-mcu", (kernel_ulong_t)&kind_mixer },
	{ "xdj-xz-jog-mcu", (kernel_ulong_t)&kind_jog },
	{ }
};
MODULE_DEVICE_TABLE(spi, mculink_spi_ids);

static struct spi_driver mculink_spi_driver = {
	.driver = {
		.name = "mculink",
		.of_match_table = mculink_of_match,
	},
	.id_table = mculink_spi_ids,
	.probe = mculink_probe,
	.remove = mculink_remove,
	.shutdown = mculink_shutdown,
};

static int __init mculink_init(void)
{
	int i, ret;

	for (i = 0; i < MCULINK_MAX; i++) {
		mutex_init(&devs[i].lock);
		init_waitqueue_head(&devs[i].readers);
	}
	mculink_wq = alloc_workqueue("mculink", WQ_HIGHPRI | WQ_UNBOUND, 0);
	if (!mculink_wq)
		return -ENOMEM;
	mculink_debugfs = debugfs_create_dir("mculink", NULL);
	debugfs_create_file_unsafe("lights.level", 0600, mculink_debugfs, NULL, &mculink_level_fops);
	ret = spi_register_driver(&mculink_spi_driver);
	if (ret) {
		debugfs_remove(mculink_debugfs);
		destroy_workqueue(mculink_wq);
	}
	return ret;
}

static void __exit mculink_exit(void)
{
	spi_unregister_driver(&mculink_spi_driver);
	debugfs_remove(mculink_debugfs);
	destroy_workqueue(mculink_wq);
}

module_init(mculink_init);
module_exit(mculink_exit);

MODULE_DESCRIPTION("Pioneer DJ XDJ-XZ: the links to the deck's microcontrollers");
MODULE_LICENSE("GPL");
