# SPDX-License-Identifier: GPL-2.0-only
"""The emulator harness's own parts that need no machine: the frame check, the test root's
archive, the NAND page layout, the case table."""
import gzip
import io
import json
import re
import struct
import sys
import threading
import time
import types
import zlib

import pytest
from xzemu import cli, guest, nand, stick, tree
from xzemu.cases import CASES
from xzemu.cases.links import burst_frame, content, counter_of, crc16_x25, distinct, panel_echo, sequence_frame, stamp


def test_check_matches_the_replies_the_emulator_documents():
    # xz-emu's interface document: the power controller's reply, switch on and off
    on = bytes.fromhex("0000000000000000000000000000000000000000000000000000000100000000c6340000")
    off = bytes.fromhex("0000000000000000000000000000000000000000000000000000000000000000cd700000")
    assert stamp(on[:32] + bytes(4)) == on
    assert stamp(off[:32] + bytes(4)) == off
    assert crc16_x25(b"123456789") == 0x906E  # the X-25 check value


def test_panel_echo_is_the_reply_the_spec_gives_for_stocks_frame():
    # xz/docs/mculink/spec/panel.md, "as stock runs"
    frame = stamp(b"\xa5" * 12 + bytes(8))
    assert frame.hex() == "a5" * 12 + "00000000" + "b04a0000"
    assert panel_echo(frame).hex() == "a5" * 12 + "01000000" + "acf10000"


def test_distinct_cuts_what_a_socket_heard_into_whole_frames():
    def number(t):
        return t[0] << 8 | t[1]

    def frame(n):
        return stamp(sequence_frame(8, n))
    heard = bytes(16) + frame(0) + frame(1) * 3 + frame(2)
    assert distinct("panel", heard, 8, frame(0), frame, number) == (True, [0, 1, 2])
    assert distinct("panel", heard[:-3], 8, frame(0), frame, number)[0] is False
    assert distinct("panel", b"\x01" + heard, 8, frame(0), frame, number)[0] is False
    assert distinct("panel", heard + bytes(8), 8, frame(0), frame, number) == (False, [0, 1, 2])
    assert distinct("panel", bytes(16), 8, frame(0), frame, number) == (False, [])
    # a frame whose check fails is not a written frame
    bad = bytearray(frame(2))
    bad[-4] ^= 1
    assert distinct("panel", bytes(16) + frame(0) + bytes(bad), 8, frame(0), frame, number) == (False, [0])


def test_content_is_a_written_frame_without_the_drivers_counter_and_check():
    frame = bytearray(range(96))
    frame[8:10] = b"\x12\x34"
    assert counter_of("mixer", bytes(frame)) == 0x1234
    seen = content("mixer", bytes(frame))
    assert seen[8:10] == b"\0\0" and seen[92:] == bytes(4) and seen[:8] == bytes(range(8)) and seen[10:92] == bytes(range(10, 92))
    # the panel's frame has no counter: only its check is the driver's
    assert content("panel", bytes(range(20)))[:16] == bytes(range(16))
    # a burst's frame: its number first, bytes 0 and 1 (a microcontroller's requests) zero
    assert burst_frame(148, 7)[144:147] == b"\xff\xff\xff" and burst_frame(148, 7)[:4] == bytes([0, 0, 0, 7])


def test_the_emulator_is_the_stores_tag_or_what_xz_emu_names(tmp_path, monkeypatch):
    monkeypatch.delenv("ZLKTR_EMU_DIR", raising=False)
    monkeypatch.setattr(cli, "EMU_STORE", tmp_path)
    with pytest.raises(SystemExit) as refusal:
        cli.emulator()
    assert cli.EMU_TAG in str(refusal.value) and "not in the emulator's store" in str(refusal.value)
    home = tmp_path / cli.EMU_TAG
    (home / ".venv" / "bin").mkdir(parents=True)
    (home / ".venv" / "bin" / "zlktr-emu").write_text("")
    (home / "manifest.json").write_text('{"tag": "v0", "commit": "0000000"}')
    with pytest.raises(SystemExit) as refusal:
        cli.emulator()
    assert "says it is v0" in str(refusal.value)
    (home / "manifest.json").write_text(json.dumps({"tag": cli.EMU_TAG, "commit": cli.EMU_COMMIT + "0123456789"}))
    path, said = cli.emulator()
    assert path == home / ".venv" / "bin" / "zlktr-emu" and cli.EMU_TAG in said and cli.EMU_COMMIT in said
    # a checkout or worktree named in ZLKTR_EMU_DIR goes before the store, and is said
    (tmp_path / "tree" / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / "tree" / ".venv" / "bin" / "zlktr-emu").write_text("")
    monkeypatch.setenv("ZLKTR_EMU_DIR", str(tmp_path / "tree"))
    path, said = cli.emulator()
    assert path == tmp_path / "tree" / ".venv" / "bin" / "zlktr-emu" and "ZLKTR_EMU_DIR" in said
    monkeypatch.setenv("ZLKTR_EMU_DIR", str(tmp_path / "nowhere"))
    with pytest.raises(SystemExit):
        cli.emulator()


def test_the_emulator_has_no_store_of_the_checkouts_own(monkeypatch):
    monkeypatch.delenv("ZLKTR_EMU_DIR", raising=False)
    monkeypatch.delenv("ZLKTR_BUILD_DIR", raising=False)
    monkeypatch.setattr(cli, "EMU_STORE", None)
    with pytest.raises(SystemExit) as refusal:
        cli.emulator()
    assert "xzemu:" in str(refusal.value) and "zlktr.build" in str(refusal.value)


def test_cpio_entries_are_newc_and_aligned():
    c = guest.Cpio()
    c.dir("bin")
    c.file("bin/x", b"abc")
    c.char("dev/console", 5, 1)
    data = c.bytes()
    assert data.startswith(b"070701") and len(data) % 4 == 0
    names = []
    at = 0
    while True:
        head = data[at:at + 110]
        size, namesize = int(head[54:62], 16), int(head[94:102], 16)
        name = data[at + 110:at + 110 + namesize - 1].decode()
        names.append(name)
        at += 110 + namesize
        at += -at % 4
        at += size + (-size % 4)
        if name == "TRAILER!!!":
            break
    assert names == ["bin", "bin/x", "dev/console", "TRAILER!!!"]
    assert gzip.decompress(gzip.compress(data, mtime=0)) == data
    assert io.BytesIO(data).read(6) == b"070701"


