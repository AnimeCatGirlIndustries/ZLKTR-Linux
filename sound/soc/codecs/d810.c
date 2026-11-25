// SPDX-License-Identifier: GPL-2.0-only
/*
 * The D810 mixer DSP of the Pioneer DJ XDJ-XZ, as the SoC's sound card sees it.
 *
 * The DSP mixes and drives every output of the machine. The SoC plays one stereo deck
 * into it on each of two serial links and takes its stereo record output back on the
 * second. The DSP's host is the mixer microcontroller: the SoC has no register, line or
 * interrupt of the DSP's, so nothing here touches hardware. What the driver does first is
 * say what the links are, so that a request they cannot carry is refused when it is made:
 *
 *   - the DSP runs at 44,100 Hz and gives each link its bit and frame clocks: 64 bit
 *     clocks a frame (2.8224 MHz), which is all a frame can carry on a link's data line;
 *   - as the DSP runs today a frame is two slots of 32 bit clocks, a 24-bit sample at the
 *     head of each: I2S, S24_LE, two channels, and nothing else is accepted. A card may
 *     instead state a TDM frame (DSP_A or DSP_B, slots and their width in the link's tree
 *     nodes), for trying another frame with the DSP: two to eight slots whose bits fit the
 *     64, the channels at most the slots, and S16_LE, S24_LE or S32_LE where a sample's
 *     word fits a slot. Nothing here can make the DSP read such a frame;
 *   - link 0 (deck 1) is played into only; link 1 (deck 2) is played into and carries
 *     the record output the other way.
 *
 * And it says when a link's clock has stopped. The DSP can stop its clocks (it is reset,
 * its microcontroller starts it again) and nothing on the SoC's side sees a clock that is
 * absent: the SSI just stops moving samples, no DMA period comes, and the stream stays
 * RUNNING with its pointer standing still. So each running stream is watched: a pointer
 * that has not moved for D810_CLOCK_PERIODS of its own periods means the clock is gone,
 * and the stream is made SUSPENDED. Its waiter wakes with an error, a write or read says
 * ESTRPIPE (an underrun or overrun stays XRUN and EPIPE), and SNDRV_PCM_IOCTL_PREPARE
 * brings it back, to be suspended again if the clock is still stopped
 * (xz/docs/audio/notes/clock-stopped.md).
 */

#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/platform_device.h>
#include <linux/bitops.h>
#include <linux/math64.h>
#include <linux/workqueue.h>
#include <sound/pcm.h>
#include <sound/pcm_params.h>
#include <sound/soc.h>

#define D810_RATES	SNDRV_PCM_RATE_44100
#define D810_FORMATS	(SNDRV_PCM_FMTBIT_S16_LE | SNDRV_PCM_FMTBIT_S24_LE | SNDRV_PCM_FMTBIT_S32_LE)

/* Bit clocks the DSP gives a frame on each link: 2.8224 MHz at 44,100 Hz. */
#define D810_FRAME_BITS		64
/* An I2S frame: two slots of half the frame each. */
#define D810_I2S_SLOTS		2
#define D810_I2S_WIDTH		(D810_FRAME_BITS / D810_I2S_SLOTS)
#define D810_SLOTS_MAX		8

/* Periods a running stream's pointer may stand still before its link's clock is taken as stopped. */
#define D810_CLOCK_PERIODS	8
/* The watch looks every D810_CLOCK_LOOK periods; D810_CLOCK_PERIODS is a whole number of looks. */
#define D810_CLOCK_LOOK		4
/*
 * Periods a blocked read or write waits for room at least: past the D810_CLOCK_PERIODS +
 * D810_CLOCK_LOOK within which the watch finds a stopped clock.
 */
#define D810_CLOCK_WAIT		16

#define D810_LINKS		2

/* The watch on one stream: a link and a direction. */
struct d810_watch {
	struct delayed_work work;
	struct device *dev;
	struct snd_pcm_substream *substream;	/* valid while armed */
	const char *name;			/* the stream's, for the log */
	snd_pcm_uframes_t seen;			/* the pointer at the last look */
	unsigned long interval;			/* jiffies between looks */
	unsigned int still;			/* looks in a row at which it had not moved */
	bool armed;				/* under the stream's lock */
	bool said;				/* the stop is in the log; cleared when the pointer moves */
};

