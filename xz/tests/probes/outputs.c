/* outputs [0|1|state] [HOLD_SECONDS]: the link driver's outputs call on /dev/mcu-power, for a test
 * with the deck program held: 1 asks the outputs up (the running frame), 0 down (the wound-down
 * frame), state reads what was last asked. The frame asked for stays on the link after the node
 * is closed (xz-linux xz/docs/mculink/spec, The outputs call); HOLD_SECONDS keeps it open anyway. */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>
#define MCULINK_IOC_OUTPUTS		_IOW(0xd8, 1, int)
#define MCULINK_IOC_OUTPUTS_STATE	_IOR(0xd8, 2, int)
int main(int argc, char **argv)
{
	if (argc < 2) { fprintf(stderr, "usage: outputs 0|1|state [HOLD_SECONDS]\n"); return 2; }
	int fd = open("/dev/mcu-power", O_WRONLY | O_CLOEXEC);
	if (fd < 0) { fprintf(stderr, "open /dev/mcu-power: %s\n", strerror(errno)); return 1; }
	int v;
	if (!strcmp(argv[1], "state")) {
		if (ioctl(fd, MCULINK_IOC_OUTPUTS_STATE, &v)) { fprintf(stderr, "state: %s\n", strerror(errno)); return 1; }
		printf("outputs: %d\n", v);
	} else {
		struct timespec t; v = atoi(argv[1]);
		if (ioctl(fd, MCULINK_IOC_OUTPUTS, &v)) { fprintf(stderr, "outputs %d: %s\n", v, strerror(errno)); return 1; }
		clock_gettime(CLOCK_MONOTONIC, &t);
		printf("outputs asked %s at %ld.%03ld\n", v ? "up" : "down", (long)t.tv_sec, t.tv_nsec / 1000000);
	}
	if (argc > 2) sleep(atoi(argv[2]));
	close(fd);
	return 0;
}
