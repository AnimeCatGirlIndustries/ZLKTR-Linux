# SPDX-License-Identifier: GPL-2.0
# A C object (every kernel call: dev.c) and a Zig object (the logic: link.zig, also tested on
# the host with `zig test`).
obj-$(CONFIG_XZ_MCULINK) += mculink.o
mculink-y := dev.o link.o

# The Zig object, built to the kernel's ABI for this board: ARMv7-A in Thumb-2 like the kernel,
# soft float (no floating point or NEON instructions: a float operation would become a call to
# a helper the kernel does not have, and fail at link), freestanding, no stack protector, stack
# probes or unwind tables, and ReleaseSmall, so that no safety check exists that could panic.
ZIG_CPU := generic+v7a+soft_float
quiet_cmd_zig_obj = ZIG     $@
      cmd_zig_obj = zig build-obj $< -target thumb-freestanding-eabi -mcpu=$(ZIG_CPU) \
		-O ReleaseSmall -fno-stack-check -fno-stack-protector -fno-unwind-tables -fstrip \
		--cache-dir $(obj)/.zig-cache --global-cache-dir $(obj)/.zig-cache \
		-femit-bin=$@

$(obj)/link.o: $(src)/link.zig FORCE
	$(call if_changed,zig_obj)
targets += link.o