/* A link's frame as the card states it: no slots is I2S, two slots of 32 bits. */
struct d810_frame {
	unsigned int slots;
	unsigned int width;
};

struct d810 {
	struct d810_watch watch[D810_LINKS][SNDRV_PCM_STREAM_LAST + 1];
	struct d810_frame frame[D810_LINKS];
};

/* A DAI's id is its link: 0 for the first registered, 1 by its driver's .id. */
static struct d810_frame *d810_frame_of(struct snd_soc_dai *dai)
{
	struct d810 *d810 = dev_get_drvdata(dai->dev);

	return &d810->frame[dai->id % D810_LINKS];
}

static unsigned int d810_slots(const struct d810_frame *f)
{
	return f->slots ? f->slots : D810_I2S_SLOTS;
}

static unsigned int d810_width(const struct d810_frame *f)
{
	return f->slots ? f->width : D810_I2S_WIDTH;
}

/* The clocks are the DSP's: a card that says the SoC gives them, or inverts them, is wrong. */
static int d810_set_fmt(struct snd_soc_dai *dai, unsigned int fmt)
{
	unsigned int format = fmt & SND_SOC_DAIFMT_FORMAT_MASK;

	if ((format != SND_SOC_DAIFMT_I2S && format != SND_SOC_DAIFMT_DSP_A &&
	     format != SND_SOC_DAIFMT_DSP_B) ||
	    (fmt & SND_SOC_DAIFMT_INV_MASK) != SND_SOC_DAIFMT_NB_NF ||
	    (fmt & SND_SOC_DAIFMT_CLOCK_PROVIDER_MASK) != SND_SOC_DAIFMT_CBP_CFP) {
		dev_err(dai->dev,
			"%s: the link is I2S, DSP_A or DSP_B with the DSP giving both clocks, not format 0x%x\n",
			dai->name, fmt);
		return -EINVAL;
	}

	return 0;
}

/* A TDM frame the card states: it has to fit the DSP's 64 bit clocks. No slots is I2S again. */
static int d810_set_tdm_slot(struct snd_soc_dai *dai, unsigned int tx_mask, unsigned int rx_mask,
			     int slots, int slot_width)
{
	struct d810_frame *f = d810_frame_of(dai);

	if (!slots) {
		f->slots = 0;
		f->width = 0;
		return 0;
	}
	if (slots < 2 || slots > D810_SLOTS_MAX || slot_width < 8 || slot_width > 32 ||
	    slot_width % 8 || slots * slot_width > D810_FRAME_BITS) {
		dev_err(dai->dev,
			"%s: %d slots of %d bits are not a frame of the DSP's %d bit clocks\n",
			dai->name, slots, slot_width, D810_FRAME_BITS);
		return -EINVAL;
	}
	f->slots = slots;
	f->width = slot_width;

	return 0;
}

/* The channels a stream may have: no more than the slots, or than its direction's mask has. */
static unsigned int d810_channels_max(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)
{
	unsigned int slots = d810_slots(d810_frame_of(dai));
	unsigned int mask = snd_soc_dai_tdm_mask_get(dai, substream->stream);

	return mask ? min_t(unsigned int, slots, hweight32(mask)) : slots;
}

/* The formats a link's frame takes: I2S as the DSP runs it takes its one format. */
static u64 d810_formats(const struct d810_frame *f)
{
	return f->slots ? D810_FORMATS : SNDRV_PCM_FMTBIT_S24_LE;
}

/* A stream opened on a link is held to its frame: channels to the slots, a sample to a slot. */
static int d810_startup(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)
{
	struct snd_pcm_runtime *runtime = substream->runtime;
	int ret;

	ret = snd_pcm_hw_constraint_mask64(runtime, SNDRV_PCM_HW_PARAM_FORMAT,
					   d810_formats(d810_frame_of(dai)));
	if (ret < 0)
		return ret;
	ret = snd_pcm_hw_constraint_minmax(runtime, SNDRV_PCM_HW_PARAM_CHANNELS, 2,
					   d810_channels_max(substream, dai));
	if (ret < 0)
		return ret;

	return snd_pcm_hw_constraint_minmax(runtime, SNDRV_PCM_HW_PARAM_SAMPLE_BITS, 16,
					    d810_width(d810_frame_of(dai)));
}

