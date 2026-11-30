# SPDX-License-Identifier: GPL-3.0-only
# The frozen check's stick tools (stick.py): xzii's rootfs build image (xzii bfd982e7,
# toolchain/rootfs.Dockerfile) with only what makes and checks the emulator's USB stick image:
# exFAT tools and a partitioner, in the image so that making or checking a stick needs no
# network once it is built. Run privileged, it attaches the image file as a loop device.
FROM alpine:3.21
RUN apk add --no-cache exfatprogs sfdisk
