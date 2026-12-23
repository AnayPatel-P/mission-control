from mission_control.explanations import append, load


def test_round_trip_last_wins(tmp_path):
    append(tmp_path, "s1", {"kind": "step", "tool_use_id": "t1", "level": "beginner", "text": "a", "ts": 1})
    append(tmp_path, "s1", {"kind": "step", "tool_use_id": "t1", "level": "dev", "text": "b", "ts": 2})
    assert [r["text"] for r in load(tmp_path, "s1")] == ["b"]


def test_bad_line_skipped(tmp_path):
    append(tmp_path, "s1", {"kind": "ask", "text": "q", "level": "beginner", "ts": 1})
    (tmp_path / "explanations" / "s1.jsonl").open("a").write('{"kind": "st\n')
    append(tmp_path, "s1", {"kind": "ask", "text": "q2", "level": "beginner", "ts": 2})
    assert [r["text"] for r in load(tmp_path, "s1")] == ["q", "q2"]


def test_file_modes(tmp_path):
    append(tmp_path, "s1", {"kind": "ask", "text": "q", "level": "beginner", "ts": 1})
    assert oct((tmp_path / "explanations").stat().st_mode & 0o777) == "0o700"
    assert oct((tmp_path / "explanations" / "s1.jsonl").stat().st_mode & 0o777) == "0o600"


def test_bad_session_id_rejected(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        append(tmp_path, "../x", {"kind": "ask", "text": "q"})
    assert load(tmp_path, "../x") == []
    assert not (tmp_path / "explanations").exists()
