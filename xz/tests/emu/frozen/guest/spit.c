// usage: spit /dev/spidevB.C /dev/gpiochipN line nbytes : prints ready line before, rx bytes, ready after
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <linux/spi/spidev.h>
#include <linux/gpio.h>
static int line_value(const char *chip, int line) {
    int fd = open(chip, O_RDONLY); if (fd < 0) { perror(chip); return -1; }
    struct gpiohandle_request r; memset(&r, 0, sizeof r);
    r.lineoffsets[0] = line; r.lines = 1; r.flags = GPIOHANDLE_REQUEST_INPUT; strcpy(r.consumer_label, "spit");
    if (ioctl(fd, GPIO_GET_LINEHANDLE_IOCTL, &r) < 0) { perror("linehandle"); close(fd); return -1; }
    struct gpiohandle_data d; memset(&d, 0, sizeof d);
    ioctl(r.fd, GPIOHANDLE_GET_LINE_VALUES_IOCTL, &d);
    close(r.fd); close(fd); return d.values[0];
}
int main(int argc, char **argv) {
    int n = atoi(argv[4]); unsigned char tx[256], rx[256];
    for (int i = 0; i < n; i++) tx[i] = i + 1;
    printf("ready before: %d\n", line_value(argv[2], atoi(argv[3])));
    int fd = open(argv[1], O_RDWR); if (fd < 0) { perror(argv[1]); return 1; }
    unsigned char mode = SPI_MODE_1, bits = 8; unsigned speed = 2500000;
    ioctl(fd, SPI_IOC_WR_MODE, &mode); ioctl(fd, SPI_IOC_WR_BITS_PER_WORD, &bits); ioctl(fd, SPI_IOC_WR_MAX_SPEED_HZ, &speed);
    struct spi_ioc_transfer t; memset(&t, 0, sizeof t);
    t.tx_buf = (unsigned long)tx; t.rx_buf = (unsigned long)rx; t.len = n; t.speed_hz = speed; t.bits_per_word = 8;
    if (ioctl(fd, SPI_IOC_MESSAGE(1), &t) < 0) { perror("transfer"); return 1; }
    printf("rx:"); for (int i = 0; i < n; i++) printf(" %02x", rx[i]); printf("\n");
    printf("ready after: %d\n", line_value(argv[2], atoi(argv[3])));
    return 0;
}
