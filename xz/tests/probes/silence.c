/* silence DEVICE SECONDS [PERIOD_FRAMES] [TONE_HZ [DBFS]]
 *
 * Plays on a playback PCM of the deck's card (raw ioctls, no library): S24_LE, 2 channels,
 * 44,100 Hz, four periods of PERIOD_FRAMES (default 128). Without TONE_HZ, digital silence;
 * with it, a sine of TONE_HZ at DBFS (default -20) on both channels, faded in over 50 ms at the
 * start and out over 50 ms at the end, so the tool makes no click of its own. SECONDS 0 plays
 * until SIGINT or SIGTERM, which also fades out and drains. Prints the monotonic times (the
 * kernel log's clock) of the open, the start, the drain's end and the close. */
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>
#include <sound/asound.h>

#define RATE 44100
#define FADE (RATE / 20)

static volatile sig_atomic_t stop;
static void on_signal(int s) { (void)s; stop = 1; }
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static void mask(struct snd_pcm_hw_params *p, int param, unsigned v)
{
	struct snd_mask *m = &p->masks[param - SNDRV_PCM_HW_PARAM_FIRST_MASK];
	memset(m, 0, sizeof(*m)); m->bits[v >> 5] |= 1u << (v & 31);
}
static void exact(struct snd_pcm_hw_params *p, int param, unsigned v)
{
	struct snd_interval *i = &p->intervals[param - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL];
	i->min = i->max = v; i->integer = 1;
}
int main(int argc, char **argv)
{
	if (argc < 3) { fprintf(stderr, "usage: silence DEVICE SECONDS [PERIOD_FRAMES] [TONE_HZ [DBFS]]\n"); return 2; }
	double seconds = atof(argv[2]);
	unsigned period = argc > 3 ? atoi(argv[3]) : 128;
	double hz = argc > 4 ? atof(argv[4]) : 0, dbfs = argc > 5 ? atof(argv[5]) : -20;
	double amp = hz > 0 ? pow(10, dbfs / 20) * 8388607.0 : 0;
	struct sigaction sa = { .sa_handler = on_signal };
	sigaction(SIGINT, &sa, NULL); sigaction(SIGTERM, &sa, NULL);
	if (period < 8 || period > 4096) { fprintf(stderr, "period: 8 to 4096 frames\n"); return 2; }

	double t_open = now();
	int fd = open(argv[1], O_RDWR | O_CLOEXEC);
	if (fd < 0) { fprintf(stderr, "open: %s\n", strerror(errno)); return 1; }
	struct snd_pcm_hw_params p;
	memset(&p, 0, sizeof(p));
	for (int i = SNDRV_PCM_HW_PARAM_FIRST_MASK; i <= SNDRV_PCM_HW_PARAM_LAST_MASK; i++)
		memset(&p.masks[i - SNDRV_PCM_HW_PARAM_FIRST_MASK], 0xff, sizeof(struct snd_mask));
	for (int i = SNDRV_PCM_HW_PARAM_FIRST_INTERVAL; i <= SNDRV_PCM_HW_PARAM_LAST_INTERVAL; i++)
		p.intervals[i - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL].max = ~0U;
	p.rmask = ~0U; p.info = ~0U;
	mask(&p, SNDRV_PCM_HW_PARAM_ACCESS, SNDRV_PCM_ACCESS_RW_INTERLEAVED);
	mask(&p, SNDRV_PCM_HW_PARAM_FORMAT, SNDRV_PCM_FORMAT_S24_LE);
	exact(&p, SNDRV_PCM_HW_PARAM_CHANNELS, 2);
	exact(&p, SNDRV_PCM_HW_PARAM_RATE, RATE);
	exact(&p, SNDRV_PCM_HW_PARAM_PERIOD_SIZE, period);
	exact(&p, SNDRV_PCM_HW_PARAM_PERIODS, 4);
	if (ioctl(fd, SNDRV_PCM_IOCTL_HW_PARAMS, &p)) { fprintf(stderr, "hw_params: %s\n", strerror(errno)); return 1; }
	if (ioctl(fd, SNDRV_PCM_IOCTL_PREPARE)) { fprintf(stderr, "prepare: %s\n", strerror(errno)); return 1; }

	static int buf[4096 * 2];
	long want = seconds > 0 ? (long)(seconds * RATE) : -1, n = 0, end = -1;
	int xruns = 0; double t_start = 0;
	for (;;) {
		if (end < 0 && (stop || (want >= 0 && n + FADE >= want)))
			end = n + FADE;		/* the fade out begins here */
		if (end >= 0 && n >= end)
			break;
		for (unsigned i = 0; i < period; i++) {
			long k = n + i;
			double g = 1;
			if (k < FADE) g = (double)k / FADE;
			if (end >= 0) { double h = (double)(end - k) / FADE; if (h < g) g = h < 0 ? 0 : h; }
			int v = (int)lrint(amp * g * sin(2 * M_PI * hz * k / RATE));
			buf[2 * i] = buf[2 * i + 1] = v;
		}
		struct snd_xferi x = { .buf = buf, .frames = period };
		if (ioctl(fd, SNDRV_PCM_IOCTL_WRITEI_FRAMES, &x)) {
			if (errno == EINTR) continue;
			if (errno == EPIPE || errno == ESTRPIPE) { xruns++; ioctl(fd, SNDRV_PCM_IOCTL_PREPARE); continue; }
			fprintf(stderr, "write: %s (errno %d)\n", strerror(errno), errno); return 1;
		}
		if (!t_start && n + (long)x.result >= 4L * period) t_start = now();
		n += x.result;
	}
	/* a period of silence after the fade, so the last word the SSI repeats is zero */
	memset(buf, 0, sizeof(buf));
	struct snd_xferi z = { .buf = buf, .frames = period };
	ioctl(fd, SNDRV_PCM_IOCTL_WRITEI_FRAMES, &z);
	while (ioctl(fd, SNDRV_PCM_IOCTL_DRAIN) && errno == EINTR) ;
	double t_drained = now();
	close(fd);
	printf("%s %s: open %.3f start %.3f drained %.3f closed %.3f; %ld frames, %d underruns or stops\n",
	       argv[1], hz > 0 ? "tone" : "silence", t_open, t_start, t_drained, now(), n, xruns);
	return 0;
}