def test_page_layout_places_every_data_byte_once():
    positions = [nand.data_position(i) for i in range(nand.PAGE)]
    assert len(set(positions)) == nand.PAGE
    physical = bytearray(b"\xff" * nand.RAW)
    data = bytes(i & 0xFF for i in range(nand.PAGE))
    for i, p in enumerate(positions):
        physical[p] = data[i]
    assert nand.data_of(bytes(physical)) == data
    assert nand.driver_view(bytes(physical))[:nand.PAGE] == data


def test_cases_are_named_once_with_their_property():
    assert CASES and all(c.doc for c in CASES.values())
    assert cli.chosen(["link"]) == [n for n in CASES if n.startswith("link.")]
    with pytest.raises(SystemExit):
        cli.chosen(["no.such.case"])


def test_every_machine_is_counted_and_starts_at_once(tmp_path, monkeypatch, capsys):
    from xzemu import machine

    class Started(Exception):
        pass

    class Recorded(machine.Machine):
        def start(self):
            raise Started(self.argv())

        def stop(self):
            pass

    monkeypatch.setattr(cli, "Machine", Recorded)
    monkeypatch.setattr(cli, "CACHE", tmp_path / "cache")  # the run's directory is made under it
    monkeypatch.setattr(cli.store, "require", lambda key, variant: (tmp_path / key, {"source": {"commit": "c0ffee"}}))
    monkeypatch.setattr(cli.source, "hold", lambda commit, repo: None)
    monkeypatch.setattr(cli, "emulator", lambda: (tmp_path / "zlktr-emu", "a stand-in emulator"))
    monkeypatch.setattr(cli.guest, "initramfs", lambda cache: (tmp_path / "root.cpio.gz", "a stand-in root"))
    monkeypatch.setattr(cli.nand, "make", lambda image: None)

    def started(*options):
        with pytest.raises(Started) as at:
            cli.main(["key", "machine.round", *options])
        return at.value.args[0]

    assert started()[-1] == "--counted"
    # no option names a clock or a place in a queue
    for option in ("--host-clock", "--counted", "--wait"):
        with pytest.raises(SystemExit) as refused:
            cli.main([option, "--list"])
        assert refused.value.code == 2
    capsys.readouterr()


