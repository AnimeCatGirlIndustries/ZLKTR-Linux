# SPDX-License-Identifier: GPL-2.0-only
"""The spacing read from a first-transfers record, on generated records."""
from xzemu import pace

JOG = 24


def blob(ends_us, sent_from=0, went=None, read_length=JOG):
    out = b""
    for n, t in enumerate(ends_us):
        out += pace.HEADER.pack(t * 1000, n, read_length, 1 if went is None else went[n], n >= sent_from) + bytes(read_length)
    return out


def test_records_are_read_in_order_and_a_cut_record_is_left_out():
    recs = pace.records(blob([1000, 2000, 3000]) + b"\x00" * 7, JOG)
    assert [(r.t_ns, r.number, r.length) for r in recs] == [(1_000_000, 0, JOG), (2_000_000, 1, JOG), (3_000_000, 2, JOG)]


def test_a_steady_link_reads_its_period():
    s = pace.spacing(pace.with_program(pace.records(blob(range(0, 1_000_000, 1000)), JOG)))
    assert (s.transfers, s.median_us, s.p99_us, s.longest_us, s.over) == (1000, 1000, 1000, 1000, 0)
    assert round(s.a_second) == 1000


def test_the_start_before_a_programs_first_frame_is_left_out():
    # 6 s of nothing, then a transfer of zeros, then the program's frames a millisecond apart
    ends = [0, 6_000_000] + [6_010_000 + 1000 * k for k in range(100)]
    s = pace.spacing(pace.with_program(pace.records(blob(ends, sent_from=2), JOG)))
    assert (s.transfers, s.longest_us, s.over) == (100, 1000, 0)


def test_a_transfer_that_did_not_go_is_not_counted():
    ends = [0, 1000, 2000, 3000]
    recs = pace.with_program(pace.records(blob(ends, went=[1, 1, 0, 1]), JOG))
    assert [r.number for r in recs] == [0, 1, 3]


def test_a_spacing_of_a_block_is_counted_and_one_just_under_is_not():
    ends = [0, 1000, 2000, 2000 + 2899, 2000 + 2899 + 2900]
    s = pace.spacing(pace.with_program(pace.records(blob(ends), JOG)))
    assert (s.longest_us, s.over) == (2900, 1)


def test_no_program_frame_cannot_be_read_and_is_not_a_long_spacing(tmp_path, capsys):
    f = tmp_path / "jog-l.first"
    f.write_bytes(blob([0, 1000, 2000], sent_from=99))
    assert pace.main([str(f), str(JOG)]) == 2
    assert "3 records, fewer than two" in capsys.readouterr().err


def test_a_record_of_another_kind_of_link_is_refused(tmp_path, capsys):
    f = tmp_path / "mixer.first"
    f.write_bytes(blob(range(0, 40_000, 1000), read_length=56))
    assert pace.main([str(f), str(JOG)]) == 2
    assert "not a record read 24 bytes at a time" in capsys.readouterr().err
    assert pace.main([str(f), "56"]) == 0


def test_an_empty_file_a_missing_one_and_bad_arguments_exit_2(tmp_path, capsys):
    f = tmp_path / "jog-l.first"
    f.write_bytes(b"")
    assert pace.main([str(f), str(JOG)]) == 2
    assert pace.main([str(tmp_path / "none"), str(JOG)]) == 2
    assert pace.main([str(f), "twenty-four"]) == 2
    assert pace.main([str(f)]) == 2
    assert "python -m xzemu.pace FILE READ_LENGTH" in capsys.readouterr().err


def test_a_full_record_is_said(tmp_path, capsys):
    f = tmp_path / "jog-l.first"
    f.write_bytes(blob(range(0, pace.KEPT * 1000, 1000)))
    assert pace.main([str(f), str(JOG)]) == 0
    assert capsys.readouterr().out.strip().endswith("at-or-over-2900-us 0 record-full")


def test_the_command_says_the_spacing_and_fails_on_a_long_one(tmp_path, capsys):
    f = tmp_path / "jog-l.first"
    f.write_bytes(blob([0, 1000, 2000, 6000]))
    assert pace.main([str(f), str(JOG)]) == 1
    assert capsys.readouterr().out.strip() == "transfers 4 a-second 500.0 median-us 1000 p99-us 4000 longest-us 4000 at-or-over-2900-us 1"
    f.write_bytes(blob([0, 1000, 2000, 3000]))
    assert pace.main([str(f), str(JOG)]) == 0