/*
 * A read or write blocked in the kernel gives up with EIO when no period has come for ALSA's
 * wait time: 100 ms, or 1.1 buffers if that is longer. At long periods that is before the
 * watch has found the clock stopped. So the wait is made to outlast the watch, and a caller
 * blocked in a read or write is told ESTRPIPE as one in poll() is.
 */
static int d810_hw_params(struct snd_pcm_substream *substream, struct snd_pcm_hw_params *params,
			  struct snd_soc_dai *dai)
{
	const struct d810_frame *f = d810_frame_of(dai);
	unsigned int rate = params_rate(params);
	u64 watch = div_u64((u64)params_period_size(params) * D810_CLOCK_WAIT * 1000 + rate - 1, rate);
	u64 alsa = max(100ULL, div_u64((u64)params_buffer_size(params) * 1100, rate));

	/* the frame again: a card may state its slots per stream, after the stream was opened */
	if (params_channels(params) > d810_channels_max(substream, dai) ||
	    params_physical_width(params) > d810_width(f) ||
	    !(d810_formats(f) & pcm_format_to_bits(params_format(params)))) {
		dev_err(dai->dev, "%s: %u channels of %u bits do not fit %u slots of %u bits\n",
			dai->name, params_channels(params), params_physical_width(params),
			d810_slots(f), d810_width(f));
		return -EINVAL;
	}

	substream->wait_time = min_t(u64, max(watch, alsa), LONG_MAX);

	return 0;
}

static struct d810_watch *d810_watch_of(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)
{
	struct d810 *d810 = dev_get_drvdata(dai->dev);

	return &d810->watch[dai->id % D810_LINKS][substream->stream];
}

/*
 * A look at a running stream, from a worker that is not bound to a processor (the default
 * queue): such workers keep off an isolated core, which is where the deck's threads are.
 */
static void d810_watch_look(struct work_struct *work)
{
	struct d810_watch *w = container_of(to_delayed_work(work), struct d810_watch, work);
	struct snd_pcm_substream *substream = w->substream;
	struct snd_pcm_runtime *runtime;
	snd_pcm_uframes_t ptr;
	unsigned long flags;
	bool stopped = false, say = false;

	snd_pcm_stream_lock_irqsave(substream, flags);
	runtime = substream->runtime;
	if (!w->armed || !runtime || runtime->state != SNDRV_PCM_STATE_RUNNING) {
		snd_pcm_stream_unlock_irqrestore(substream, flags);
		return;
	}
	ptr = runtime->status->hw_ptr;
	if (ptr != w->seen) {
		w->seen = ptr;
		w->still = 0;
		w->said = false;
	} else if (++w->still >= D810_CLOCK_PERIODS / D810_CLOCK_LOOK) {
		stopped = true;
		say = !w->said;
		w->said = true;
		/* the stop comes back through d810_trigger, which disarms the watch */
		snd_pcm_stop(substream, SNDRV_PCM_STATE_SUSPENDED);
	}
	snd_pcm_stream_unlock_irqrestore(substream, flags);

	if (!stopped)
		queue_delayed_work(system_dfl_wq, &w->work, w->interval);
	else if (say)
		dev_info(w->dev, "%s: no period for %u ms: the link's clock has stopped\n",
			 w->name, jiffies_to_msecs(w->interval) * w->still);
}

/* In the stream's lock. A start arms the watch, anything that stops the stream disarms it. */
static int d810_trigger(struct snd_pcm_substream *substream, int cmd, struct snd_soc_dai *dai)
{
	struct d810_watch *w = d810_watch_of(substream, dai);
	struct snd_pcm_runtime *runtime = substream->runtime;

	switch (cmd) {
	case SNDRV_PCM_TRIGGER_START:
	case SNDRV_PCM_TRIGGER_RESUME:
	case SNDRV_PCM_TRIGGER_PAUSE_RELEASE:
		w->substream = substream;
		w->name = substream->stream == SNDRV_PCM_STREAM_PLAYBACK ?
			dai->driver->playback.stream_name : dai->driver->capture.stream_name;
		w->seen = runtime->status->hw_ptr;
		w->still = 0;
		w->interval = max(1UL, DIV_ROUND_UP((unsigned long)runtime->period_size * D810_CLOCK_LOOK * HZ,
						    runtime->rate));
		w->armed = true;
		queue_delayed_work(system_dfl_wq, &w->work, w->interval);
		break;
	case SNDRV_PCM_TRIGGER_STOP:
	case SNDRV_PCM_TRIGGER_SUSPEND:
	case SNDRV_PCM_TRIGGER_PAUSE_PUSH:
		w->armed = false;
		break;
	}

	return 0;
}

