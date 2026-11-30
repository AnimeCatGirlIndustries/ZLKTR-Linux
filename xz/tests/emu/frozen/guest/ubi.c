// The three UBI calls the check needs and the utility root image has no tool for.
//   ubi attach <mtd number>            attach an MTD device; prints the UBI device number
//   ubi mkvol <ubi number> <name> <bytes>   make a dynamic volume; prints its number
//   ubi detach <ubi number>
// Exit 0 on success; otherwise the failed call's error is on stderr.
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

// include/uapi/mtd/ubi-user.h
struct attach_req {
    int32_t ubi_num, mtd_num, vid_hdr_offset;
    int16_t max_beb_per1024;
    int8_t disable_fm, need_resv_pool;
    int32_t wl_threshold;
    int8_t padding[4];
};
struct mkvol_req {
    int32_t vol_id, alignment;
    int64_t bytes;
    int8_t vol_type;
    uint8_t flags;
    int16_t name_len;
    int8_t padding2[4];
    char name[128];
} __attribute__((packed));
#define UBI_IOCMKVOL _IOW('o', 0, struct mkvol_req)
#define UBI_IOCATT _IOW('o', 64, struct attach_req)
#define UBI_IOCDET _IOW('o', 65, int32_t)
#define UBI_AUTO (-1)
#define UBI_DYNAMIC_VOLUME 3

static int fail(const char *what) { perror(what); return 1; }

int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "attach")) {
        struct attach_req r = { .ubi_num = UBI_AUTO, .mtd_num = atoi(argv[2]) };
        int fd = open("/dev/ubi_ctrl", O_RDONLY);
        if (fd < 0) return fail("/dev/ubi_ctrl");
        if (ioctl(fd, UBI_IOCATT, &r) < 0) return fail("attach");
        printf("%d\n", r.ubi_num);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "detach")) {
        int32_t n = atoi(argv[2]);
        int fd = open("/dev/ubi_ctrl", O_RDONLY);
        if (fd < 0) return fail("/dev/ubi_ctrl");
        if (ioctl(fd, UBI_IOCDET, &n) < 0) return fail("detach");
        return 0;
    }
    if (argc == 5 && !strcmp(argv[1], "mkvol")) {
        struct mkvol_req r = { .vol_id = UBI_AUTO, .alignment = 1, .bytes = atoll(argv[4]),
                               .vol_type = UBI_DYNAMIC_VOLUME, .name_len = (int16_t)strlen(argv[3]) };
        char dev[32];
        int fd;
        if (strlen(argv[3]) > 127) { fprintf(stderr, "name too long\n"); return 1; }
        strcpy(r.name, argv[3]);
        snprintf(dev, sizeof dev, "/dev/ubi%d", atoi(argv[2]));
        fd = open(dev, O_RDONLY);
        if (fd < 0) return fail(dev);
        if (ioctl(fd, UBI_IOCMKVOL, &r) < 0) return fail("mkvol");
        printf("%d\n", r.vol_id);
        return 0;
    }
    fprintf(stderr, "usage: ubi attach <mtd> | ubi mkvol <ubi> <name> <bytes> | ubi detach <ubi>\n");
    return 2;
}
