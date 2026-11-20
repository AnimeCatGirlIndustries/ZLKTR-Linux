// SPDX-License-Identifier: GPL-2.0-only
/*
 * The D810 mixer DSP of the Pioneer DJ XDJ-XZ, as the SoC's sound card sees it.
 *
 * The DSP mixes and drives every output of the machine. The SoC plays one stereo deck
 * into it on each of two serial links and takes its stereo record output back on the
 * second. The DSP's host is the mixer microcontroller: the SoC has no register, line or
 * interrupt of the DSP's, so nothing here touches hardware. What the driver does is say
 * what the links are, so that a request they cannot carry is refused when it is made:
 *
 *   - the DSP runs at 44,100 Hz and gives each link its bit and frame clocks;
 *   - a frame is two slots of 32 bit clocks, a 24-bit sample at the head of each: I2S;
 *   - link 0 (deck 1) is played into only; link 1 (deck 2) is played into and carries
 *     the record output the other way.
 */

#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/platform_device.h>
#include <sound/pcm.h>
#include <sound/soc.h>

#define D810_RATES	SNDRV_PCM_RATE_44100
#define D810_FORMATS	SNDRV_PCM_FMTBIT_S24_LE

/* The clocks are the DSP's and their shape is fixed: a card that says otherwise is wrong. */
static int d810_set_fmt(struct snd_soc_dai *dai, unsigned int fmt)
{
	if ((fmt & SND_SOC_DAIFMT_FORMAT_MASK) != SND_SOC_DAIFMT_I2S ||
	    (fmt & SND_SOC_DAIFMT_INV_MASK) != SND_SOC_DAIFMT_NB_NF ||
	    (fmt & SND_SOC_DAIFMT_CLOCK_PROVIDER_MASK) != SND_SOC_DAIFMT_CBP_CFP) {
		dev_err(dai->dev,
			"%s: the link is I2S with the DSP giving both clocks, not format 0x%x\n",
			dai->name, fmt);
		return -EINVAL;
	}

	return 0;
}

static const struct snd_soc_dai_ops d810_dai_ops = {
	.set_fmt = d810_set_fmt,
};

/* The index of a DAI is the second cell of a sound-dai that names the DSP. */
static struct snd_soc_dai_driver d810_dais[] = {
	{
		.name = "d810-deck1",
		.playback = {
			.stream_name = "Deck 1 Playback",
			.channels_min = 2,
			.channels_max = 2,
			.rates = D810_RATES,
			.formats = D810_FORMATS,
		},
		.ops = &d810_dai_ops,
	},
	{
		.name = "d810-deck2",
		.playback = {
			.stream_name = "Deck 2 Playback",
			.channels_min = 2,
			.channels_max = 2,
			.rates = D810_RATES,
			.formats = D810_FORMATS,
		},
		.capture = {
			.stream_name = "Record Capture",
			.channels_min = 2,
			.channels_max = 2,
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
