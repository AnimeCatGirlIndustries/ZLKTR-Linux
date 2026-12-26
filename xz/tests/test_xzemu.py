# SPDX-License-Identifier: GPL-2.0-only
"""The emulator harness's own parts that need no machine: the frame check, the test root's
archive, the NAND page layout, the case table."""
import gzip
import io
import json
import threading

import pytest
from xzemu import cli, guest, nand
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
    monkeypatch.setenv("ZLKTR_SERVICES_DIR", "/somewhere/zlktr-services")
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
    monkeypatch.setenv("ZLKTR_SERVICES_DIR", "/somewhere/zlktr-services")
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


def test_a_machine_is_counted_and_takes_one_place_unless_the_hosts_clock_is_asked_for(tmp_path, capsys):
    from xzemu.cases import Context
    from xzemu.machine import Machine
    files = [tmp_path / n for n in ("zlktr-emu", "zImage", "tree.dtb", "root.cpio.gz", "nand.img")]
    counted = Machine(tmp_path / "a", *files).argv(30)
    hosts = Machine(tmp_path / "b", *files, counted=False).argv(0)
    # as it comes: the emulator's counted clock, one place, and the wait for it
    assert "--sole" not in counted and counted[-3:] == ["--counted", "--wait", "30"]
    # asked for the host's clock: both of the emulator's places
    assert hosts[-1] == "--sole" and "--counted" not in hosts
    assert Context.__dataclass_fields__["counted"].default is True
    # the command: the host's clock is the one to name
    assert cli.main(["--host-clock", "--list"]) == 0
    with pytest.raises(SystemExit) as refused:
        cli.main(["--counted", "--list"])
    assert refused.value.code == 2
    capsys.readouterr()


def test_the_command_starts_its_machine_counted_or_on_the_hosts_clock_as_asked(tmp_path, monkeypatch, capsys):
    from xzemu import machine

    class Started(Exception):
        pass

    class Recorded(machine.Machine):
        def start(self, wait):
            raise Started(self.argv(wait))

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
            cli.main(["key", "machine.round", "--wait", "30", *options])
        return at.value.args[0]

    assert started()[-3:] == ["--counted", "--wait", "30"] and "--sole" not in started()
    assert started("--host-clock")[-3:] == ["--sole", "--wait", "30"] and "--counted" not in started("--host-clock")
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
    # a poll is the host's seconds whatever the machine's clock
    agent([(3, b"")])
    began = time.time()
    assert m.sh("anything", timeout=1, poll=True) == (255, "")
    assert 1 <= time.time() - began < 4  # not the machine's four seconds, on a host that may be loaded
    # the agent closing without an end, and nothing listening: 255 at once
    agent([(0, b"")])
    assert m.sh("anything", timeout=30) == (255, "")
    server.close()
    assert m.sh("anything", timeout=30) == (255, "")
