# Board values: what U-Boot, the kernel and the emulator have to agree on

Working notes begun in the archived deck project for its `build.board-data` (a board description that every
configuration was to be generated from; the archived deck project's branch `emulator-boot-fuses-power`), kept here
for the values. One row per value: its name (dotted by block), the value with its unit, where it comes from, who
consumes it, and whether ours differs from the stock system's and why. Blocks are in the
order of the memory map.

"unit" as a source means the registers read off the running unit on 2026-11-14, stock
firmware 1.25, by the archived deck project's bench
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
| `soc.revision` | i.MX6Q silicon 1.5: `DIGPROG` 0x00630005 | unit | config, emulator | same: the emulator answers 1.5 (DIGPROG 0x00630005) |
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
| `ocotp.mem0`, `mem1`, `mem2` | 0xc0, 0x40, 0x0b | unit | emulator | MEM0 the same in the emulator (imx_thermal then reports the automotive grade, 125 C); MEM1 and MEM2 left 0 there: memory trims that may be the part's own, read by nothing |
| `ocotp.gp1`, `gp2`, `misc_conf`, `field_return`, `srk_revoke`, `ana0`, `ana2` | all 0 | unit | emulator | same |
| `ocotp.ana1` | the temperature calibration; per part | unit, kept outside the tree | emulator | the emulator's image carries a made-up word |
| `ocotp.mac`, `ocotp.unique_id`, the key banks | not here: identity, or protected | | | |

### Pads and GPIO

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `pads.*` (189 pins of the devices the tree enables) | mux mode and input select: the tree equals the unit on every one | unit, compared with the built tree by the archived deck project's `unit_capture/registers/compare_dts.py` (archived; `kernel.register-reader` brings it here) | dts, tests | same |
| `pads.i2c3_scl`, `pads.i2c3_sda` | pad control 0x1f8b1 on both, with the input path forced on | unit. The stock table says 0x1b8b1 for SCL and leaves SDA to the boot loader | dts | the tree follows the unit and states both |
| `pads.stated` | the stock table gives no pad control for 147 of its 182 pads (145 of them among the 189 in use) and leaves them as the boot loader set them. The unit has: `0x1b0b0` on 95, `0xb0b1` on 31, `0x1b030` on 8, `0x13030` on 4, `0x30` on 4 (`DISP0_DAT14` to `DISP0_DAT17`), `0x130b0` on 3, `0x100b1` on 1, `0x88` on 1 | unit | uboot, dts | the tree states each one, so it does not depend on which boot loader ran (the owner's decision, 2026-11-14); the unit's value on all but the nine in `pads.pulls_from_board` and the six in `pads.audio_inputs` |
| `pads.pulls_from_board` | pads whose pull the unit (the stock loader) or the stock table sets against the board: the four ECSPI1 pads (`EIM_D16` to `D19`, 0x1b0b0, the 100k pull-up on) where MAIN 8/15 says "Config: GPIO, Pull Down" with 4.7k to ground (R1507); `ERP_REQ` and `ERP_WRITE` (0x1b0b0) against their 4.7k pull-downs; `ERP_CONT` and `PNL_CONT` (0x1b0b0), high-active inputs of the microcontrollers whose pull-downs are not fitted, so the pull-up held them asserted; `PNL_REQ` (0x1b0b0), high active with no pull on the board, so it read asserted while the panel's microcontroller is in reset; the jogs' ready lines `xRDY2` and `xRDY1` (stock table 0x100b1, no pull), low when ready with no pull on the main board, so a jog in reset left them floating | service manual, MAIN 1/15, 7/15, 8/15; the mculink spec for what each level means | dts | the first nine pull down (0x130b0), the two ready lines pull up (0x1b0b1), everything else in each value kept; `xz/pads.py` lists the eleven (`FROM_BOARD`, with the six of `pads.audio_inputs`). Not yet seen on the unit (`kernel.dts-unit-checks`) |
| `pads.audio_inputs` | the six audio pads that only receive, `AUD3`'s and `AUD5`'s bit clock, word clock and data in (`CSI0_DAT4`, `DAT6`, `DAT7`, `KEY_COL0`, `KEY_COL1`, `KEY_ROW1`): 0x1b0b0, drive strength 6, 25 ohm at 3.3 V | unit; i.MX 6Dual/6Quad reference manual, rev. 2 (drive field 0: HI-Z) | dts | 0x1b080, no output driver: a reset with no shutdown leaves the pads on the links with the mux's defaults driving the clocks ([audio](../../audio/spec/README.md#starting-and-stopping-against-stock)); `xz/pads.py` lists them (`FROM_BOARD`) |
| `gpio.outputs` | bank 1: 2. Bank 3: 20, 27, 31. Bank 4: 16, 18, 19, 20, 29, 31. Bank 5: 19, 21, 30, 31. Bank 6: 0 to 5. No others | unit (`GDIR`) | dts, emulator | the same less two: the tree does not drive bank 1 line 2 (`AUTH_xRST`, `auth.reset`) or bank 4 line 29 (the red debug LED's, not fitted: `gpio.debug_leds`); bank 4 line 31 by a hog (`gpio.lan_switch_reset`) |
| `gpio.lan_switch_reset` | bank 4 line 31 is an output, driven high. It is the switch's `RESETB` (`LANHUB_xRST`), active low, with a 4.7k pull-down at the switch and 75k inside it: the switch is in reset unless the SoC drives the line high | unit; service manual, MAIN 12/15. The stock kernel never drives it: the loader raises it | uboot, dts | the tree holds it high by a hog (`lan-switch-reset-hog`), so the switch is out of reset whatever started the kernel; a line the loader already raised does not move |
| `gpio.interrupts` | enabled at the time: bank 4 line 30, bank 6 line 15, bank 7 lines 12 and 13; all level-low | unit (`IMR`, `ICR`) | dts, emulator | bank 7 line 13 only (`PMIC_xINT`, the PMIC's), level-low as the tree gives it; and bank 4 line 14, the touch controller's (`gpio.touch_irq`). Nothing here consumes bank 4 line 30 (`USB1_OCS`), bank 6 line 15 (`SD3_xCD`, the debug header's, with USDHC3 disabled) or bank 7 line 12 (`USB2_OCS`) |
| `gpio.touch_irq` | bank 4 line 14 is an input, high at rest, and its interrupt was not enabled when read | unit | dts | the tree gives it to the touch driver, falling edge |
| `gpio.debug_leds` | bank 4 line 28 is an input: the stock system does not drive it; line 29 is an output. The two debug LEDs (`IMX_IND_LED1` red on bank 4 line 29, `IMX_IND_LED2` green on line 28), their transistors and base resistors (D1301, D1302, Q1301, Q1302, R1347, R1348) are drawn "for debug", not fitted | unit; service manual, MAIN 7/15 | dts | not described: no LED nodes; the two pads are parked with the unused ones at the unit's value, and the lines keep their net names |
| `gpio.line_names` | every line that carries a net, by the schematic's name for it: the microcontrollers' side lines, the resets, the interrupts, the over-current lines, the key LEDs, the boot straps | service manual, MAIN 6/15, 7/15, 8/15 | dts | `gpio-line-names` in `&gpio1` to `&gpio7`. Stock's pad table numbers the two USB-A over-current lines the other way round from the nets (`GPIO_17` is its "USB-A 1 OCS", the schematic's `USB2_OCS`): the tree's names are the nets' |
| `gpio.boot_straps` | `EIM_DA0` to `DA15` are `BT_CFG1_0` to `BT_CFG2_7`; `EIM_A16` to `A24` are `BT_CFG3_0` to `BT_CFG4_0`; `EIM_WAIT`, `LBA`, `EB0`, `EB1`, `RW`, `EB2`, `EB3` are `BT_CFG4_1` to `4_7`. `BOOT_MODE1` is pulled up and `BOOT_MODE0` left to its pull-down: boot from the board's settings | service manual, MAIN 8/15, 9/15 | uboot, dts | the tree parks them as GPIO, as stock does, and names them |
| `gpio.usb_hub_strap` | bank 3 line 29: a strap "for judgment USB HUB IC", 4.7k to ground, with a test point (TP1501) | service manual, MAIN 8/15 | dts | parked; nothing reads it |

### Buses

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `uart1.baud` | 115200, 8N1 (reference divider 7, `UBIR` 0x1f7, `UBMR` 0xc34) | unit | uboot, dts, config | same |
| `ecspi*.mode`, `ecspi*.clock_hz` | not read off the unit: the stock driver gates the clock around each transfer. Mode 1; 1.5 MHz (power, panel), 2.5 MHz (mixer, jogs) | stock driver source; the panel captures | dts, emulator, tests | same |
| `ecspi5.clock_inverted_on_board` | the mixer bus's clock passes an inverter on the main board (IC1301), with a 10k pull-down on the SoC's side; the bus lands on a clock-synchronous UART of the microcontroller, which shifts the least significant bit first, and the firmware reverses each byte's bits: most significant bit first on the wire | service manual, MAIN 7/15, 13/15; the mixer's firmware ([mixer.md](../../mculink/spec/mixer.md)) | dts | the mode the tree gives is the stock driver's, which works through the inverter. The wire itself has not been looked at with an instrument (`mculink.on-unit`) |
| `mcu.side_lines` | `ERP_REQ` (bank 1 line 16) and `PNL_REQ` (bank 5 line 16): outputs of the power controller and the panel's microcontroller, held low as the deck runs, moved only in factory test modes and updates; `ERP_REQ` has a 4.7k pull-down at the SoC, `PNL_REQ` no pull. `ERP_CONT` (bank 1 line 18) and `PNL_CONT` (bank 5 line 15): inputs of the two, "high active", read only in those modes; no pull fitted. `ERP_WRITE` (bank 3 line 30): the power controller's line to the SoC, the mixer and the jogs, low as the deck runs; the controller raises it in one step of its start on certain of its inputs, together with `ERP_PNL_WRITE`, the line that sends the panel's microcontroller to its updater (which inputs is not read); 4.7k pull-down. Both chip selects have 4.7k pull-ups; the panel's is "for update from i.MX" | service manual, MAIN 1/15, 7/15, 8/15; the two firmwares ([power-controller.md](../../mculink/spec/power-controller.md), [panel.md](../../mculink/spec/panel.md)); unit: both `REQ` lines and `ERP_WRITE` low throughout | dts, emulator | the two `REQ` lines are `request-gpios`, active high, as wiring; no driver takes any of the five. Their pads pull down (`pads.pulls_from_board`) |
| `mcu.ready_lines` | `xRDY2` (bank 3 line 24), `xRDY1` (bank 4 line 24), `MIXER_xRDY` (bank 1 line 12): low once a reply is built and the transfer armed, high at the frame's last byte. The mixer's has a 4.7k pull-up; the jogs' have no pull on the main board | service manual, MAIN 1/15, 7/15, 8/15; the mixer's and the jogs' firmware | dts, emulator | `ready-gpios`, active low; the jogs' two pads pull up, so a jog in reset reads not ready (`pads.pulls_from_board`); the mixer's pad has no pull, its 4.7k doing that |
| `mcu.resets` | none is the SoC's: the power controller holds `ERP_IMX_POR` (the SoC's own `POR_B` through Q1401, and the mixer's reset) and `SUBU_RST` (the panel's and the jogs'); the mixer's microcontroller holds the USB-B hub's (`USBBHUB_xRST`) | service manual, MAIN 9/15, 11/15, 13/15; UCOM 1/3 | dts, program | nothing to describe: no line |
| `i2c1.hz`, `i2c2.hz`, `i2c3.hz` | 100,000; 100,000; 360,000. Not read off the unit (gated) | stock board file | dts | same |
| `pwm1.period_ns` | 20,000 (50 kHz): 440 counts of the 22 MHz clock | unit (`PWMPR` 0x1b6, clock source 2) | dts | 50,000 (20 kHz), for finer levels (kernel spec, The backlight) |
| `pwm1.duty` | 282 of 440 at the time, 64 %: stock's luminance setting 3 | unit (`PWMSAR` 0x11a) | dts, tests | the same duty, the default level, 1,184 of 3,300: 2,115 of 3,300 counts of the 66 MHz clock; loader B built with this tree leaves 2,115 |
| `backlight.sense` | the LED current, and the light, fall as PWM1's duty rises: the signal (`LCD_xPWM`) is the LED driver's current trim (IS31BL3555, pin APWM), full current at a duty of nothing; `BL_EN` (`gpio5_19`) is its enable (pin EN/PWM) | service manual, MAIN 2/15; the part's datasheet | dts | the tree's levels rise with the light: level n is a duty of (3,300 - n) / 3,300 (kernel spec, The backlight) |
| `backlight.stock_settings` | the duty at stock's luminance settings 5 to 0: 0, 36, 64, 83, 92 and 96 %; off is 100 % | service manual, MAIN 2/15 (the sheet's table); setting 3 also from the unit (`pwm1.duty`) | dts, program | levels 3,300, 2,116, 1,184, 559, 266 and 133 |
| `backlight.enable_pulse` | `gpio5_19` high, 2 ms, low, 50 ms, high, once at start; never lowered afterwards | stock board file ("for IS31BL3555-ZLS4 errata") | dts | differs, and the pulse is not needed: mainline's `pwm-backlight` raises the line once after the PWM and lowers it at level 0, and from off that one edge starts the LED driver, the light at the level asked (unit, by eye, 2026-12-05, at levels 89 and 248 of the 248 the tree had) |
| `touch.x_plate_ohms` | 4005 | stock board file | dts, emulator | same |
| `touch.max_rt` | 3300: a touch resistance above it is dropped | stock board file | dts, emulator | same |
| `touch.poll_period_ms` | 3 | stock board file | dts, emulator | same |
| `touch.pen_line` | `gpio4_14`, low while touched; the stock driver polls it and requests no interrupt | stock board file and driver | dts, emulator | the tree uses it as a falling-edge interrupt and as the pen-down line, which is what the kernel's driver wants |
| `touch.calibration` | pixel x = 799.3 - 0.20062 x raw X; pixel y = 0.12107 x raw Y - 12.7, raw values 12-bit. Raw X is high at the left edge (about 3984) and near 0 at the right; raw Y about 105 at the top and 4070 at the bottom. Good to about 8 pixels: five fingertip presses on one unit | unit (bench reference): the stock program's reads of its touch device while named items of the stock screen were pressed | program | the program's decoder takes these as its first constants; the kernel's driver reports the same raw values. Pressure is not visible under the stock driver and is to measure under ours |
| `touch.pressure` | not known: the stock driver gives its program a position and a touched flag, never the touch resistance | stock driver | dts, program | to measure with our kernel on the unit: the resistance of a finger and of a nail, what `ti,max-rt` = 3300 then drops, and whether a light touch chatters without the stock driver's three-poll release (`kernel.boot-on-unit`) |

### Audio

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `ssi1.format`, `ssi2.format` | I2S slave, synchronous, network mode, two words a frame, 24-bit words; both transmit and receive on. `SCR` 0x115f, `STCR` and `SRCR` 0x38d, `STCCR` 0x56100, `SRCCR` 0x40100 | unit | dts, emulator, program | the words, the frame and the clock words are the same (`STCCR`, `SRCCR` equal); one FIFO a direction where stock has two, and the receiver on only while capture runs: read on the unit, [audio](../../audio/spec/README.md#the-registers-against-stock) |
| `audmux.routes` | port 1 takes its frame and bit clocks and its data from port 3; port 2 from port 5; port 3 from port 1; port 5 from port 2. `PTCR1` 0x94800800, `PDCR1` 0x4000, `PTCR2` 0xa5000800, `PDCR2` 0x8000, `PDCR5` 0x2000 | unit | dts, emulator | same, read on the unit under this kernel ([audio](../../audio/spec/README.md#the-registers-against-stock)) |

| `audio.clocks` | one bit clock and one frame clock from the DSP's first serial port (`IMX_BCLK`, 2.8224 MHz, 64 a frame; `IMX_LRCLK`, 44.1 kHz) feed both `AUD3` and `AUD5`, and the converters. Deck 1's data leaves on `AUD3` (`I2S_DECK1_DATA`), deck 2's on `AUD5` (`I2S_DECK2_DATA`), the record output returns on `AUD5` (`I2S_REC_DATA`); `AUD3`'s receive pad is drawn "(NC)", ending at a test point | service manual, MAIN 6/15, 7/15, 15/15 | dts, emulator, program | same: the DSP's end is bit-clock and frame master on both links |

### Display

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `display.pixel_clock_hz` | 30,000,000 (210 MHz / 7) | unit (`CS2CDR` 0x001700c1, `CSCMR2` 0x02b92f06) | dts, emulator, program | same |
| `display.timing` | 800 x 480 active; 928 x 525 total; horizontal sync 48, back porch 40, front porch 40; vertical sync 3, back porch 29, front porch 13 | unit (IPU1 display interface 0: `SW_GEN0_1` 0x1cf90000, `SCR_CONF` 0x20c, repeat counts 480 and 800, offsets 32 and 88) | dts, emulator, program | same: the tree's `panel-timing` equals it |
| `display.refresh_hz` | 61.576 (30 MHz / 928 / 525), the rate measured on the panel | derived | program, emulator | same. The emulator's stand-in runs at 75 (`emulator.display`) |
| `display.lvds` | channel 0 from IPU1's interface 0, 18-bit, SPWG mapping, vertical sync active low. `GPR2` 0x201, `GPR3` 0. On the board: a clock and three data pairs on CN103, "JEIDA 24bpp data mapping, RGB 3 x 6 bit, the 2 least significant bits not used", which on three pairs is the 18-bit format JEIDA and SPWG share | unit; service manual, MAIN 1/15 | dts, emulator | same |
| `gpu.cores` | 3D at `0x00130000` (interrupt 41 in the stock numbering), 2D at `0x00134000` (42), vector at `0x02204000` (43); core clock 156 MHz | unit (Galcore's parameters) | dts, emulator | same addresses; the vector core is off in ours |
| `gpu.identity` | 3D: GC2000 revision `0x5108`. 2D: GC320 revision `0x5007`. Vector: GC355 revision `0x1215`. Feature words as xz-emu's `machine/vivante.c` declares them | unit, as the kernel's etnaviv driver reads them there; the stock driver records the same at its start, and the etnaviv project's record of the i.MX6 Quad says the same, word for word | emulator, program | the 2D stand-in reports the 2D core's words. Not read: the raw limit registers, the chip date and time, the idle and control registers (`kernel.unit-controller-registers`). The GC320's words are declared in xz-emu's `machine/vivante.c`; the archived deck project's archived `tests/e2e/emulator/cases/gfx_probe.py` declared them a second time |
| `display.stock_presentation_hz` | 30.9: the stock program presents on every second refresh | unit (the IPU sync interrupt's rate) | program | ours targets every refresh |
| `ipu.buffer_take` | a ready display buffer is taken 0.48 ms after its channel's end-of-frame interrupt, in the blanking: the ready bit cleared and the current buffer changed in one step (468 to 485 us after the flip event's time); a commit inside that time is taken in the same blanking | unit (channel 23's bits read through `/dev/mem` around flip events, 2026-12-05; kernel spec, Page flips) | emulator, program, tests | the emulator's `IPU_TAKE_NS`, 480,000 (xz-emu `1a48cc9`); the driver looks at none of it |

### Ethernet and USB

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `enet.link` | RMII, 100 Mbit, full duplex, frames to 1518 bytes. `RCR` 0x05ee0124, `TCR` 0x4, `ECR` 0xf0000102 | unit | uboot, dts, emulator | same: a fixed link |
| `enet.mdc_hz` | about 2,360,000 (`MSCR` 0x11a) | unit | uboot, dts | same |
| `enet.address` | not fused; the stock system takes it from the U-Boot environment | unit | uboot, config, program | loader B reads `ethaddr` from the `env` partition (its CRC checked) and writes it as `local-mac-address` on `&fec` in the tree it hands over (U-Boot's fdt_fixup_ethernet), so the kernel has it from its probe on every start through the loader (unit, 2026-12-06). On a kexec zlktr-services' `xs load` writes the same property in the tree it hands over, from the address the running system has; without it the driver logs Invalid MAC address and takes a random one, which stays: the supervisor sets no address, it says that the two differ ([supervisor, The identity](../../../../../zlktr-xz/docs/components/supervisor/spec/README.md#the-identity)); the one owner is the tree's address |
| `usb.otg.mode`, `usb.host1.mode` | device; host. Both ports high speed and connected. `USBMODE` 0x1a and 0x13 | unit | dts, emulator | same |
| `usb.otg.vbus` | the SoC's `USB_OTG_VBUS` pin is fed from the PMIC's 5 V (`SWBST`) through a transistor switch that the USB-B jack's own VBUS closes; `USB_H1_VBUS` is on the same 5 V directly. The hub behind the jack is reset by the mixer's microcontroller | service manual, MAIN 4/15, 11/15, 13/15 | dts | `SWBST` stays always-on for it |
| `usb.a.hub` | the hub's port 2 is the first jack, its port 1 the second; it switches each jack's 5 V and takes each over-current line itself, and the two lines also reach the SoC (`USB1_OCS` bank 4 line 30, `USB2_OCS` bank 7 line 12). Its reset (`USBAHUB_xRST`, bank 3 line 31) is active low, pulled up inside the hub. Both redrivers (IC1807, IC1806) are drawn not fitted; their resets (`USB_RE1_xRST` bank 3 line 27, `USB_RE2_xRST` bank 4 line 17) have 4.7k pull-downs | service manual, MAIN 7/15, 10/15 | dts | the hub's reset is held high by a hog; neither redriver's line is driven. unit (2026-12-05): a stick in jack 1 enumerated at high speed, mounted and read with the first redriver's reset held low, so it is not fitted, as drawn |
| `enet.ref_clk_pad` | the SoC's `ENET_REF_CLK` pad is open; the 50 MHz leaves on `GPIO_16` through 22 ohm. The switch's interrupt is `ENET_ETHER_INT`, bank 2 line 13 | service manual, MAIN 6/15, 7/15, 12/15 | dts | same; the interrupt is not used |
| `sd3.header` | USDHC3's six lines, card detect and write protect end at CN1301, a 10-pin debug header, not fitted; no socket | service manual, MAIN 7/15 | dts | disabled |

### Power

These rows are from the schematic, read by the kernel position on 2026-12-05.

| Name | Value | Source | Consumers | Ours |
|---|---|---|---|---|
| `pmic.supply` | the PMIC (PF0100, the `F0` programming) runs from `V+4R2D`, made from the switched 12 V: no supply with the power switch off. No coin cell | service manual, MAIN 3/15 | dts, program | same: nothing is kept across the switch |
| `pmic.control` | `PWRON` from the SoC's `PMIC_ON_REQ` (100 ohm, 10k to `V+3R0VSNVS`); `STANDBY` from `PMIC_STBY_REQ`; `RESETBMCU` to the SoC's `POR_B`; `INTB` is `PMIC_xINT`, bank 7 line 13 | service manual, MAIN 3/15, 6/15, 9/15 | dts | the interrupt is the tree's |
| `pmic.rails` | `SW1A/B` `V+1R375CORE`: `VDDARM_IN`. `SW1C` `V+1R375SOC`: `VDDSOC_IN`. `SW2` `V+3R3D`: the board's 3.3 V. `SW3A/B` `V+1R5DDR`: the memory and its pads. `SWBST` `V+5_USBVBUS`: the SoC's two VBUS pins (`usb.otg.vbus`). `VSNVS` `V+3R0VSNVS`: `VDD_SNVS_IN`. `VREFDDR` `V+0R75MVREF`. `VGEN5` `V+2R8VHIGH`: `VDDHIGH_IN` | service manual, MAIN 3/15, 4/15, 11/15 | dts | `regulator-always-on`, each: nothing in the tree claims them (the SoC's own regulators are not given them as `vin-supply`) |
| `pmic.rails_unused` | `SW4`: no inductor, the feedback pin open. `VGEN1` to `VGEN4`: a test point each, the output capacitor not fitted. `VGEN6` (`V+3R3_STBY`): a test point | service manual, MAIN 3/15; the names appear on no other sheet | dts | not always-on: Linux switches the five LDOs off after start; `SW4` stays as programmed (the driver has no off switch for a buck here). On the emulator the case `pmic.unused-off` holds it. On the unit, 2026-12-05, key `c011bf6b`: by kexec the five were off when read at 89 s after start, and through the loader by a warm restart off again when read at 53 s; the links, sound, the network, the USB-A hub and the flash volumes unchanged ([emu-cases](emu-cases.md#on-key-c011bf6b)) |
| `pmic.settings` | under stock: SW1AB and SW1C 1.25 V at the reading (moved with the CPU's speed), SW2 3.3 V, SW3 1.5 V, SW4 3.15 V, SWBST 5.0 V, VSNVS 3.0 V, VGEN1 and 2 1.5 V, VGEN3 2.5 V, VGEN4 1.8 V, VGEN5 3.0 V (the net is named for 2.8 V), VGEN6 3.3 V; every rail enabled | unit, the archived deck project's reading of 2026-11-16 (hardware) | dts | the voltages are left as found; the core rails stay at 1.375 V |
| `soc.reset_pins` | `POR_B`: the PMIC's `RESETBMCU` and, through Q1401, the power controller's `ERP_IMX_POR`. `ONOFF`: a test point. The watchdog's output pad (`SD1_DAT3`, `IMX_xWDOG`): a test point. `TAMPER`: 10k to `V+3R0VSNVS`. 24 MHz and 32.768 kHz crystals | service manual, MAIN 7/15, 9/15 | dts, config | a restart is the SoC's own warm reset; nothing on the board follows the watchdog |
| `auth.reset` | the authentication IC (IC1101) is on I2C2; its reset, `AUTH_xRST` on bank 1 line 2, is active low with 10k to ground at the chip. Its address is not read | service manual, MAIN 6/15 | dts | left alone: the chip stays in reset. Stock drives the line low |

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
| `nand.partitions` | the stock table, 17 entries | unit (boot and storage) | uboot, dts | same; writable, as on the stock kernel |
| `boot.machine_number` | 3980 | stock source | uboot | ours boots with an appended tree, not a machine number (`kernel.boot-image`) |
| `boot.load_address` | 0x10800000; the kernel image's own load and entry 0x10008000 | unit (environment), capture | uboot, tests | same |
| `boot.cmdline.stock` | `console=ttymxc0,115200 fec_mac=<address> mtdparts=gpmi-nand:<table> consoleblank=0 ti_tsc=1 jtag=on isolcpus=3` | unit | uboot, config | ours needs, besides the console: `isolcpus=3`, `nohz_full=3`, `irqaffinity=0-1` (`kernel.cmdline`), and the UBI reserve it settles on (`kernel.ubi-reserve`) |
| `boot.rom` | the unit's boot ROM, 23 of its 24 pages readable | unit, kept outside the tree | emulator | not ours to change |

## How they were read

Done on with the stock firmware 1.25 running, read-only throughout: 1058
registers in 30 blocks, the non-secret fuse words, and the boot ROM. What they say, value by
value, is in this file. The tools below are the archived deck project's, in its `unit_capture/registers/` as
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