/* The stream is closing: no look may be left that would find it gone. */
static void d810_shutdown(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)
{
	struct d810_watch *w = d810_watch_of(substream, dai);

	cancel_delayed_work_sync(&w->work);
	w->said = false;
}

static const struct snd_soc_dai_ops d810_dai_ops = {
	.set_fmt = d810_set_fmt,
	.set_tdm_slot = d810_set_tdm_slot,
	.startup = d810_startup,
	.hw_params = d810_hw_params,
	.trigger = d810_trigger,
	.shutdown = d810_shutdown,
};

/* The index of a DAI is the second cell of a sound-dai that names the DSP. */
static struct snd_soc_dai_driver d810_dais[] = {
	{
		.name = "d810-deck1",
		.playback = {
			.stream_name = "Deck 1 Playback",
			.channels_min = 2,
			.channels_max = D810_SLOTS_MAX,
			.rates = D810_RATES,
			.formats = D810_FORMATS,
		},
		.ops = &d810_dai_ops,
	},
	{
		.name = "d810-deck2",
		.id = 1,
		.playback = {
			.stream_name = "Deck 2 Playback",
			.channels_min = 2,
			.channels_max = D810_SLOTS_MAX,
			.rates = D810_RATES,
			.formats = D810_FORMATS,
		},
		.capture = {
			.stream_name = "Record Capture",
			.channels_min = 2,
			.channels_max = D810_SLOTS_MAX,
			.rates = D810_RATES,
			.formats = D810_FORMATS,
		},
		.ops = &d810_dai_ops,
	},
};

static const struct snd_soc_dapm_widget d810_widgets[] = {
	SND_SOC_DAPM_OUTPUT("DECK1"),
	SND_SOC_DAPM_OUTPUT("DECK2"),
	SND_SOC_DAPM_INPUT("REC"),
};

static const struct snd_soc_dapm_route d810_routes[] = {
	{ "DECK1", NULL, "Deck 1 Playback" },
	{ "DECK2", NULL, "Deck 2 Playback" },
	{ "Record Capture", NULL, "REC" },
};

static const struct snd_soc_component_driver d810_component = {
	.dapm_widgets		= d810_widgets,
	.num_dapm_widgets	= ARRAY_SIZE(d810_widgets),
	.dapm_routes		= d810_routes,
	.num_dapm_routes	= ARRAY_SIZE(d810_routes),
	.idle_bias_on		= 1,
};

static int d810_probe(struct platform_device *pdev)
{
	struct d810 *d810;
	int link, stream;

	BUILD_BUG_ON(ARRAY_SIZE(d810_dais) != D810_LINKS);
	BUILD_BUG_ON(D810_CLOCK_PERIODS % D810_CLOCK_LOOK);
	BUILD_BUG_ON(D810_CLOCK_WAIT <= D810_CLOCK_PERIODS + D810_CLOCK_LOOK);

	d810 = devm_kzalloc(&pdev->dev, sizeof(*d810), GFP_KERNEL);
	if (!d810)
		return -ENOMEM;
	for (link = 0; link < D810_LINKS; link++) {
		for (stream = 0; stream <= SNDRV_PCM_STREAM_LAST; stream++) {
			INIT_DELAYED_WORK(&d810->watch[link][stream].work, d810_watch_look);
			d810->watch[link][stream].dev = &pdev->dev;
		}
	}
	platform_set_drvdata(pdev, d810);

	return devm_snd_soc_register_component(&pdev->dev, &d810_component,
					       d810_dais, ARRAY_SIZE(d810_dais));
}

static const struct of_device_id d810_of_match[] = {
	{ .compatible = "pioneerdj,d810" },
	{ }
};
MODULE_DEVICE_TABLE(of, d810_of_match);

static struct platform_driver d810_driver = {
	.probe = d810_probe,
	.driver = {
		.name = "d810",
		.of_match_table = d810_of_match,
	},
};
module_platform_driver(d810_driver);

MODULE_DESCRIPTION("Pioneer DJ D810 mixer DSP: its audio links to the SoC");
MODULE_LICENSE("GPL");
