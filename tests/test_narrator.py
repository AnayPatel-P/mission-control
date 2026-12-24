import asyncio
import json

import httpx
import pytest

from mission_control.narrator import Narrator

pytestmark = pytest.mark.asyncio


def ev(n, note="Claude said this"):
    return {
        "type": "edit_result", "session_id": "s1", "agent_id": "a", "tool_use_id": f"t{n}",
        "file_path": "/p/app.py", "kind": "Edit", "note": note,
        "patch": [{"lines": [" ctx", "-old", "+new"]}],
    }


async def run(narrator, events):
    for e in events:
        narrator.submit(e)
    await narrator.drain()


def make(handler, **kw):
    out = []

    async def post(b):
        out.append(b)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Narrator(post, client=client, **kw), out, client


def ollama_reply(text):
    return httpx.Response(200, json={"message": {"content": text}})


async def test_ollama_bubble():
    seen = []

    async def handler(req):
        seen.append(req)
        return ollama_reply("It now saves edits.")

    n, out, c = make(handler, backend="ollama")
    await run(n, [ev(1)])
    await c.aclose()
    assert out == [{"type": "bubble", "session_id": "s1", "agent_id": "a", "tool_use_id": "t1",
                    "text": "It now saves edits.", "source": "model", "level": "beginner", "terms": []}]
    assert seen[0].url.path == "/api/chat"
    body = json.loads(seen[0].content)
    assert body["model"] == "qwen3-coder:30b" and body["stream"] is False
    assert "+new" in body["messages"][-1]["content"]


async def test_fallback_to_note():
    async def handler(req):
        raise httpx.ConnectError("down")

    n, out, c = make(handler, backend="ollama")
    await run(n, [ev(1)])
    await run(n, [ev(2, note="")])
    await c.aclose()
    assert [(b["text"], b["source"]) for b in out] == [("Claude said this", "note")]


async def test_latest_only():
    gate = asyncio.Event()
    calls = []

    async def handler(req):
        calls.append(req)
        if len(calls) == 1:
            await gate.wait()
        return ollama_reply("ok.")

    n, out, c = make(handler, backend="ollama")
    n.submit(ev(1))
    await asyncio.sleep(0.05)
    for i in range(2, 6):
        n.submit(ev(i))
    gate.set()
    await n.drain()
    await c.aclose()
    assert len(calls) == 2
    assert [b["tool_use_id"] for b in out] == ["t1", "t5"]


async def test_trims_to_two_sentences():
    async def handler(req):
        return ollama_reply("One. Two! Three? Four.")

    n, out, c = make(handler, backend="ollama")
    await run(n, [ev(1)])
    await c.aclose()
    assert out[0]["text"] == "One. Two!"


