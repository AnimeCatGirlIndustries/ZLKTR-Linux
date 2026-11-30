# mculink

The links to the deck's five microcontrollers: a kernel driver that gives the program one device
node per microcontroller (`/dev/mcu-<label>`) and moves its frames over SPI, paced by its ready or
request line. Zig for the logic, C for the kernel calls. The node's record format is the
interface the deck's program reads (its project, zlktr-xz, links here from its links spec).

| | |
|---|---|
| Code | `drivers/misc/mculink/` (built in: `CONFIG_XZ_MCULINK`) |
| Spec | [spec/README.md](spec/README.md) |
| Notes | [notes/](notes/) |
| Tasks and state | [status.toml](status.toml) |
