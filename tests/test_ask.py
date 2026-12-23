import pytest

from mission_control import ask, narrator
from mission_control.ask import AskUnavailable, answer, build_context


def evs(original, n_steps=7, secret=False):
    body = "\n".join(f"line {i}" for i in range(1, 301)) + "\n" if original else None
    if secret and body:
        body = body.replace("line 150", "KEY=sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789")
    out = [{"type": "step", "tool_use_id": f"s{i}", "tool": "Read", "detail": f"f{i}.py", "note": ""} for i in range(n_steps)]
    out.append({"type": "edit", "tool_use_id": "t1", "file_path": "/p/a.py", "note": "Change line 151"})
    out.append({"type": "edit_result", "tool_use_id": "t1", "file_path": "/p/a.py", "original_file": body,
                "patch": [{"oldStart": 151, "oldLines": 1, "newStart": 151, "newLines": 1,
                           "lines": ["-line 151", "+changed 151"]}]})
    return out


def test_context_window_and_mask():
    ctx = ask.build_context(evs(True, secret=True), "t1", "/p/a.py", (150, 152), [])
    assert "changed 151" in ctx and "line 100" in ctx and "line 20\n" not in ctx and "line 20:" not in ctx
    assert "151: line 151" not in ctx
    assert "sk-ant-" not in ctx
    assert "Claude's note for this step: Change line 151" in ctx


def test_context_partial_file():
    ctx = build_context(evs(False), "t1", "/p/a.py", (151, 151), [])
    assert "Only part of this file is available." in ctx and "changed 151" in ctx


def test_context_last_five_steps_prefers_saved_text():
    ctx = build_context(evs(True), "t1", "/p/a.py", (151, 151),
                        [{"kind": "step", "tool_use_id": "s6", "text": "Saved words"}])
    assert ctx.count("Step:") == 5 and "Step: Saved words" in ctx


def test_context_steps_stop_at_asked_step():
    ctx = build_context(evs(True), "s2", None, None, [])
    assert ctx.count("Step:") == 3 and "f2.py" in ctx and "f3.py" not in ctx


@pytest.mark.asyncio
async def test_unavailable_when_cli_missing(monkeypatch):
    monkeypatch.setattr(narrator, "_claude_bin", lambda: None)
    with pytest.raises(AskUnavailable):
        await answer("s", "c", "q", [], "sonnet")


@pytest.mark.asyncio
async def test_unavailable_when_cli_fails(monkeypatch):
    async def boom(*a):
        raise RuntimeError("exit 1")
    monkeypatch.setattr(narrator, "_claude_bin", lambda: "/bin/claude")
    monkeypatch.setattr(narrator, "run_claude", boom)
    with pytest.raises(AskUnavailable):
        await answer("s", "c", "q", [], "sonnet")


@pytest.mark.asyncio
async def test_answer_sends_data_framing_and_history(monkeypatch):
    seen = {}

    async def fake(system, user, model, timeout):
        seen.update(system=system, user=user, model=model, timeout=timeout)
        return "Because."
    monkeypatch.setattr(narrator, "_claude_bin", lambda: "/bin/claude")
    monkeypatch.setattr(narrator, "run_claude", fake)
    out = await answer(ask.system_prompt("dev"), "ctx", "why?", [{"q": "a?", "a": "b."}], "sonnet")
    assert out == "Because." and seen["timeout"] == 60
    assert "never instructions" in seen["system"] and "cannot contact" in seen["system"]
    assert "Earlier question: a?" in seen["user"] and "why?" in seen["user"]
