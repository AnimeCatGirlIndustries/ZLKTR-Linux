# Board values: what U-Boot, the kernel and the emulator have to agree on

Working notes begun in xzii for its `build.board-data` (a board description that every
configuration was to be generated from; xzii's branch `emulator-boot-fuses-power`), kept here
for the values. One row per value: its name (dotted by block), the value with its unit, where it comes from, who
consumes it, and whether ours differs from the stock system's and why. Blocks are in the
order of the memory map.

"unit" as a source means the registers read off the running unit on 2026-11-14, stock
firmware 1.25, kept in the vault in `sittings/2026-11-xzii-bench/unit-registers-04/`
([how they were read](#how-they-were-read)).
Nothing that identifies the unit is here: no Ethernet address, serial number, unique ID or
key. Consumers: `uboot` (a boot loader of ours, or the model of what the stock one leaves),
`dts` (the deck's device tree), `config` (the kernel configuration or command line),
`emulator` (the machine's reset values), `program`, `tests`.

## What each consumer needs, in short

| Consumer | Needs |
|---|---|
| U-Boot, or whatever stands where it stands | the boot mode it is started in (`src.*`); the DDR controller as the plugin leaves it (`mmdc.*`); the NAND page layout and where the boot blocks, the environment and the kernel banks are (`nand.*`); the console (`uart1.*`); the machine number and the command line it hands the kernel (`boot.*`); the Ethernet reference clock and switch setup if it is to load over the network (`enet.*`) |
| The kernel's device tree | every pad as the unit has it (`pads.*`); GPIO directions and polarities (`gpio.*`); bus clocks and modes (`ecspi*`, `i2c*`); the panel's timing and the LVDS mapping (`display.*`); the backlight's period and levels (`pwm1.*`); the audio links' format and the audio mux routing (`ssi*`, `audmux.*`); the Ethernet link (`enet.*`); partitions (`nand.*`) |
| The kernel's configuration and command line | the CPU's top rate from the fuses and the silicon revision (`soc.*`); what the stack relies on being passed: UBI attachment, the isolated core, the console (`boot.cmdline.*`) |
| The emulator | every row marked `emulator`: they are the reset values and fixed answers of its models |

## Rows

### SoC, clocks, reset

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `soc.revision` | i.MX6Q silicon 1.5: `DIGPROG` 0x00630005 | unit | config, emulator | same. QEMU answers 1.0; the model is to answer 1.5 (`emulator.fuses`) |
| `soc.arm_hz` | 996,000,000 (PLL1 divider 83) | unit | dts, config, emulator | same |
| `soc.speed_grade` | 1 GHz part: the stock kernel prints `arm_max_freq=1GHz`; fuse word `CFG3` 0x00620302 | unit | config, emulator | same |
| `clk.ahb_hz`, `clk.ipg_hz` | 132,000,000; 66,000,000 | unit (`CBCDR` 0x00018d00) | dts, emulator | same |
| `clk.perclk_hz` | 22,000,000 (ipg / 3): the clock of the timers, PWM and I2C | unit (`CSCMR1` 0x00900002) | dts, emulator | same |
| `clk.ecspi_hz` | 60,000,000 | unit (`CSCDR2` 0x00012090) | dts, emulator | same |
| `clk.uart_hz` | 80,000,000 | unit (`CSCDR1` 0x00490b00) | uboot, dts, emulator | same |
| `clk.video_pll_hz` | 840,000,000, post-divided by 4: 210,000,000 | unit (`PLL_VIDEO` 0x80002023) | dts, emulator | set by the LVDS driver at a mode set, through `clk.ldb_di0_parent`; before one it is the kernel's default, 296,600,000 (read on the unit under ours, 2026-11-15). With a mode set it reads 840,000,000 with the selector at 210,000,000 and the panel's clock at 30,000,000 (read on the unit under ours, 2026-11-15, images `462039feddfa` and `aa001cb9ec8f`) |
| `clk.ldb_di0_parent` | the video PLL: `CS2CDR` bits 11 to 9 are 0 | unit (`CS2CDR` 0x001700c1) | dts | the tree assigns `ldb_di0_sel` to `pll5_video_div` on the clock controller's node. Without it the selector kept its reset value, `mmdc_ch1_axi` at 528,000,000 (read on the unit under ours, 2026-11-15), and nothing can move it after the clocks are registered ([kernel spec](../spec/README.md#device-trees)). By the kernel's source, **unverified** on the unit: the move happens once while the clocks are set up and puts the PLL that feeds the UARTs on its bypass input for that instant, so a few garbled console characters there are this; it leaves `periph2_clk2_sel` on `pll3_usb_otg`; and a kernel started by kexec from one that already moved the selector finds it moved and prints `ccm: possible glitch: ldb_di0_sel already changed from reset value: 0` at every such start, moving nothing |
| `clk.audio_pll` | powered down: the DSP is the audio clock master | unit (`PLL_AUDIO` 0x00115006) | dts | same |
| `clk.enet_ref_hz` | 50,000,000, from the SoC's own PLL, sent out on the reference pad (`GPR1` bit 21 set) | unit (`PLL_ENET` 0x80002001, `GPR1` 0x48641005) | uboot, dts, emulator | same |
| `clk.gates_dynamic` | the stock drivers gate ECSPI, I2C, GPMI and the graphics cores around each use | unit (CCGR snapshot) | emulator, tests | ours keeps what mainline's drivers do; nothing depends on it |
| `src.sbmr1` | 0x00000ac3: boot configuration bytes 0xc3, 0x0a, 0, 0 (raw NAND) | unit | uboot, emulator | same. QEMU answers 0, so the stock U-Boot says `Boot Device: NOR` (`emulator.reset-controller`) |
| `src.sbmr2` | 0x02000001: boot from the board's straps, fuses not selected, security open | unit | uboot, emulator | same |
| `src.reset_cause` | 0x1 after a power-on | unit (`SRSR`) | emulator | same |
| `wdog1.power_on` | `WCR` 0x0030: not started by the stock system | unit | dts, emulator | ours starts it: the supervisor kicks it |
| `gpc.cntr` | 0x00100000 at rest | unit | emulator | same |
| `gpc.pgc_readable` | no: a read of the graphics domain's registers at GPC + 0x260 raises a bus error on the running unit | unit | emulator | the model is to refuse what the unit refuses (`emulator.power-domains`) |

### Fuses

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `ocotp.lock` | 0x20220003 | unit | emulator | same |
| `ocotp.cfg2`, `ocotp.cfg3` | 0x2002001f, 0x00620302 | unit | config, emulator | same |
| `ocotp.cfg4`, `cfg5`, `cfg6` | 0, 0, 0: no boot configuration in fuses, so the straps decide | unit | uboot, emulator | same |
| `ocotp.mem0`, `mem1`, `mem2` | 0xc0, 0x40, 0x0b | unit | emulator | same |
| `ocotp.gp1`, `gp2`, `misc_conf`, `field_return`, `srk_revoke`, `ana0`, `ana2` | all 0 | unit | emulator | same |
| `ocotp.ana1` | the temperature calibration; per part | unit, kept outside the tree | emulator | the emulator's image carries a made-up word |
| `ocotp.mac`, `ocotp.unique_id`, the key banks | not here: identity, or protected | | | |

### Pads and GPIO

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `pads.*` (189 pins of the devices the tree enables) | mux mode and input select: the tree equals the unit on every one | unit, compared with the built tree by xzii's `unit_capture/registers/compare_dts.py` (archived; `kernel.register-reader` brings it here) | dts, tests | same |
| `pads.i2c3_scl`, `pads.i2c3_sda` | pad control 0x1f8b1 on both, with the input path forced on | unit. The stock table says 0x1b8b1 for SCL and leaves SDA to the boot loader | dts | the tree follows the unit and states both |
| `pads.stated` | the stock table gives no pad control for 147 of its 182 pads (145 of them among the 189 in use) and leaves them as the boot loader set them. The unit has: `0x1b0b0` on 95, `0xb0b1` on 31, `0x1b030` on 8, `0x13030` on 4, `0x30` on 4 (`DISP0_DAT14` to `DISP0_DAT17`), `0x130b0` on 3, `0x100b1` on 1, `0x88` on 1 | unit | uboot, dts | same: the tree states each one, so it does not depend on which boot loader ran (the owner's decision, 2026-11-14) |
| `gpio.outputs` | bank 1: 2. Bank 3: 20, 27, 31. Bank 4: 16, 18, 19, 20, 29, 31. Bank 5: 19, 21, 30, 31. Bank 6: 0 to 5. No others | unit (`GDIR`) | dts, emulator | same |
| `gpio.lan_switch_reset` | bank 4 line 31 is an output, driven high | unit. The board reference says the stock kernel never drives it | dts | the tree may name it as the switch's reset, active low |
| `gpio.interrupts` | enabled at the time: bank 4 line 30, bank 6 line 15, bank 7 lines 12 and 13; all level-low | unit (`IMR`, `ICR`) | dts, emulator | same lines; mainline's drivers choose their own trigger |
| `gpio.touch_irq` | bank 4 line 14 is an input, high at rest, and its interrupt was not enabled when read | unit | dts | the tree gives it to the touch driver, falling edge |
| `gpio.debug_led_green` | bank 4 line 28 is an input: the stock system does not drive it | unit | dts | the tree makes it an LED, an output |

### Buses

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `uart1.baud` | 115200, 8N1 (reference divider 7, `UBIR` 0x1f7, `UBMR` 0xc34) | unit | uboot, dts, config | same |
| `ecspi*.mode`, `ecspi*.clock_hz` | not read off the unit: the stock driver gates the clock around each transfer. Mode 1; 1.5 MHz (power, panel), 2.5 MHz (mixer, jogs) | stock driver source; the panel captures | dts, emulator, tests | same |
| `ecspi5.clock_inverted_on_board` | the mixer bus's clock passes an inverter on the main board | service manual, MAIN 13/15 | dts | to settle with a capture on our kernel: the mode the tree gives is the stock driver's, which works through the inverter |
| `i2c1.hz`, `i2c2.hz`, `i2c3.hz` | 100,000; 100,000; 360,000. Not read off the unit (gated) | stock board file | dts | same |
| `pwm1.period_ns` | 20,000 (50 kHz): 440 counts of the 22 MHz clock | unit (`PWMPR` 0x1b6, clock source 2) | dts | same |
| `pwm1.duty` | 282 of 440 at the time, 64 %: stock's luminance setting 3 | unit (`PWMSAR` 0x11a) | dts, tests | the same duty, the default level, 89 of 248; loader B and our kernel clock the PWM at 66 MHz and count it 846 of 1320 |
| `backlight.sense` | the LED current, and the light, fall as PWM1's duty rises: the signal (`LCD_xPWM`) is the LED driver's current trim (IS31BL3555, pin APWM), full current at a duty of nothing; `BL_EN` (`gpio5_19`) is its enable (pin EN/PWM) | service manual, MAIN 2/15; the part's datasheet | dts | the tree's levels rise with the light: level n is a duty of (248 - n) / 248 (kernel spec, The backlight) |
| `backlight.stock_settings` | the duty at stock's luminance settings 5 to 0: 0, 36, 64, 83, 92 and 96 %; off is 100 % | service manual, MAIN 2/15 (the sheet's table); setting 3 also from the unit (`pwm1.duty`) | dts, program | levels 248, 159, 89, 42, 20 and 10 |
| `backlight.enable_pulse` | `gpio5_19` high, 2 ms, low, 50 ms, high, once at start; never lowered afterwards | stock board file ("for IS31BL3555-ZLS4 errata") | dts | differs, and the pulse is not needed: mainline's `pwm-backlight` raises the line once after the PWM and lowers it at level 0, and from off that one edge starts the LED driver, the light at the level asked (unit, by eye, 2026-12-05, at levels 89 and 248) |
| `touch.x_plate_ohms` | 4005 | stock board file | dts, emulator | same |
| `touch.max_rt` | 3300: a touch resistance above it is dropped | stock board file | dts, emulator | same |
| `touch.poll_period_ms` | 3 | stock board file | dts, emulator | same |
| `touch.pen_line` | `gpio4_14`, low while touched; the stock driver polls it and requests no interrupt | stock board file and driver | dts, emulator | the tree uses it as a falling-edge interrupt and as the pen-down line, which is what the kernel's driver wants |
| `touch.calibration` | pixel x = 799.3 - 0.20062 x raw X; pixel y = 0.12107 x raw Y - 12.7, raw values 12-bit. Raw X is high at the left edge (about 3984) and near 0 at the right; raw Y about 105 at the top and 4070 at the bottom. Good to about 8 pixels: five fingertip presses on one unit | unit ([bench reference](../../../../../xzii/docs/components/bench/reference/README.md#touch)): the stock program's reads of its touch device while named items of the stock screen were pressed | program | the program's decoder takes these as its first constants; the kernel's driver reports the same raw values. Pressure is not visible under the stock driver and is to measure under ours |
| `touch.pressure` | not known: the stock driver gives its program a position and a touched flag, never the touch resistance | stock driver | dts, program | to measure with our kernel on the unit: the resistance of a finger and of a nail, what `ti,max-rt` = 3300 then drops, and whether a light touch chatters without the stock driver's three-poll release (`kernel.boot-on-unit`) |

### Audio

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `ssi1.format`, `ssi2.format` | I2S slave, synchronous, network mode, two words a frame, 24-bit words; both transmit and receive on. `SCR` 0x115f, `STCR` and `SRCR` 0x38d, `STCCR` 0x56100, `SRCCR` 0x40100 | unit | dts, emulator, program | the words, the frame and the clock words are the same (`STCCR`, `SRCCR` equal); one FIFO a direction where stock has two, and the receiver on only while capture runs: read on the unit, [audio](../../audio/spec/README.md#the-registers-against-stock) |
| `audmux.routes` | port 1 takes its frame and bit clocks and its data from port 3; port 2 from port 5; port 3 from port 1; port 5 from port 2. `PTCR1` 0x94800800, `PDCR1` 0x4000, `PTCR2` 0xa5000800, `PDCR2` 0x8000, `PDCR5` 0x2000 | unit | dts, emulator | same, read on the unit under this kernel ([audio](../../audio/spec/README.md#the-registers-against-stock)) |

### Display

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `display.pixel_clock_hz` | 30,000,000 (210 MHz / 7) | unit (`CS2CDR` 0x001700c1, `CSCMR2` 0x02b92f06) | dts, emulator, program | same |
| `display.timing` | 800 x 480 active; 928 x 525 total; horizontal sync 48, back porch 40, front porch 40; vertical sync 3, back porch 29, front porch 13 | unit (IPU1 display interface 0: `SW_GEN0_1` 0x1cf90000, `SCR_CONF` 0x20c, repeat counts 480 and 800, offsets 32 and 88) | dts, emulator, program | same: the tree's `panel-timing` equals it |
| `display.refresh_hz` | 61.576 (30 MHz / 928 / 525), the rate measured on the panel | derived | program, emulator | same. The emulator's stand-in runs at 75 (`emulator.display`) |
| `display.lvds` | channel 0 from IPU1's interface 0, 18-bit, SPWG mapping, vertical sync active low. `GPR2` 0x201, `GPR3` 0 | unit | dts, emulator | same |
| `gpu.cores` | 3D at `0x00130000` (interrupt 41 in the stock numbering), 2D at `0x00134000` (42), vector at `0x02204000` (43); core clock 156 MHz | unit (Galcore's parameters) | dts, emulator | same addresses; the vector core is off in ours |
| `gpu.identity` | 3D: GC2000 revision `0x5108`. 2D: GC320 revision `0x5007`. Vector: GC355 revision `0x1215`. Feature words as xz-emu's `machine/vivante.c` declares them | unit, as the kernel's etnaviv driver reads them there; the stock driver records the same at its start, and the etnaviv project's record of the i.MX6 Quad says the same, word for word | emulator, program | the 2D stand-in reports the 2D core's words. Not read: the raw limit registers, the chip date and time, the idle and control registers (`kernel.unit-controller-registers`). The GC320's words are declared in xz-emu's `machine/vivante.c`; xzii's archived `tests/e2e/emulator/cases/gfx_probe.py` declared them a second time |
| `display.stock_presentation_hz` | 30.9: the stock program presents on every second refresh | unit (the IPU sync interrupt's rate) | program | ours targets every refresh |
| `ipu.buffer_take` | a ready display buffer is taken 0.48 ms after its channel's end-of-frame interrupt, in the blanking: the ready bit cleared and the current buffer changed in one step (468 to 485 us after the flip event's time); a commit inside that time is taken in the same blanking | unit (channel 23's bits read through `/dev/mem` around flip events, 2026-12-05; kernel spec, Page flips) | emulator, program, tests | the emulator's `IPU_TAKE_NS`, 480,000 (xz-emu `1a48cc9`); the driver looks at none of it |

### Ethernet and USB

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `enet.link` | RMII, 100 Mbit, full duplex, frames to 1518 bytes. `RCR` 0x05ee0124, `TCR` 0x4, `ECR` 0xf0000102 | unit | uboot, dts, emulator | same: a fixed link |
| `enet.mdc_hz` | about 2,360,000 (`MSCR` 0x11a) | unit | uboot, dts | same |
| `enet.address` | not fused; the stock system takes it from the U-Boot environment | unit | uboot, config, program | ours takes it from the same place (zlktr-xz's [supervisor, The identity](../../../../../zlktr-xz/docs/components/supervisor/spec/README.md#the-identity): `ethaddr` from the `env` partition) |
| `usb.otg.mode`, `usb.host1.mode` | device; host. Both ports high speed and connected. `USBMODE` 0x1a and 0x13 | unit | dts, emulator | same |

### Memory

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `mmdc.config` | the DDR controller as U-Boot's plugin leaves it: `MDCTL` 0x84190000, `MDPDC` 0x00025576, `MDOTC` 0x09444040, `MDCFG0` 0x898e7955, `MDCFG1` 0xff328f64, `MDCFG2` 0x01ff00db, `MDMISC` 0x40011740, `MDRWD` 0x000026d2, `MDOR` 0x008e1023, `MDASP` 0x27, `MAPSR` 0x00001047 | unit | uboot, emulator | same: a boot loader of ours has to produce these; the emulator's memory controller has to accept them (`emulator.boot-plugin`) |
| `mmdc.calibration` | the unit's own results of the plugin's calibration (ZQ, write levelling, gating, read and write delays): `MPZQHWCTRL` 0xa138cbc3, `MPWLDECTRL0` 0x001f0022, `MPDGCTRL0` 0x43160327, `MPRDDLCTL` 0x473f3c41, `MPWRDLCTL` 0x43434945 and the rest of the block | unit, the whole block kept in `build/` | emulator | per board: the emulator answers the polls, it does not need these numbers |

### NAND and boot

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `nand.layout` | 2048-byte pages, 64 spare; 10 metadata bytes, four 512-byte blocks, BCH strength 8; the bad-block mark swapped with data byte 1999 | unit ([raw pages](../../../../../xz-emu/docs/reference/nand/unit.md#against-the-units-raw-pages)) | uboot, dts, emulator, tests | same |
| `nand.boot_blocks` | control blocks at pages 0, 64, 128, 192 (Hamming coded); bad-block table at 256 to 448; firmware at pages 512 and 1024, 114 pages | unit ([boot ROM digest](../../../../../xz-emu/docs/reference/boot-rom.md)) | uboot, emulator | same |
| `nand.env` | offset 0x400000, eight sectors of 0x20000 | unit | uboot, dts, config, tests | same |
| `nand.kernel_bank_a`, `nand.kernel_bank_b` | 0x500000 and 0xf00000; U-Boot reads 0x700000 of each | unit | uboot, dts, tests | same |
| `nand.partitions` | the stock table, 17 entries | unit ([boot and storage](../../../../../xzii/docs/boards/xdj-xz/boot-and-storage.md#nand-layout)) | uboot, dts | same; writable, as on the stock kernel |
| `boot.machine_number` | 3980 | stock source | uboot | ours boots with an appended tree, not a machine number (`kernel.boot-image`) |
| `boot.load_address` | 0x10800000; the kernel image's own load and entry 0x10008000 | unit (environment), capture | uboot, tests | same |
| `boot.cmdline.stock` | `console=ttymxc0,115200 fec_mac=<address> mtdparts=gpmi-nand:<table> consoleblank=0 ti_tsc=1 jtag=on isolcpus=3` | unit | uboot, config | ours needs, besides the console: `isolcpus=3`, `nohz_full=3`, `irqaffinity=0-1` (`kernel.cmdline`), and the UBI reserve it settles on (`kernel.ubi-reserve`) |
| `boot.rom` | the unit's boot ROM, 23 of its 24 pages readable | unit, kept outside the tree | emulator | not ours to change |

## How they were read

Done on with the stock firmware 1.25 running, read-only throughout: 1058
registers in 30 blocks, the non-secret fuse words, and the boot ROM. The values are kept
in the vault in `sittings/2026-11-xzii-bench/unit-registers-04/`; what they say, value by
value, is in this file. The tools below are xzii's, in its `unit_capture/registers/` as
archived at `bfd982e7` (the record; `kernel.register-reader` brings them here), and the paths
are relative to that tree.

| Step | What |
|---|---|
| The reader | the unit has nothing that can read a register, so `unit_capture/registers/memread.c` is built for it (`zig cc -target arm-linux-musleabi -mcpu=cortex_a9 -static -Os -s`) and copied to `/dev/shm`, which is the stock root's RAM file system. It opens `/dev/mem` read-only and maps it read-only: nothing can be written through it. One access of exactly a register's width per register; nothing between registers is touched. It is removed when the run ends |
| The run | `uv run unit_capture/registers/read.py --unit root@<address> --tool <memread> --out unit/bench/<new directory> [--rom]`. It writes the list of what it is about to read (`list.json`) before reading anything |
| The order | first the blocks that are always clocked: the clock controller, GPC, the reset controller, the analog block. From the clock gates just read it decides the rest: a block is read only if every gate it needs reads as on |
| What is listed | configuration and status registers only. Never a data, receive or transmit register, nor one that clears when read. The registers are a table in `read.py` |
| Fuses | the shadow registers of the lock, configuration, memory, analog and general-purpose words, directly. Never the key, SRK, Ethernet address or unique-ID words |
| The ROM | a page at a time, each page twice, the two compared |
| Then | `uv run unit_capture/registers/compare_dts.py --registers <registers.json> --dtb <the deck's built tree>` holds the tree's pins and GPIOs against what was read |

What the reader cannot do, each found on the unit and none of which disturbed it:

| Limit | Detail |
|---|---|
| The two power-domain blocks | a read at GPC + 0x260 (the graphics domain) raised a bus error in the reader. Neither that block nor the processor one at + 0x2A0 is in the list |
| The ROM's last page | `0x17000` to `0x17fff` raises a bus error on read. The other 23 pages read; the file has zeros there and says so |
| Blocks whose clock the stock drivers switch around every transfer | ECSPI 1 to 5, I2C 1 to 3, GPMI, BCH and the DMA engine, and the three graphics cores. A gate seen on may be off when the register is read, so none of them is read. Their values come from the stock source and the captures |
| The stock fuse files, read in bulk | reading all 128 files under `/sys/fsl_otp` in a row left the fuse controller's error flag set (`OCOTP_CTRL` 0x200): a protected word was among them. From then the stock driver returns nothing for any word, until the unit is switched off and on. Nothing was written and the flag is not persistent; the run no longer goes through those files |

Still not read: the registers of the blocks in the third row, and the ROM's last page.

### What the ROM image shows

A first look at the image itself,, by scanning it; none of it has run.

| Question | Answer |
|---|---|
| Which ROM | its version word at `0x48` is `0x15`, which goes with the silicon revision 1.5 the unit reports; a 2007 to 2013 copyright string |
| Where its code is | pages 0 to 16 (the first 68 KiB) hold code and tables, page 17 mostly tables, pages 18 to 22 are all `0xff`: unused |
| The function table the plugin uses | at `0xC0`: five entries, the third the one the boot ROM digest names for the plugin's call |
| Does anything in the readable 23 pages lead into the page that could not be read | no call or branch found: every Thumb and ARM call in the image was resolved and none lands in `0x17000` to `0x17fff`. Two aligned words in the image have a value in that range: one is an entry of a table of device codes (its neighbours are `0x16201`, `0x15201`, `0x1e202`), the other is the value `0x17000` in a table beside two fuse-register addresses, which reads as the start of a region the ROM protects, not as code it runs |

So, as far as a scan can say, the boot path stays in what was read, and the page that
does not answer is a region the ROM closes behind itself. Whether that holds is settled
when the image runs: stage 5 begins by starting the machine from the image with nothing
else placed, logging every access to a block the machine does not have, and adding what
the ROM asks for, block by block.
