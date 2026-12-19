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
                    "text": "It now saves edits.", "source": "model"}]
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

    async def fake_claude(self, user):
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