def test_a_transfer_is_found_by_its_place_in_the_stream_not_by_where_a_forgetting_landed(tmp_path):
    from xzemu.machine import Machine
    m = Machine(tmp_path / "a", *[tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")])
    m.heard["mixer"], m.dropped["mixer"] = bytearray(), 0
    frames = [bytes([n]) * 4 for n in range(1, 6)]
    # a forgetting lands two bytes into the second transfer
    m.heard["mixer"] += frames[0] + frames[1][:2]
    m.forget("mixer")
    m.heard["mixer"] += frames[1][2:] + frames[2] + frames[3] + frames[4]
    before, found = m.find_transfer("mixer", 4, lambda t: t == frames[3], timeout=0)
    # the cut transfer's tail is no transfer; what came before the one found is whole transfers
    assert (before, found) == (frames[2], frames[3])
    assert m.find_transfer("mixer", 4, lambda t: t == frames[4], timeout=0) == (b"", frames[4])
    # the cut transfer's tail still on its way when the search begins
    m.heard["mixer"] += frames[0][:3]
    m.forget("mixer")
    late = threading.Timer(0.05, lambda: (m.hearing.acquire(), m.heard["mixer"].extend(frames[0][3:] + frames[1] + frames[2]),
                                           m.hearing.notify_all(), m.hearing.release()))
    late.start()
    assert m.find_transfer("mixer", 4, lambda t: t == frames[2], timeout=2) == (frames[1], frames[2])
    late.join()
    # whole transfers only, from the first whole one kept
    m.heard["mixer"] += frames[3][:1]
    m.forget("mixer")
    m.heard["mixer"] += frames[3][1:] + frames[4] + frames[0] + frames[1][:2]
    assert m.recv_transfers("mixer", 4, 5, timeout=0) == frames[4] + frames[0]


def test_a_wait_for_the_guests_uptime_is_hung_only_when_the_uptime_stands(tmp_path, monkeypatch):
    from xzemu import machine
    files = [tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")]
    now = [0.0]
    monkeypatch.setattr(machine.time, "time", lambda: now[0])
    monkeypatch.setattr(machine.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))

    # a guest far slower than the host: 36 s of uptime take ten times HUNG_S of the host's, and come
    slow = machine.Machine(tmp_path / "a", *files)
    slow.sh = lambda cmd, timeout=60: (0, str(int(now[0] * 36 / (10 * machine.HUNG_S))))
    assert slow.wait_uptime(36) == 36
    assert now[0] >= 10 * machine.HUNG_S

    # a guest whose uptime stands, and one that stops answering: neither waits past HUNG_S
    for answer, said in (((0, "7"), "stood at 7 s"), ((255, ""), "did not answer")):
        now[0] = 0.0
        stuck = machine.Machine(tmp_path / "b", *files)
        stuck.sh = lambda cmd, timeout=60, answer=answer: answer
        with pytest.raises(RuntimeError, match=said + ".*hung"):
            stuck.wait_uptime(36)
        assert now[0] <= machine.HUNG_S + 61


def test_a_cases_delay_is_the_machines_time_not_the_hosts(tmp_path, monkeypatch):
    from xzemu import machine
    files = [tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")]
    now = [0.0]
    monkeypatch.setattr(machine.time, "time", lambda: now[0])
    monkeypatch.setattr(machine.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))

    # a machine whose clock runs a hundredth of the host's: half a second of it is waited out
    m = machine.Machine(tmp_path / "a", *files)
    m.status = lambda: "running"
    m.mark = lambda: now[0] / 100
    m.clock = lambda: now[0] / 100
    m.passes(0.5)
    assert 50 <= now[0] < 51

    # a stopped machine has no time of its own to wait for: the host's
    now[0] = 0.0
    m.status = lambda: "paused"
    m.passes(0.5)
    assert now[0] == 0.5
    m.status = lambda: "running"

    # a machine whose clock stands is hung, by the host's bound
    now[0] = 0.0
    m.mark = m.clock = lambda: 7.0
    with pytest.raises(RuntimeError, match="stood.*hung"):
        m.passes(0.5)
    assert now[0] <= machine.HUNG_S + 1


def test_a_guest_commands_limit_is_the_machines_time_while_its_clock_moves(tmp_path, monkeypatch):
    from xzemu import machine
    files = [tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")]
    now = [0.0]
    monkeypatch.setattr(machine.time, "time", lambda: now[0])

    def ended_at(m, limit, step=0.5):
        now[0] = 0.0
        over = m.limit(limit)
        while not over():
            now[0] += step
        return now[0]

    m = machine.Machine(tmp_path / "a", *files)
    m.qmp = object()
    m.status = lambda: "running"
    # a machine at a tenth of the host's rate: 40 s of its clock are 400 of the host's
    m.clock = lambda: now[0] / 10
    assert 400 <= ended_at(m, 40) <= 401
    # at the host's rate, the host's seconds
    m.clock = lambda: now[0]
    assert 40 <= ended_at(m, 40) <= 41
    # a clock that stands: hung, HUNG_S of the host's after the limit was made
    m.clock = lambda: 7.0
    assert machine.HUNG_S <= ended_at(m, 40) <= machine.HUNG_S + 1
    # a stopped machine, one with no monitor and one whose monitor has closed: the host's seconds
    m.clock = lambda: now[0] / 10
    m.status = lambda: "paused"
    assert 40 <= ended_at(m, 40) <= 41
    m.qmp = None
    assert 40 <= ended_at(m, 40) <= 41
    m.qmp = object()

    def closed():
        raise EOFError("the monitor closed")
    m.status = closed
    assert 40 <= ended_at(m, 40) <= 41


def test_a_guest_command_ends_with_its_status_its_limit_or_its_agents_silence(tmp_path):
    import socket
    import time

    from xzemu import machine
    files = [tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")]
    server = socket.create_server(("127.0.0.1", 0))

    def agent(script):
        def serve():
            conn, _ = server.accept()
            with conn:
                conn.recv(4096)
                for wait, data in script:
                    time.sleep(wait)
                    if data:
                        conn.sendall(data)
        threading.Thread(target=serve, daemon=True).start()

    m = machine.Machine(tmp_path / "a", *files)
    m.port = server.getsockname()[1]
    # an answer in pieces with silences longer than the socket's own wait: the status and the text
    agent([(0.7, b"one\n"), (0.7, b"two\n\x00XZT:3\n")])
    assert m.sh("anything", timeout=5) == (3, "one\ntwo")
    # no end within the limit, no monitor: 255 and what came, after the host's seconds
    agent([(0.1, b"part"), (3, b"")])
    began = time.time()
    assert m.sh("anything", timeout=1) == (255, "part")
    assert 1 <= time.time() - began < 4  # not the machine's four seconds, on a host that may be loaded
    # the same on a machine whose clock runs at a quarter of the host's: its seconds
    began = time.time()
    m.qmp = object()
    m.status = lambda: "running"
    m.clock = lambda: (time.time() - began) / 4
    agent([(2.5, b"late\n\x00XZT:0\n")])
    assert m.sh("anything", timeout=1) == (0, "late")
    # never fewer of the host's seconds than `host`, whatever the machine's clock
    agent([(3, b"")])
    began = time.time()
    assert m.sh("anything", timeout=0.1, host=1) == (255, "")
    assert 1 <= time.time() - began < 4  # not the machine's four seconds, on a host that may be loaded
    # the agent closing without an end, and nothing listening: 255 at once
    agent([(0, b"")])
    assert m.sh("anything", timeout=30) == (255, "")
    server.close()
    assert m.sh("anything", timeout=30) == (255, "")


def test_a_change_runs_the_cases_of_its_files_and_every_case_where_no_row_names_them():
    from xzemu import changed
    group = lambda name: name.split(".")[0]  # noqa: E731
    # what every driver's change runs is told apart from what its row chose
    groups = lambda *files: {group(n) for n in changed.cases(files)[0] if n not in changed.EVERY_DRIVER}  # noqa: E731
    every = {group(n) for n in CASES}
    assert groups("drivers/misc/mculink/mculink.c") == {"link", "power", "probing", "drivers"}
    for file in ("drivers/misc/mculink/dev.c", "sound/soc/codecs/d810.c", "drivers/nvmem/imx-ocotp.c"):
        names, why = changed.cases([file, file])
        assert set(changed.EVERY_DRIVER) <= set(names), file
        assert [line for line in why if "beside" in line] == [f"beside every driver's change: {' '.join(changed.EVERY_DRIVER)}"]
    assert not any("beside" in line for line in changed.cases(["AGENTS.md", "arch/a"])[1])
    # the kernel files this fork changes, one of each kind: what is chosen for them is a decision
    for file, wanted in {
            "drivers/gpu/drm/etnaviv/etnaviv_sched.c": {"display", "backlight", "pd"}, "drivers/gpu/drm/imx/ipuv3/ipuv3-crtc.c": {"display", "backlight", "pd"},
            "drivers/dma/imx-sdma.c": {"sound", "link", "nand"}, "drivers/spi/spi-imx.c": {"link", "power"},
            "drivers/power/reset/reboot-mode.c": {"wdt", "panic", "power", "ramoops"}, "drivers/usb/core/hub.c": {"usb", "kexec"},
            "drivers/video/backlight/pwm_bl.c": {"backlight"}, "sound/soc/codecs/d810.c": {"sound", "usb"},
            "drivers/gpio/gpiolib.c": {"pads", "gpio", "link", "leds", "backlight", "touch", "power"},
            "drivers/pinctrl/core.c": {"pads", "gpio", "link", "leds", "backlight", "touch", "power"},
            "drivers/watchdog/imx2_wdt.c": {"wdt", "panic", "power", "ramoops"}}.items():
        assert groups(file) == wanted, file
    assert "power.switch-key" in changed.cases(["drivers/input/evdev.c"])[0] and "power.mute-warm" in changed.cases(["drivers/watchdog/imx2_wdt.c"])[0]
    # what the cases cannot show is said beside what they are run for
    for file in ("drivers/power/reset/syscon-poweroff.c", "drivers/power/reset/reboot-mode.c", "drivers/power/reset/syscon-reboot-mode.c"):
        assert any(line.startswith(f"{file}: NOT COVERED by any case: ") for line in changed.cases([file])[1]), file
    assert not any("NOT COVERED" in line for line in changed.cases(["drivers/spi/spi-imx.c"])[1])
    # a name in a row that no case has would choose nothing in silence
    for prefix, row in changed.ROWS + (("every driver", changed.EVERY_DRIVER),):
        for name in row:
            assert any(n == name or n.startswith(name + ".") for n in CASES), (prefix, name)
    # two rows joined, in the order the cases run
    assert groups("drivers/mtd/nand/raw/a.c", "sound/soc/fsl/b.c") == {"nand", "sound", "usb"}
    names, _ = changed.cases(["sound/soc/fsl/b.c", "drivers/mtd/nand/raw/a.c"])
    assert names == [n for n in CASES if group(n) in ("nand", "sound") or n in ("usb.midi-host", *changed.EVERY_DRIVER)]
    # the longest prefix counts
    assert changed.cases(["xz/tests/emu/xzemu/machine.py"])[0] == list(CASES) and groups("xz/tests/test_store.py") == set()
    # nothing for a machine: host tests have these
    assert changed.cases(["xz/docs/kernel/README.md", "xz/src/xzk/store.py", "AGENTS.md", "xz/tests/test_store.py"])[0] == []
    # no row: every case, and the file that asked for it named
    for file in ("arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts", "arch/arm/configs/xz.config", "kernel/irq/manage.c",
                 "xz/tests/emu/xzemu/machine.py", "xz/tests/emu/guest/xzt.zig", "xz/build.sh", "a-new-page.txt"):
        names, why = changed.cases(["sound/soc/fsl/b.c", file])
        assert names == list(CASES), file
        assert any(file in line and "every case" in line for line in why), why
    # a file of cases: its own, and those of the files that use its helpers
    assert groups("xz/tests/emu/xzemu/cases/resets.py") == {"wdt", "panic", "power", "nand", "ramoops", "net", "sound", "kexec"}
    links, _ = changed.cases(["xz/tests/emu/xzemu/cases/links.py"])
    assert {n for n in CASES if CASES[n].fn.__module__.endswith((".links", ".power", ".resets"))} <= set(links)
    # one that takes a helper inside its own function too
    assert "link.spidev" in changed.cases(["xz/tests/emu/xzemu/cases/power.py"])[0]
    assert "power.mute-warm" in changed.cases(["xz/tests/emu/xzemu/cases/resets.py"])[0]
    assert changed.cases(["xz/tests/emu/xzemu/cases/__init__.py"])[0] == list(CASES)
    # a new group is named by a row, or said to be the whole set's alone
    named = {group(g) for _, row in changed.ROWS for g in row} | {group(n) for n in changed.EVERY_DRIVER}
    assert named | set(changed.WHOLE_SET_ONLY) == every and not named & set(changed.WHOLE_SET_ONLY)


def test_the_files_changed_are_the_branchs_and_the_working_trees(tmp_path):
    import subprocess

    from xzemu import changed

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(name):
        (tmp_path / name).write_text(name)
        git("add", name)
        git("commit", "-qm", name)

    git("init", "-qb", "main")
    commit("base")
    git("switch", "-qc", "topic")
    commit("ours")
    git("switch", "-q", "main")
    commit("theirs")
    git("switch", "-q", "topic")
    git("mv", "base", "moved")
    (tmp_path / "untracked").write_text("")
    # not what the base gained since; a move is both its names
    assert changed.files(tmp_path, "main") == ["base", "moved", "ours", "untracked"]
    # an edit that is not staged
    git("commit", "-qm", "the move")
    (tmp_path / "moved").write_text("edited")
    commit("second")
    (tmp_path / "second").write_text("edited")
    assert changed.files(tmp_path, "main") == ["base", "moved", "ours", "second", "untracked"]
    # taken back in the working tree, and still in the commit a kernel is built from
    (tmp_path / "ours").unlink()
    assert "ours" in changed.files(tmp_path, "main")
    with pytest.raises(ValueError, match="no-such"):
        changed.files(tmp_path, "no-such")


def test_the_case_that_waits_for_the_guests_uptime_runs_last_on_the_shared_boot():
    names = list(CASES)
    ends = min(names.index(n) for n in names if CASES[n].fn.__module__.endswith(".resets"))
    assert names[ends - 1] == "pmic.unused-off"


def test_a_run_says_what_each_case_and_the_whole_cost(tmp_path, monkeypatch, capsys):
    from xzemu import cases

    now = [1000.0]
    monkeypatch.setattr(cli.time, "time", lambda: now[0])

    class Standing:
        def __init__(self, *files, **options):
            self.proc, self.port = type("P", (), {"pid": 1}), 22

        def start(self):
            now[0] += 181

        def wait_agent(self):
            now[0] += 20
            return True

        def alive(self):
            return True

        def sh(self, cmd, timeout=60):
            return 0, ""

        def stop(self):
            pass

    def takes(seconds, ok):
        def fn(ctx):
            now[0] += seconds
            return ok, "read"
        return fn

    monkeypatch.setattr(cli, "Machine", Standing)
    monkeypatch.setattr(cli, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(cli, "built_from", lambda run: "a stand-in")
    monkeypatch.setattr(cli.Context, "booted", lambda self: None)
    monkeypatch.setattr(cli.store, "require", lambda key, variant: (tmp_path / key, {"source": {"commit": "c0ffee"}}))
    monkeypatch.setattr(cli.source, "hold", lambda commit, repo: None)
    monkeypatch.setattr(cli, "emulator", lambda: (tmp_path / "zlktr-emu", "a stand-in emulator"))
    monkeypatch.setattr(cli.guest, "initramfs", lambda cache: (tmp_path / "root.cpio.gz", "a stand-in root"))
    monkeypatch.setattr(cli.nand, "make", lambda image: None)
    table = {"a.quick": cases.Case("a.quick", "utility", "a", takes(3.2, True)), "a.slow": cases.Case("a.slow", "utility", "a", takes(41, False))}
    monkeypatch.setattr(cli, "CASES", table)
    monkeypatch.setattr(cli, "not_of", lambda record, repo: None)
    assert cli.main(["key"]) == 1
    said = capsys.readouterr().out.splitlines()
    assert "PASS a.quick: read [3 s]" in said and "FAIL a.slow: read [41 s]" in said
    assert said[-1].endswith("; 245 s")  # the whole set: nothing left to name
    monkeypatch.setattr(cli.changed, "files", lambda repo, base: ["xz/docs/a.md", "drivers/x.c"])
    monkeypatch.setattr(cli.changed, "cases", lambda listed: (["a.quick"], ["drivers/x.c: a.quick (a row)"]))
    assert cli.main(["key", "--changed", "main"]) == 0
    said = capsys.readouterr().out
    assert "drivers/x.c: a.quick (a row)" in said and "a targeted run, 1 of 2 cases: a(1 of 2)" in said
    assert said.splitlines()[-1] == "xzemu: NOT the whole set: 1 cases were not run: a(1 of 2)"
    # beside the named ones
    assert cli.main(["key", "a.slow", "--changed", "main"]) == 1
    said = capsys.readouterr().out
    assert "PASS a.quick" in said and "FAIL a.slow" in said
    # a kernel that is not this tree's is not run for its change
    monkeypatch.setattr(cli, "not_of", lambda record, repo: "its kernel is another")
    with pytest.raises(SystemExit, match="another"):
        cli.main(["key", "--changed", "main"])
    assert "PASS" not in capsys.readouterr().out
    monkeypatch.undo()
    # a change that needs no machine starts none
    monkeypatch.setattr(cli.store, "require", None)
    monkeypatch.setattr(cli.changed, "files", lambda repo, base: ["xz/docs/a.md"])
    monkeypatch.setattr(cli, "Machine", None)
    assert cli.main(["key", "--changed", "main"]) == 0
    assert "no case" in capsys.readouterr().out
    # nothing changed is a BASE that is not the one meant
    monkeypatch.setattr(cli.changed, "files", lambda repo, base: [])
    with pytest.raises(SystemExit, match="nothing has changed since main"):
        cli.main(["key", "--changed", "main"])


def test_a_run_says_why_a_machine_did_not_start_or_was_lost(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    starts = []

    class Lost:
        def __init__(self, *files):
            self.proc, self.port, self.silence = SimpleNamespace(pid=1), 22, ""

        def start(self):
            pass

        def wait_agent(self):
            up = starts.pop(0)
            self.silence = "" if up else "the kernel panicked"
            return up
        reboot = wait_agent

        def alive(self):
            return True

        def sh(self, cmd, timeout=60):
            return 255, ""

        def stop(self):
            pass
    monkeypatch.setattr(cli, "Machine", Lost)
    monkeypatch.setattr(cli, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(cli, "built_from", lambda run: "a stand-in")
    monkeypatch.setattr(cli.nand, "make", lambda image: None)
    monkeypatch.setattr(cli, "run_case", lambda name, ctx: cli.report(name, True, "read", 0))
    ctx = SimpleNamespace(variants={"utility": tmp_path}, emu=tmp_path, initrd=tmp_path, booted=lambda: None)
    for starts[:], said in (([False], "FAIL a: the utility machine did not start: the kernel panicked"),
                            ([True, False], "FAIL b: not run: the machine was lost by a case before it: the kernel panicked")):
        results = cli.run_boot("utility", ["a", "b"], ctx)
        assert len(results) == 2 and said in capsys.readouterr().out
    # its process gone in a case, after a start that failed for another reason in an earlier one
    starts[:] = [True]
    monkeypatch.setattr(Lost, "alive", lambda m: False)
    monkeypatch.setattr(Lost, "stderr_text", lambda m: "killed", raising=False)

    def left_silent(name, ctx):
        ctx.machine.silence = "the agent did not answer"
        return cli.report(name, True, "read", 0)
    monkeypatch.setattr(cli, "run_case", left_silent)
    cli.run_boot("utility", ["a", "b"], ctx)
    assert "a case before it: its process ended: killed" in capsys.readouterr().out


def test_a_key_is_a_trees_when_its_inputs_are(tmp_path):
    import subprocess

    from xzk import store

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout

    git("init", "-q")
    for name in ("driver.c", "AGENTS.md"):
        (tmp_path / name).write_text("one")
    git("add", ".")
    git("commit", "-qm", "one")
    record = {"source": {"inputs": store.inputs(git("ls-tree", "-r", "--full-tree", "HEAD"))}}
    assert cli.not_of(record, tmp_path) is None
    (tmp_path / "AGENTS.md").write_text("two")  # no input of a build
    assert cli.not_of(record, tmp_path) is None
    (tmp_path / "new.c").write_text("")  # not known to git yet
    assert "new.c" in cli.not_of(record, tmp_path)
    (tmp_path / "new.c").unlink()
    (tmp_path / "driver.c").write_text("two")
    assert "driver.c" in cli.not_of(record, tmp_path)
    git("commit", "-qam", "two")
    assert "xzk build" in cli.not_of(record, tmp_path)


def test_every_file_our_tree_changes_is_placed(monkeypatch, capsys):
    import io
    import subprocess

    from xzemu import changed
    # this repository's own part; the kernel files we change are asked of GitHub in CI
    ours = subprocess.run(["git", "ls-files", "--full-name", "."], cwd=cli.REPO / "xz", check=True, capture_output=True, text=True).stdout.split("\n")
    assert changed.unplaced([f for f in ours if f]) == []
    monkeypatch.setattr("sys.stdin", io.StringIO("drivers/spi/spi-imx.c\ndrivers/new/thing.c\n"))
    assert changed.main() == 1
    assert "drivers/new/thing.c: name the cases it needs" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO("drivers/spi/spi-imx.c\n"))
    assert changed.main() == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert changed.main() == 1  # a list that could not be read is no pass


def test_the_pmics_rails_are_read_from_its_registers_by_the_data_sheets_bits():
    from xzemu.cases.build import pf0100_on
    # VGEN5 on; VGEN1 with only its standby bit, VGEN2 absent as a register that could not be read is
    listing = "66: 08\n6a: 10\n6b: 06\n6c: 20\n6d: XX\n6e: 00\n6f: 00\n70: 1a\n71: 0f\n"
    assert pf0100_on(listing) == {"swbst": True, "vrefddr": True, "vgen1": False, "vgen3": False, "vgen4": False, "vgen5": True, "vgen6": False}
    # the boost's mode is bits 3:2, not the bits the driver turns
    assert [pf0100_on(f"66: {value}\n")["swbst"] for value in ("40", "04", "48")] == [False, True, True]


@pytest.mark.parametrize(("change", "passes"), [
    ({}, True),
    ({"registers": {"70": "00"}}, False),  # the chip has VGEN5 off, whatever the driver says
    ({"registers": None}, False),  # no listing
    ({"first": "N"}, False),  # the cache was not passed: what follows is the driver's own memory
    ({"last": "Y"}, False),  # and not put back
    ({"rc": 255}, False),
    ({"driver": "disabled"}, False),
])
def test_the_pmic_case_believes_only_registers_read_past_the_cache(monkeypatch, change, passes):
    from types import SimpleNamespace

    from xzemu.cases import build
    kept = {"vrefddr": True, "swbst": True, **{f"vgen{n}": n in (3, 5) for n in range(1, 7)}}
    monkeypatch.setattr(build.tree, "strings", lambda props, name: props.get(name, []))
    nodes = [("/pmic", {"compatible": ["fsl,pfuze100"]})]
    nodes += [(f"/pmic/regulators/{rail}", {"regulator-always-on": b""} if on else {}) for rail, on in kept.items()]
    held = {"66": "08", "6a": "10", **{f"{0x6b + n:02x}": "10" if n in (3, 5) else "00" for n in range(1, 7)}}
    registers = change.get("registers", {})
    listing = [] if registers is None else [f"{at}: {value}" for at, value in {**held, **registers}.items()]
    states = [f"1-0008 {rail} {'enabled' if on else 'disabled'}" for rail, on in kept.items()]
    if "driver" in change:
        states[0] = f"1-0008 vrefddr {change['driver']}"

    class Machine:
        def wait_uptime(self, seconds):
            return seconds

        def out(self, cmd):
            return "\n".join(["bound 1-0008", *states])

        def sh(self, cmd):
            assert "echo Y > cache_bypass" in cmd
            return change.get("rc", 0), "\n".join([change.get("first", "Y"), *listing, change.get("last", "N")])

    ok, said = build.pmic_unused_off(SimpleNamespace(m=Machine(), boot=None, tree=lambda boot: nodes))
    assert ok is passes, said


def slow_machine(tmp_path, monkeypatch, rate=10):
    """A machine at one `rate`-th of the host's speed, on a host's clock that only sleeps and waits move."""
    from xzemu import machine
    files = [tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")]
    now = [0.0]
    monkeypatch.setattr(machine.time, "time", lambda: now[0])
    monkeypatch.setattr(machine.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    m = machine.Machine(tmp_path / "slow", *files)
    m.qmp = object()
    m.status = lambda: "running"

    def clock():
        assert not m.hearing._is_owned(), "the monitor asked under `hearing`"
        return now[0] / rate
    m.clock = m.mark = clock
    for label in (*machine.MCUS, "sound"):
        m.heard[label], m.dropped[label] = bytearray(), 0
    heard = {}  # the host's second at which bytes come: (label, bytes)

    def wait(seconds=None):
        assert seconds is not None, "a wait without a bound"
        now[0] += seconds
        for at in [at for at in heard if at <= now[0]]:
            label, data = heard.pop(at)
            m.heard[label] += data
        return True
    monkeypatch.setattr(m.hearing, "wait", wait)
    return m, now, heard


def test_every_wait_for_what_the_machine_does_ends_by_the_machines_clock(tmp_path, monkeypatch):
    m, now, heard = slow_machine(tmp_path, monkeypatch)

    # each comes after 2 s of the machine's clock, 20 of the host's, within a limit of 3
    def at_2(value):
        return lambda *a, **k: value if now[0] >= 20 else None
    assert m.until(at_2("there"), 3) == "there"
    now[0] = 0.0
    m.far = lambda label, prop: {prop: 9 if now[0] >= 20 else 1}
    assert m.far_reaches("mixer", "accepted", 9, timeout=3) == 9
    now[0] = 0.0
    m.sh = lambda cmd, timeout=60, host=None: (0 if now[0] >= 20 else 255, "")
    m.alive = lambda: True
    assert m.wait_agent(3) is True and not m.silence
    now[0] = 0.0
    assert m.wait_agent(1) is False and now[0] >= 10 and "did not answer within 1 s" in m.silence
    now[0], m.console = 0.0, lambda: "Kernel panic\n" * (1 + (now[0] >= 5))  # one before the wait is another boot's
    assert m.wait_agent(3) is False and 5 <= now[0] < 7 and m.silence == "the kernel panicked"
    now[0], m.alive = 0.0, lambda: False  # its process gone: no wait
    assert m.wait_agent(3) is False and now[0] < 1 and "ended" in m.silence
    # what a start and a reset take is within what they are given: a boot's 10 s, a panic's 10 s and more
    now[0], m.alive, m.console = 0.0, lambda: True, lambda: ""
    m.sh = lambda cmd, timeout=60, host=None: (0 if now[0] >= 150 else 255, "")
    assert m.wait_agent() is True
    now[0], m.resets = 0.0, lambda: now[0] >= 150
    m.qmp = type("Q", (), {"get": lambda *a: 15_000_000_000})()
    assert m.wait_reset(0) == 15.0
    now[0] = 0.0
    m.resets, m.qmp = (lambda: 1 if now[0] >= 20 else 0), type("Q", (), {"get": lambda *a: 2_000_000_000})()
    assert m.wait_reset(0, seconds=3) == 2.0
    for take, got in ((lambda: m.recv("erp", 4, timeout=3), b"abcd"),
                      (lambda: m.find_transfer("erp", 4, lambda t: t == b"abcd", timeout=3), (b"", b"abcd")),
                      (lambda: m.recv_transfers("erp", 4, 1, timeout=3), b"abcd")):
        now[0], heard[20.0] = 0.0, ("erp", b"abcd")
        m.forget("erp")
        m.dropped["erp"] = 0
        assert take() == got

    # and what never comes is given up after 3 s of the machine's, not waited for without end
    for take, got in ((lambda: m.until(lambda: "", 3), ""), (lambda: m.recv("erp", 4, timeout=3), b""),
                      (lambda: m.find_transfer("erp", 4, lambda t: True, timeout=3), (None, None))):
        now[0] = 0.0
        m.forget("erp")
        assert take() == got
        assert 30 <= now[0] <= 32


def test_a_drain_waits_for_quiet_on_the_machines_clock(tmp_path, monkeypatch):
    m, now, _ = slow_machine(tmp_path, monkeypatch)
    # a frame each 0.05 s of the machine's for 0.4 s, then quiet: half a host's second between
    # them, which 0.1 s of the host's took for quiet
    spoken = [0]

    def sleep(seconds):
        now[0] += seconds
        while spoken[0] < 8 and now[0] >= (spoken[0] + 1) * 0.5:
            spoken[0] += 1
            m.heard["panel"] += b"frame"
    monkeypatch.setattr(sys.modules["xzemu.machine"].time, "sleep", sleep)
    m.drain()
    assert spoken[0] == 8 and not m.heard["panel"]

    # one that is never quiet: a second of the machine's, whatever it says
    now[0] = 0.0

    def chatter(seconds):
        now[0] += seconds
        m.heard["panel"] += b"frame"
    monkeypatch.setattr(sys.modules["xzemu.machine"].time, "sleep", chatter)
    m.drain()
    assert 10 <= now[0] <= 12 and not m.heard["panel"]


@pytest.mark.parametrize("rate, takes", [(1, 0), (10, 0), (1, 4), (10, 8)])
def test_a_start_is_told_within_one_try_however_late_it_comes(tmp_path, monkeypatch, rate, takes):
    """A try made before the guest listens hangs to its end; one made after is answered in
    `takes` of the host's seconds. A try is the longer of 5 s of the host's and 1 s of the
    machine's, on every start alike: long enough for either answer, and no longer."""
    m, now, _ = slow_machine(tmp_path, monkeypatch, rate)
    m.alive, m.console = lambda: True, lambda: ""

    class Agent:
        """The guest's port, which the machine's process accepts from the first."""
        def __init__(self):
            self.answers = now[0] + takes if now[0] >= at else float("inf")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def settimeout(self, seconds):
            self.seconds = seconds

        def sendall(self, data):
            pass

        def recv(self, size):
            if self.answers <= now[0] + self.seconds:
                now[0] = max(now[0], self.answers)
                return b"\0XZT:0\n"
            now[0] += self.seconds
            raise TimeoutError
    monkeypatch.setattr(sys.modules["xzemu.machine"].socket, "create_connection", lambda *a, **k: Agent())
    for at in (0, 10, 45, 59):
        now[0] = 0.0
        assert m.wait_agent(60) is True
        assert at + takes <= now[0] <= at + takes + max(5, rate) + 1


def test_the_switch_back_on_waits_for_the_new_boot(tmp_path, monkeypatch):
    """The boot about to end still answers, and answers that it is the same."""
    from types import SimpleNamespace

    from xzemu.cases import power
    m, now, _ = slow_machine(tmp_path, monkeypatch)
    m.alive, m.console, m.send = lambda: True, lambda: "", lambda *a: None
    m.sh = lambda cmd, timeout=60, host=None: (0, "" if cmd.startswith("touch") else "new" if now[0] >= 20 else "same")
    monkeypatch.setattr(power, "power_reply", lambda ctx, on: b"")
    booted = []
    assert power.switched_on_again(SimpleNamespace(m=m, booted=lambda: booted.append(now[0]))) is True
    assert 20 <= booted[0] <= 21


def test_a_limit_counts_the_machines_seconds_from_when_it_runs(tmp_path, monkeypatch):
    m, now, _ = slow_machine(tmp_path, monkeypatch)

    def ended_at(limit, stopped, host=None):
        now[0] = 0.0
        m.status = lambda: "paused" if stopped(now[0]) else "running"
        over = m.limit(limit, host)
        while not over():
            now[0] += 0.5
        return now[0]
    # paused as it began and running from the host's 2nd second: 3 s of its clock from there
    assert 32 <= ended_at(3, lambda at: at < 2) <= 33
    # paused for a moment, after the host's seconds are up or across their end: no end
    assert 30 <= ended_at(3, lambda at: 5 <= at < 6) <= 31
    assert 30 <= ended_at(3, lambda at: 2 <= at < 4) <= 31
    # stopped for good on the way: the limit's seconds of the host's from when that is seen
    assert 12.5 <= ended_at(3, lambda at: at >= 10) <= 13.5
    assert 5 <= ended_at(3, lambda at: at >= 2) <= 6.5
    # paused twice, each time for less than those
    assert 30 <= ended_at(3, lambda at: 4 <= at < 6 or 8 <= at < 10) <= 31
    # a try's few of the machine's, and never fewer of the host's than it was given
    assert ended_at(0.1, lambda at: at < 2, host=5) == 5
    assert 30 <= ended_at(3, lambda at: False, host=1) <= 31
    # and stopped from the first: those seconds alone
    assert 3 <= ended_at(3, lambda at: True) <= 3.5


def test_the_cases_own_loops_end_by_the_machines_clock(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from xzemu.cases import devices, resets, soc
    m, now, _ = slow_machine(tmp_path, monkeypatch)
    ctx = SimpleNamespace(m=m)
    late = lambda value, before: value if now[0] >= 20 else before  # noqa: E731
    monkeypatch.setattr(soc, "gpc", lambda m: late("on", "off"))
    assert soc.settle(m, lambda c: c == "on", 3) == "on"
    now[0] = 0.0
    assert soc.settle(m, lambda c: False, 3) == "on" and 30 <= now[0] <= 34
    # the graphics counts, which stand still only after 2 s of the machine's
    now[0] = 0.0
    monkeypatch.setattr(soc, "use", lambda *a: None)
    monkeypatch.setattr(soc, "gpc", lambda m: {"pu-on": int(min(now[0], 20)), "pu-off": 20})
    m.out = lambda cmd: "suspended"
    assert soc.resting(ctx) == ({"pu-on": 20, "pu-off": 20}, 0)
    # a node there, one gone, and a guest that never says
    key = {"event2": ([1 << devices.KEY_A], 0, "")}
    is_key = lambda caps: bool(caps)  # noqa: E731
    now[0] = 0.0
    monkeypatch.setattr(devices, "input_nodes", lambda ctx: late(key, {}))
    assert devices.wait_node(ctx, is_key, seconds=3) == "event2"
    now[0] = 0.0
    monkeypatch.setattr(devices, "input_nodes", lambda ctx: late({}, key))
    assert devices.wait_node(ctx, is_key, present=False, seconds=3) is None and now[0] >= 20
    monkeypatch.setattr(devices, "input_nodes", lambda ctx: None)
    assert devices.wait_node(ctx, is_key, present=False, seconds=3) == "?"
    # the supply gone after 2 s of the machine's, the machine shut down a moment later
    now[0] = 0.0
    m.far = lambda label, *props: (now.__setitem__(0, now[0] + 0.1), {p: True for p in props})[1]
    m.qmp = SimpleNamespace(get=lambda path, prop: late(0, 1))
    m.status = lambda: late("shutdown", "running") if now[0] >= 21 else "running"
    monkeypatch.setattr(resets, "last_frames", lambda m: late(1, 0))
    assert resets.watch_power_off(m, 0, 3)[2:4] == ("shutdown", False)


def test_no_case_ends_a_wait_by_the_hosts_clock():
    from pathlib import Path

    from xzemu import cases
    for file in sorted(Path(cases.__file__).parent.glob("*.py")):
        for number, line in enumerate(file.read_text().splitlines(), 1):
            # a pause between two askings is all the cases have of the host's; nor a try's or a limit's host seconds
            other = re.findall(r"(?<![.\w])time\.(?!sleep\()\w+|from time|import datetime|host=|limit\([^)]*,", line)
            assert not other, f"{file.name}:{number}: {line.strip()}"


class Asked:
    """A machine's two words and a guest's program that asks: `steps` requests, each answered
    before the next, then its output."""

    def __init__(self, asked=0, resets=1):
        self.words, self.count = {"asked": asked, "done": asked}, resets
        self.qmp, self.let, self.asker = self, threading.Event(), None

    def get(self, _path, name):
        return self.words[name]

    def set(self, _path, name, value):
        assert name == "done" and self.words["done"] <= value <= self.words["asked"]
        self.words["done"] = value
        self.let.set()

    def resets(self):
        return self.count

    def until(self, test, _seconds):
        end = time.time() + 10
        while not (got := test()) and time.time() < end:
            time.sleep(0.001)
        return got

    def sh(self, cmd, _timeout):
        for _ in range(int(cmd)):
            self.let.clear()
            self.words["asked"] += 1
            if not self.let.wait(10):
                return 1, "not acknowledged"
        return 0, "ended"


def test_a_case_acts_on_a_guests_request_and_lets_it_go_on_by_its_number():
    from xzemu.cases.links import Asking
    m = Asked(asked=4)  # requests before this case, all answered
    bg = Asking(types.SimpleNamespace(m=m), "2")
    for number in (5, 6):
        bg.asked()
        assert m.words == {"asked": number, "done": number - 1} and bg.t.is_alive()
        bg.done()
    assert bg.join() == (0, "ended") and m.words == {"asked": 6, "done": 6}


def test_a_guests_program_that_ends_without_asking_is_said_and_a_reset_is_not_answered():
    from xzemu.cases.links import Asking
    with pytest.raises(RuntimeError, match="did not ask: ended 0: ended"):
        Asking(types.SimpleNamespace(m=Asked()), "0").asked()
    m = Asked()
    bg = Asking(types.SimpleNamespace(m=m), "1")
    bg.asked()
    m.count += 1
    with pytest.raises(RuntimeError, match="reset between"):
        bg.done()
    assert m.words["done"] == 0
    m.let.set()


def test_a_reply_is_carried_once_the_link_has_had_every_one_sent(monkeypatch):
    from xzemu.cases import links
    asked, reach = [], [3, 3]
    m = types.SimpleNamespace(sent={"jog-l": 2})
    m.send = lambda label, _data: m.sent.update({label: m.sent[label] + 1})
    m.far_reaches = lambda label, prop, n, timeout: asked.append((label, prop, n)) or reach.pop(0)
    monkeypatch.setattr(links, "on_wire", lambda _ctx, _label, reply: reply)
    for went in (True, False):  # the third of three, then not the fourth
        assert links.carried(types.SimpleNamespace(m=m), "jog-l", b"") is went
    assert asked == [("jog-l", "carried", 3), ("jog-l", "carried", 4)]


def test_the_next_asker_waits_for_one_left_by_a_case_that_failed():
    from xzemu.cases.links import Asking
    ctx = types.SimpleNamespace(m=Asked())
    left = Asking(ctx, "1")
    left.asked()  # and the case fails here, unanswered
    threading.Timer(0.2, ctx.m.let.set).start()  # it gives up
    bg = Asking(ctx, "1")
    assert not left.t.is_alive() and bg.number == 1
    bg.asked()
    bg.done()
    assert bg.join() == (0, "ended") and ctx.m.words["done"] == 2


def test_a_case_of_the_links_begins_once_both_jogs_run(tmp_path, monkeypatch):
    """A jog has no link in a cold start's first 6 s: a case picked alone would ask a jog that cannot answer."""
    from types import SimpleNamespace

    from xzemu.cases import CASES, links
    m, now, _ = slow_machine(tmp_path, monkeypatch)
    starts = {"jog-l": 20, "jog-r": 40}  # the host's second each one's first transfer comes at
    m.far = lambda label, *props: {p: int(now[0] >= starts[label]) for p in props}
    monkeypatch.setitem(CASES, "link.stand-in", None)
    began = []
    links.link_case("link.stand-in")(lambda ctx: (began.append(now[0]), (True, "read"))[1])
    assert CASES["link.stand-in"].fn(SimpleNamespace(m=m)) == (True, "read") and 40 <= began[0] <= 41
    now[0], starts["jog-r"] = 0.0, 1000
    ok, said = CASES["link.stand-in"].fn(SimpleNamespace(m=m))
    assert not ok and said == "jog-r met no transfer in 10 s" and len(began) == 1
    # and every case that asks the links something is one: link.nodes asks only what is bound
    of_links = {n for n in CASES if n.startswith(("link.", "power.off"))}
    assert {n for n in of_links if not hasattr(CASES[n].fn, "__wrapped__")} == {"link.nodes"}


def test_a_trees_root_image_is_placed_in_chosen():
    """A flattened tree of two nodes, made here: what is added is read back, and the rest is as it was."""
    words = struct.pack(">I4x", 1) + struct.pack(">I", 1) + b"chosen\0\0" + struct.pack(">3I", 3, 2, 0) + b"a\0\0\0" + struct.pack(">I", 2)
    words += struct.pack(">I", 1) + b"memory\0\0" + struct.pack(">4I", 2, 2, 9, 0)[:12]
    names = b"bootargs\0"
    blob = struct.pack(">10I", 0xD00DFEED, 56 + len(words) + len(names), 56, 56 + len(words), 40, 17, 16, 0, len(names), len(words)) + bytes(16) + words + names
    before, after = dict(tree.nodes(blob)), dict(tree.nodes(tree.with_initrd(blob, 0x14000000, 0x14000123)))
    chosen = next(p for p in after if p.endswith("chosen"))
    assert after[chosen] == before[chosen] | {"linux,initrd-start": b"\x14\0\0\0", "linux,initrd-end": b"\x14\0\x01\x23"}
    assert {p: v for p, v in after.items() if p != chosen} == {p: v for p, v in before.items() if p != chosen}


@pytest.mark.parametrize("gpt", [False, True])
def test_a_stick_holds_its_files_where_its_directory_says(gpt):
    files = {"release.tar": bytes(range(256)) * 40, "zImage": b"\x01" * 5000}
    made = stick.image(files, 4 << 20, gpt=gpt)
    if gpt:
        for at, other in ((1, (4 << 11) - 1), ((4 << 11) - 1, 1)):        # each copy says where it and the other are
            header = made[at * 512:][:92]
            assert struct.unpack_from("<QQ", header, 24) == (at, other)
            assert zlib.crc32(header[:16] + bytes(4) + header[20:]) == struct.unpack_from("<I", header, 16)[0]
            entries = made[struct.unpack_from("<Q", header, 72)[0] * 512:][:128 * 128]
            assert zlib.crc32(entries) == struct.unpack_from("<I", header, 88)[0]
            assert struct.unpack_from("<QQ", entries, 32) == (stick.START, (4 << 11) - 34)
    else:
        assert struct.unpack_from("<BxxxII", made, 450) == (7, stick.START, (4 << 11) - stick.START)
    volume = made[stick.START * 512:]
    directory = volume[stick.HEAP * 512 + 2 * stick.CLUSTER:][:stick.CLUSTER]
    found = {}
    for at in range(64, 64 + 96 * len(files), 96):
        first, size = struct.unpack_from("<IQ", directory, at + 32 + 20)
        name = directory[at + 66:at + 96].decode("utf-16-le").rstrip("\0")
        found[name] = volume[stick.HEAP * 512 + (first - 2) * stick.CLUSTER:][:size]
    assert found == files and len(made) == 4 << 20
    with pytest.raises(ValueError, match="do not fit"):
        stick.image({"a": bytes(4 << 20)}, 4 << 20)