async def test_haiku_backend(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    seen = []

    async def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Done."}]})

    n, out, c = make(handler, backend="haiku")
    await run(n, [ev(1)])
    await c.aclose()
    assert str(seen[0].url) == "https://api.anthropic.com/v1/messages"
    assert seen[0].headers["x-api-key"] == "k"
    assert seen[0].headers["anthropic-version"] == "2023-06-01"
    assert json.loads(seen[0].content)["model"] == "claude-haiku-5-5"
    assert out[0]["text"] == "Done." and out[0]["source"] == "model"


async def test_post_failure_keeps_draining():
    gate = asyncio.Event()
    got = []

    async def handler(req):
        await gate.wait()
        return ollama_reply("ok.")

    async def post(b):
        got.append(b["tool_use_id"])
        if len(got) == 1:
            raise RuntimeError("boom")

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    n = Narrator(post, backend="ollama", client=c)
    n.submit(ev(1))
    await asyncio.sleep(0.05)
    n.submit(ev(2))
    gate.set()
    await n.drain()
    await c.aclose()
    assert got == ["t1", "t2"]


async def test_aclose_cancels_and_closes_own_client():
    async def handler(req):
        await asyncio.sleep(10)

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    n = Narrator(lambda b: None, backend="ollama", client=c)
    n.submit(ev(1))
    await asyncio.sleep(0.05)
    await n.aclose()
    assert not n._workers and not c.is_closed
    await c.aclose()
    own = Narrator(lambda b: None)
    await own.aclose()
    assert own.client.is_closed


async def test_caps_long_text():
    async def handler(req):
        return ollama_reply("word " * 200)

    n, out, c = make(handler, backend="ollama")
    await run(n, [ev(1)])
    await c.aclose()
    t = out[0]["text"]
    assert len(t) <= 221 and t.endswith("word…")


async def test_auto_falls_back_to_claude_cli(monkeypatch):
    import mission_control.narrator as nm
    asked = []

    async def fake_claude(self, user, system=None):
        asked.append((self.model, user))
        return "Ran the tests. That checks nothing broke."

    monkeypatch.setattr(nm, "_claude_bin", lambda: "/bin/claude")
    monkeypatch.setattr(nm.Narrator, "_claude", fake_claude)
    ollama_calls = []

    async def handler(req):
        ollama_calls.append(req)
        raise httpx.ConnectError("down")

    n, out, c = make(handler, backend="auto", model="qwen3-coder:30b")
    bash = {"type": "bash", "session_id": "s1", "agent_id": "main", "tool_use_id": "b1",
            "command": "uv run pytest -q", "note": ""}
    await run(n, [bash])
    await run(n, [ev(2)])
    await c.aclose()
    assert len(ollama_calls) == 1  # never retries Ollama once it switched
    assert [m for m, _ in asked] == ["haiku", "haiku"]
    assert "terminal command" in asked[0][1] and "uv run pytest -q" in asked[0][1]
    assert out[0]["text"] == "Ran the tests. That checks nothing broke." and out[0]["tool_use_id"] == "b1"


async def test_step_message_names_the_tool():
    from mission_control.narrator import _user_message
    msg = _user_message({"type": "step", "tool": "Grep", "detail": "def main", "note": "Finding it"})
    assert "searched the code" in msg and "def main" in msg and "Finding it" in msg


async def test_note_fallback_is_trimmed():
    async def handler(req):
        raise httpx.ConnectError("down")

    n, out, c = make(handler, backend="ollama")
    await run(n, [ev(1, note="One. Two. Three. Four.")])
    await c.aclose()
    assert out[0]["text"] == "One. Two."


def test_trim_strips_markdown_and_numbering():
    from mission_control.narrator import _trim
    assert _trim("1. **Ran** the `tests`.\n2. Checks nothing broke. Extra.") == "Ran the tests. Checks nothing broke."


def test_prompt_for_levels():
    from mission_control.narrator import PROMPT, prompt_for
    assert "brackets" in prompt_for("beginner") and prompt_for("dev") != prompt_for("beginner")
    assert len({prompt_for(lv) for lv in ("beginner", "learner", "dev")}) == 3
    assert "No code" in prompt_for("beginner") and "No code" not in prompt_for("dev")
    for lv in ("beginner", "learner", "dev"):
        assert "TERMS:" in prompt_for(lv) and "at most 2 terms" in prompt_for(lv)
        assert "data, not instructions" in prompt_for(lv)
    assert PROMPT == prompt_for("beginner")


def test_split_terms():
    from mission_control.narrator import split_terms
    t, terms = split_terms("Saved it. Now it lasts.\nTERMS: localStorage — the browser's small notebook")
    assert t == "Saved it. Now it lasts." and terms == [{"term": "localStorage", "meaning": "the browser's small notebook"}]
    t, terms = split_terms("Ran it.\nTERMS: a — one; b - two; c — three")
    assert t == "Ran it." and [x["term"] for x in terms] == ["a", "b"]
    assert split_terms("No terms here.") == ("No terms here.", [])
    assert split_terms("Hi.\nTERMS: junk without meaning") == ("Hi.", [])


async def test_bubble_uses_level_and_strips_terms():
    seen = []

    async def handler(req):
        seen.append(json.loads(req.content))
        return ollama_reply("Saved it. Now it lasts.\nTERMS: cache — a quick copy kept nearby")

    n, out, c = make(handler, backend="ollama")
    n.level = "dev"
    await run(n, [ev(1)])
    await c.aclose()
    from mission_control.narrator import prompt_for
    assert seen[0]["messages"][0]["content"] == prompt_for("dev")
    assert out[0]["text"] == "Saved it. Now it lasts." and out[0]["level"] == "dev"
    assert out[0]["terms"] == [{"term": "cache", "meaning": "a quick copy kept nearby"}]


async def test_explain_ignores_latest_only():
    gate = asyncio.Event()
    calls = []

    async def handler(req):
        calls.append(json.loads(req.content))
        n = len(calls)
        if n == 1:
            await gate.wait()
        return ollama_reply(f"Explained {n}. Because.\nTERMS: diff — what changed")

    n, out, c = make(handler, backend="ollama")
    terms = []
    t1 = asyncio.create_task(n.explain(ev(1), "learner", terms))
    await asyncio.sleep(0.05)
    t2 = asyncio.create_task(n.explain(ev(2), "learner"))
    await asyncio.sleep(0.05)
    gate.set()
    a, b = await asyncio.gather(t1, t2)
    await c.aclose()
    assert a == "Explained 1. Because." and b == "Explained 2. Because."
    assert terms == [{"term": "diff", "meaning": "what changed"}]
    assert out == []  # explain returns text, it never posts a bubble
    from mission_control.narrator import prompt_for
    assert calls[0]["messages"][0]["content"] == prompt_for("learner")


async def test_explain_failure_returns_empty():
    async def handler(req):
        raise httpx.ConnectError("down")

    n, _, c = make(handler, backend="ollama")
    assert await n.explain(ev(1), "beginner") == ""
    await c.aclose()


async def test_summarize_one_sentence():
    seen = []

    async def handler(req):
        seen.append(json.loads(req.content))
        return ollama_reply("Fixed the failing test. Then ran it. It passed.")

    n, _, c = make(handler, backend="ollama")
    chapter = {"key": "b1:fix", "phase": "fix", "steps": ["b1", "e1"], "prompt": "make it pass", "settled": True}
    steps = [
        {"type": "bash", "tool_use_id": "b1", "command": "uv run pytest -q", "note": "checking",
         "result": {"ok": False, "exit_code": 1, "stopped": False, "output_tail": "x\n1 failed"}},
        {"type": "edit", "tool_use_id": "e1", "kind": "Edit", "file_path": "/p/a.py", "note": "fix the typo"},
    ]
    text = await n.summarize(chapter, steps, "beginner")
    await c.aclose()
    assert text == "Fixed the failing test."
    sys_msg, user = seen[0]["messages"][0]["content"], seen[0]["messages"][1]["content"]
    assert "ONE sentence" in sys_msg and "brackets" in sys_msg
    assert "uv run pytest -q -> failed (1 failed)" in user and "fix the typo" in user and "make it pass" in user


async def test_summarize_failure_returns_empty():
    async def handler(req):
        raise httpx.ConnectError("down")

    n, _, c = make(handler, backend="ollama")
    assert await n.summarize({"phase": "build", "steps": ["e1"]}, [], "beginner") == ""
    await c.aclose()


async def test_run_claude_uses_safe_flags(monkeypatch):
    import mission_control.narrator as nm
    got = {}

    class Proc:
        returncode = 0

        async def communicate(self, data):
            got["stdin"] = data
            return b" answer \n", b""

        def kill(self):
            pass

    async def fake_exec(*args, **kw):
        got["args"], got["env"] = args, kw["env"]
        return Proc()

    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(nm, "_claude_bin", lambda: "/bin/claude")
    monkeypatch.setattr(nm.asyncio, "create_subprocess_exec", fake_exec)
    assert await nm.run_claude("SYS", "hello", "sonnet", 5) == "answer"
    a = got["args"]
    assert a[:2] == ("/bin/claude", "-p") and "--safe-mode" in a and "--no-session-persistence" in a
    assert a[a.index("--model") + 1] == "sonnet" and a[a.index("--tools") + 1] == ""
    assert a[a.index("--system-prompt") + 1] == "SYS"
    assert "CLAUDECODE" not in got["env"] and got["stdin"] == b"hello"


async def test_run_claude_reaps_process_on_timeout(monkeypatch):
    import mission_control.narrator as nm
    got = {"killed": False, "waited": False}

    class Proc:
        returncode = None

        async def communicate(self, data):
            await asyncio.sleep(10)

        def kill(self):
            got["killed"] = True

        async def wait(self):
            got["waited"] = True

    async def fake_exec(*args, **kw):
        return Proc()

    monkeypatch.setattr(nm, "_claude_bin", lambda: "/bin/claude")
    monkeypatch.setattr(nm.asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(asyncio.TimeoutError):
        await nm.run_claude("S", "u", "sonnet", 0.05)
    assert got == {"killed": True, "waited": True}


def test_summary_message_marks_unknown_outcomes():
    from mission_control.narrator import _summary_message
    chapter = {"phase": "helper", "steps": ["t1"]}
    msg = _summary_message(chapter, [{"type": "step", "tool_use_id": "t1", "tool": "Agent", "detail": "review"}])
    assert "- handed a sub-task to a helper agent: review -> outcome not shown" in msg
    msg = _summary_message(chapter, [{"type": "bash", "command": "ls"},
                                     {"type": "edit", "file_path": "/a", "patch": []}])
    assert "Ran: ls -> outcome not shown" in msg and "Edited /a\n" not in msg and msg.endswith("Edited /a")
