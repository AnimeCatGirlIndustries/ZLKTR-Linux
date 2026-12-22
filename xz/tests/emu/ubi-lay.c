// SPDX-License-Identifier: GPL-2.0
/*
 * ubi-lay: lay the deck's UBI partition out from inside a running kernel, for the emulator's
 * flash-root cases (xz/docs/kernel/notes/flash-root.md). Attaches the MTD partition named
 * MTD-NAME, unless the command line's ubi.mtd= has (UBI formats its blank blocks on attach),
 * makes each volume, and writes an image into those given one. The deck's own layout script is zlktr-services'; this is the kernel's
 * test of the same steps, with nothing but the kernel's UBI ioctls.
 *
 *   ubi-lay MTD-NAME NAME=SIZE[:IMAGE]...    SIZE in MiB, or "rest" (the last volume only)
 *
 * Built static for the deck: zig cc -target arm-linux-musleabihf -static -Os -idirafter include/uapi
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#define __packed __attribute__((packed))
#include <mtd/ubi-user.h>

static int fail(const char *what)
{
	fprintf(stderr, "ubi-lay: %s: %s\n", what, strerror(errno));
	return 1;
}

static int mtd_number(const char *name)
{
	FILE *f = fopen("/proc/mtd", "r");
	char line[256], want[80];
	int n;

	if (!f)
		return -1;
	snprintf(want, sizeof(want), "\"%s\"", name);
	while (fgets(line, sizeof(line), f))
		if (sscanf(line, "mtd%d:", &n) == 1 && strstr(line, want)) {
			fclose(f);
			return n;
		}
	fclose(f);
	return -1;
}

static long long sys_number(int ubi, const char *attr)
{
	char path[96];
	long long v = -1;
	FILE *f;

	snprintf(path, sizeof(path), "/sys/class/ubi/ubi%d/%s", ubi, attr);
	f = fopen(path, "r");
	if (f) {
		if (fscanf(f, "%lld", &v) != 1)
			v = -1;
		fclose(f);
	}
	return v;
}

/* the UBI device an MTD partition is attached as already (the command line's ubi.mtd=), or -1 */
static int attached_as(int mtd)
{
	int ubi;

	for (ubi = 0; ubi < 32;	/* the kernel's UBI_MAX_DEVICES */ ubi++)
		if (sys_number(ubi, "mtd_num") == mtd)
			return ubi;
	return -1;
}

static int write_image(int ubi, int vol, const char *image)
{
	char path[32], buf[65536];
	struct stat st;
	long long size;
	int in, out;
	ssize_t n;

	in = open(image, O_RDONLY);
	if (in < 0 || fstat(in, &st))
		return fail(image);
	snprintf(path, sizeof(path), "/dev/ubi%d_%d", ubi, vol);
	out = open(path, O_RDWR);
	if (out < 0)
		return fail(path);
	size = st.st_size;
	if (ioctl(out, UBI_IOCVOLUP, &size))
		return fail("UBI_IOCVOLUP");
	while ((n = read(in, buf, sizeof(buf))) > 0)
		if (write(out, buf, n) != n)
			return fail(path);
	if (n < 0)
		return fail(image);
	close(in);
	close(out);
	printf("ubi%d_%d: %lld bytes from %s\n", ubi, vol, size, image);
	return 0;
}

int main(int argc, char **argv)
{
	struct ubi_attach_req att = { .ubi_num = UBI_DEV_NUM_AUTO };
	char path[32];
	int ctrl, dev, i;

	if (argc < 3) {
		fprintf(stderr, "usage: ubi-lay MTD-NAME NAME=SIZE[:IMAGE]...\n");
		return 2;
	}
	att.mtd_num = mtd_number(argv[1]);
	if (att.mtd_num < 0) {
		fprintf(stderr, "ubi-lay: no MTD partition named %s\n", argv[1]);
		return 1;
	}
	ctrl = open("/dev/ubi_ctrl", O_RDONLY);
	if (ctrl < 0)
		return fail("/dev/ubi_ctrl");
	att.ubi_num = attached_as(att.mtd_num);
	if (att.ubi_num < 0 && (att.ubi_num = UBI_DEV_NUM_AUTO, ioctl(ctrl, UBI_IOCATT, &att)))
		return fail("UBI_IOCATT");
	printf("mtd%d (%s) attached as ubi%d: %lld blocks of %lld bytes free, %lld kept for bad blocks\n",
	       att.mtd_num, argv[1], att.ubi_num, sys_number(att.ubi_num, "avail_eraseblocks"),
	       sys_number(att.ubi_num, "eraseblock_size"), sys_number(att.ubi_num, "reserved_for_bad"));
	snprintf(path, sizeof(path), "/dev/ubi%d", att.ubi_num);
	for (i = 0; i < 50 && (dev = open(path, O_RDONLY)) < 0; i++)
		usleep(100000);	/* the node appears once devtmpfs has it */
	if (dev < 0)
		return fail(path);
	for (i = 2; i < argc; i++) {
		struct ubi_mkvol_req req = { .vol_id = UBI_VOL_NUM_AUTO, .alignment = 1,
					     .vol_type = UBI_DYNAMIC_VOLUME };
		char *eq = strchr(argv[i], '='), *colon;

		if (!eq || eq == argv[i] || eq - argv[i] > UBI_MAX_VOLUME_NAME) {
			fprintf(stderr, "ubi-lay: not NAME=SIZE[:IMAGE]: %s\n", argv[i]);
			return 2;
		}
		colon = strchr(eq, ':');
		if (colon)
			*colon = 0;
		req.name_len = eq - argv[i];
		memcpy(req.name, argv[i], req.name_len);
		if (!strcmp(eq + 1, "rest"))
			req.bytes = sys_number(att.ubi_num, "avail_eraseblocks") *
				    sys_number(att.ubi_num, "eraseblock_size");
		else
			req.bytes = atoll(eq + 1) * 1024 * 1024;
		if (ioctl(dev, UBI_IOCMKVOL, &req))
			return fail(req.name);
		printf("volume %d %s: %lld bytes\n", req.vol_id, req.name, (long long)req.bytes);
		if (colon && write_image(att.ubi_num, req.vol_id, colon + 1))
			return 1;
	}
	sync();
	return 0;
}
