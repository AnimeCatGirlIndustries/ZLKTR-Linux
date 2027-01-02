# audio

The deck's sound card: two serial links from the SoC to the D810 mixer DSP, which mixes and
drives every output. The kernel's part is the SSIs, the audio mux, SDMA and the DSP's codec
driver; what a program is given is one ALSA card with a PCM device a link. The deck's program
(its project, zlktr-xz) writes those devices directly, so the card's contract in the spec is the
interface it compiles against.

| | |
|---|---|
| Code | `sound/soc/codecs/d810.c` (built in: `CONFIG_SND_SOC_D810`); the `sound`, `audio-codec`, `&audmux`, `&ssi1`, `&ssi2` and `&sdma` nodes of `arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts` |
| Spec | [spec/README.md](spec/README.md); the path from the links to the sockets, [spec/outputs.md](spec/outputs.md) |
| Notes | [notes/](notes/): why the stopped-clock signal is what it is, as agreed with the archived deck project's Audio/Deck; what a model of the SSIs, the audio mux and SDMA must do, for the emulator project |
| Tasks and state | [status.toml](status.toml) |
