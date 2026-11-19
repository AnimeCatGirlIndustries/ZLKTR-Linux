# SPDX-License-Identifier: GPL-2.0
# The container xz/build.sh runs in: the cross compiler and what the kernel's makefiles call,
# Zig for the link driver's Zig object, Python for drivers.json. Debian 13.7 with every package
# from Debian's snapshot archive at one moment, so the same file gives the same compiler on
# any day: arm-linux-gnueabihf-gcc 14.2.0-19, binutils 2.44-3. The image ID `docker build -q`
# prints is part of a build's key (xz/README.md).
#
#   docker build -q -t xz-kbuild -f xz/kbuild.Dockerfile xz
FROM debian:13.7-slim
ENV DEBIAN_FRONTEND=noninteractive
ARG SNAPSHOT=20261116T030000Z
RUN printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/%s trixie main\n' "$SNAPSHOT" > /etc/apt/sources.list \
    && rm -f /etc/apt/sources.list.d/debian.sources \
    && apt-get update -qq && apt-get install -y -qq --no-install-recommends \
       make gcc libc6-dev bc bison flex perl kmod python3 \
       curl ca-certificates xz-utils \
       gcc-arm-linux-gnueabihf libc6-dev-armhf-cross \
    && rm -rf /var/lib/apt/lists/*
# Zig 0.17.1 (sha256 checked against ziglang.org's index)
ARG ZIG_VERSION=0.17.1
ARG ZIG_SHA256=a1546d5646eb184437918d6635ca6b762a0e889eac09cef720ee7a1ed3fe7795
RUN set -e; cd /opt \
    && curl -fsSL -o zig.tar.xz "https://ziglang.org/download/${ZIG_VERSION}/zig-aarch64-linux-${ZIG_VERSION}.tar.xz" \
    && echo "${ZIG_SHA256}  zig.tar.xz" | sha256sum -c - \
    && tar xJf zig.tar.xz && rm zig.tar.xz && mv "zig-aarch64-linux-${ZIG_VERSION}" zig
ENV PATH="/opt/zig:${PATH}"
ENV ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-
WORKDIR /src
