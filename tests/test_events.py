import json
from pathlib import Path

from mission_control.events import LogParser, clean_title

FIX = Path(__file__).parent / "fixtures"


def parse(name="main.jsonl", agent="main"):
    p = LogParser("s1", agent)
    out = []
    for line in (FIX / name).read_text().splitlines():
        out.extend(e for e in p.feed(line) if e["type"] != "prompt")
    return out


def test_edit_event_with_note():
    ev = parse()
    e, r = ev[0], ev[1]
    assert e["type"] == "edit" and e["kind"] == "Edit"
    assert e["note"] == "Adding the parser"
    assert (e["old_text"], e["new_text"]) == ("x = 1", "x = 2")
    assert e["session_id"] == "s1" and e["agent_id"] == "main"
    assert e["tool_use_id"] == "tu1" and e["ts"] == "2026-11-24T10:00:01Z"
    assert r["type"] == "edit_result" and r["tool_use_id"] == "tu1"
    assert r["file_path"] == "/tmp/p/a.py"
    assert (r["added"], r["removed"]) == (1, 1)
    assert r["original_file"] is None
    assert r["patch"][0]["lines"][1] == "-x = 1"


def test_write_and_bash():
    ev = parse()
    w = next(e for e in ev if e["type"] == "edit" and e["kind"] == "Write")
    assert w["new_text"] == "y = 1\n" and w["old_text"] == ""
    b = next(e for e in ev if e["type"] == "bash")
    assert b["command"] == "uv run pytest -q" and b["note"] == "Running tests"
    assert not any(e["type"] == "edit_result" and e["tool_use_id"] == "tu3" for e in ev)


def test_error():
    err = [e for e in parse() if e["type"] == "error"]
    assert len(err) == 1
    assert err[0]["tool_use_id"] == "tu4"
    assert err[0]["message"].startswith("String to replace")


def test_note_masked():
    ev = parse()
    w = next(e for e in ev if e["type"] == "edit" and e["kind"] == "Write")
    assert "AKIAIOSFODNN7EXAMPLE" not in w["note"]


def test_multiedit_joins():
    p = LogParser("s1", "main")
    line = (
        '{"type":"assistant","timestamp":"t","message":{"content":[{"type":"tool_use","id":"m1",'
        '"name":"MultiEdit","input":{"file_path":"/x.py","edits":[{"old_string":"a","new_string":"b"},'
        '{"old_string":"c","new_string":"d"}]}}]}}'
    )
    e = p.feed(line)[0]
    assert e["kind"] == "MultiEdit" and e["old_text"] == "a\nc" and e["new_text"] == "b\nd"
    assert e["note"] == ""


def test_subagent_fixture():
    ev = parse("subagent.jsonl", "a1")
    assert [e["type"] for e in ev] == ["edit", "edit_result"]
    assert ev[1]["original_file"] == "a\n" and all(e["agent_id"] == "a1" for e in ev)


def test_unknown_lines_ignored():
    p = LogParser("s1", "main")
    for line in ['{"type":"summary","summary":"x"}', '{"type":"attachment"}', "garbage{", "", "[1]", "null"]:
        assert p.feed(line) == []


def _a(block):
    import json
    return json.dumps({"type": "assistant", "timestamp": "t", "message": {"content": [block]}})


def test_note_across_lines_and_replaced():
    p = LogParser("s1", "main")
    tool = lambda i: {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": "ls"}}
    assert p.feed(_a({"type": "text", "text": "first"})) == []
    assert p.feed(_a({"type": "thinking", "thinking": "ignore me"})) == []
    assert p.feed(_a(tool("a")))[0]["note"] == "first"
    assert p.feed(_a(tool("b")))[0]["note"] == "first"
    p.feed(_a({"type": "text", "text": "second"}))
    assert p.feed(_a(tool("c")))[0]["note"] == "second"


def test_env_patch_and_pem_masked():
    import json
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIBabcdefghijkl\nmnopqrstuvwx\n-----END RSA PRIVATE KEY-----"
    p = LogParser("s1", "main")
    use = {"type": "tool_use", "id": "e1", "name": "Edit",
           "input": {"file_path": "/p/.env", "old_string": pem, "new_string": "DB_HOST=secretvalue123"}}
    ev = p.feed(_a(use))[0]
    assert "MIIBabc" not in ev["old_text"] and "secretvalue123" not in ev["new_text"]
    plines = ["-" + x for x in pem.split("\n")] + ["+DB_HOST=secretvalue123", " KEEP=1"]
    res = {"type": "user", "timestamp": "t", "message": {"content": [{"type": "tool_result", "tool_use_id": "e1"}]},
           "toolUseResult": {"filePath": "/p/.env", "originalFile": None, "structuredPatch": [
               {"oldStart": 1, "oldLines": 5, "newStart": 1, "newLines": 2, "lines": plines}]}}
    r = p.feed(json.dumps(res))[0]
    blob = "\n".join(r["patch"][0]["lines"])
    assert "MIIBabc" not in blob and "secretvalue123" not in blob
    assert (r["added"], r["removed"]) == (1, 4)


def test_malformed_shapes_skipped():
    import json
    p = LogParser("s1", "main")
    assert p.feed(_a({"type": "tool_use", "id": "x", "name": "Edit", "input": "oops"})) == []
    p.feed(_a({"type": "tool_use", "id": "y", "name": "Edit", "input": {"file_path": "/a", "old_string": "a", "new_string": "b"}}))
    res = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "y"}]},
           "toolUseResult": {"filePath": "/a", "structuredPatch": ["bad", {"lines": ["+z"]}]}}
    assert p.feed(json.dumps(res))[0]["added"] == 1


def test_pending_dropped_after_ttl():
    p = LogParser("s1", "main", pending_ttl=3)
    p.feed(_a({"type": "tool_use", "id": "y", "name": "Edit", "input": {"file_path": "/a", "old_string": "a", "new_string": "b"}}))
    for _ in range(5):
        p.feed("")
    assert p._pending == {}


def test_write_create_uses_content_when_patch_empty():
    import json
    content = "import os\nKEY = 'AKIAIOSFODNN7EXAMPLE'\nprint(KEY)\n"
    p = LogParser("s1", "main")
    use = {"type": "tool_use", "id": "w1", "name": "Write", "input": {"file_path": "/p/new.py", "content": content}}
    p.feed(_a(use))
    res = {"type": "user", "timestamp": "t", "message": {"content": [{"type": "tool_result", "tool_use_id": "w1"}]},
           "toolUseResult": {"type": "create", "filePath": "/p/new.py", "content": content,
                             "structuredPatch": [], "originalFile": None}}
    r = p.feed(json.dumps(res))[0]
    assert r["type"] == "edit_result" and r["original_file"] is None
    assert len(r["patch"]) == 1
    h = r["patch"][0]
    assert (h["oldStart"], h["oldLines"], h["newStart"], h["newLines"]) == (0, 0, 1, 3)
    assert h["lines"][0] == "+import os" and h["lines"][2] == "+print(KEY)"
    assert all(x.startswith("+") for x in h["lines"])
    assert "AKIAIOSFODNN7EXAMPLE" not in "\n".join(h["lines"])
    assert (r["added"], r["removed"]) == (3, 0)


def test_note_reset_on_new_prompt():
    import json

    p = LogParser("s1", "main")
    tool = lambda i: {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": "ls"}}
    user = lambda content: json.dumps({"type": "user", "message": {"content": content}})
    p.feed(_a({"type": "text", "text": "old turn"}))
    p.feed(user([{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]))
    assert p.feed(_a(tool("a")))[0]["note"] == "old turn"  # tool results keep the note
    p.feed(user("next task please"))
    assert p.feed(_a(tool("b")))[0]["note"] == ""
    p.feed(_a({"type": "text", "text": "again"}))
    p.feed(user([{"type": "text", "text": "and another"}]))
    assert p.feed(_a(tool("c")))[0]["note"] == ""


def test_long_error_is_cut_before_masking():
    import json
    import time

    p = LogParser("s1", "main")
    blob = "a" * 200_000
    line = json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "e", "is_error": True, "content": blob}]}})
    t = time.perf_counter()
    ev = p.feed(line)[0]
    assert time.perf_counter() - t < 1 and len(ev["message"]) == 300


def test_read_and_search_steps():
    p = LogParser("s1", "main")
    line = '{"type":"assistant","timestamp":"t","message":{"content":[' \
        '{"type":"text","text":"Looking around"},' \
        '{"type":"tool_use","id":"r1","name":"Read","input":{"file_path":"/p/a.py"}},' \
        '{"type":"tool_use","id":"g1","name":"Grep","input":{"pattern":"def main","path":"/p"}},' \
        '{"type":"tool_use","id":"x1","name":"TodoWrite","input":{"todos":[]}}]}}'
    ev = p.feed(line)
    assert [(e["type"], e["tool"], e["detail"]) for e in ev] == [
        ("step", "Read", "/p/a.py"), ("step", "Grep", "def main")]
    assert ev[0]["note"] == "Looking around" and ev[0]["tool_use_id"] == "r1"


def _bash_pair(p, content, is_error=False, res=None, tid="b1"):
    p.feed(json.dumps({"type": "assistant", "timestamp": "t", "message": {"content": [
        {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": "x"}}]}}))
    line = {"type": "user", "timestamp": "t2", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tid, "content": content, "is_error": is_error}]}}
    if res is not None:
        line["toolUseResult"] = res
    return [e for e in p.feed(json.dumps(line)) if e["type"] == "result"]


def test_bash_pass_result():
    out = "".join(f"line{i}\n" for i in range(20))
    (r,) = _bash_pair(LogParser("s1", "main"), out, res={"stdout": out, "stderr": "", "interrupted": False})
    assert r["ok"] is True and r["exit_code"] is None and r["stopped"] is False
    assert r["tool_use_id"] == "b1" and r["session_id"] == "s1" and r["agent_id"] == "main"
    assert r["output_tail"].count("\n") <= 14 and r["output_tail"].endswith("line19")


def test_bash_fail_result_parses_exit_code():
    p = LogParser("s1", "main")
    evs = p.feed(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "x"}}]}}))
    evs = p.feed(json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "is_error": True,
         "content": "Exit code 1\nFAILED test_x"}]}}))
    assert [e["type"] for e in evs] == ["result"]  # no error event for a failing Bash
    r = evs[0]
    assert r["ok"] is False and r["exit_code"] == 1 and "FAILED test_x" in r["output_tail"]


def test_bash_interrupted():
    (r,) = _bash_pair(LogParser("s1", "main"), "partial", res={"stdout": "partial", "stderr": "", "interrupted": True})
    assert r["stopped"] is True


def test_bash_output_masked():
    key = "sk-ant-api03-" + "abcDEF123_-" * 5
    (r,) = _bash_pair(LogParser("s1", "main"), "x", res={"stdout": f"ANTHROPIC_API_KEY={key}\n", "stderr": ""})
    assert "sk-ant-" not in r["output_tail"] and "abcDEF123" not in r["output_tail"]


def test_output_tail_capped():
    big = "z" * 50_000
    (r,) = _bash_pair(LogParser("s1", "main"), big, res={"stdout": big, "stderr": ""})
    assert len(r["output_tail"]) <= 2000


def test_bash_result_falls_back_to_content_and_pends_expire():
    (r,) = _bash_pair(LogParser("s1", "main"), "hello\n")
    assert r["output_tail"] == "hello"
    p = LogParser("s1", "main", pending_ttl=2)
    p.feed(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "old", "name": "Bash", "input": {"command": "x"}}]}}))
    for _ in range(5):
        p.feed("")
    assert p.feed(json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "old", "content": "hi"}]}})) == []


def test_non_bash_error_unchanged():
    p = LogParser("s1", "main")
    p.feed(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": "/a"}}]}}))
    evs = p.feed(json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "r1", "is_error": True, "content": "nope"}]}}))
    assert [e["type"] for e in evs] == ["error"]


def test_bash_multiline_secret_masked_before_tail():
    body = [("A" * 60) + str(i) for i in range(20)]
    pem = "\n".join(["-----BEGIN RSA PRIVATE KEY-----", *body, "-----END RSA PRIVATE KEY-----"])
    out = "\n".join(f"filler{i}" for i in range(30)) + "\n" + pem + "\n"
    (r,) = _bash_pair(LogParser("s1", "main"), "x", res={"stdout": out, "stderr": ""})
    assert not any(b in r["output_tail"] for b in body)
    assert "BEGIN RSA" not in r["output_tail"]


def test_bash_content_as_text_blocks():
    p = LogParser("s1", "main")
    evs = _bash_pair(p, [{"type": "text", "text": "Exit code 2\nboom"}], is_error=True)
    assert evs[0]["exit_code"] == 2 and evs[0]["ok"] is False and "boom" in evs[0]["output_tail"]


def test_clean_title_strips_tag_blocks():
    assert clean_title("<system-reminder>x\ny</system-reminder>\n  Add a dark mode toggle") == "Add a dark mode toggle"


def test_clean_title_strips_command_and_paste_wrappers():
    assert clean_title("<command-name>/vet</command-name> Fix login") == "Fix login"


def test_clean_title_only_tags_is_empty():
    assert clean_title("<system-reminder>only</system-reminder>") == ""


def test_clean_title_limit_and_mask():
    assert len(clean_title("word " * 50)) <= 60
    assert "AKIAIOSFODNN7EXAMPLE" not in clean_title("key AKIAIOSFODNN7EXAMPLE ok")


def test_clean_title_adversarial_is_fast():
    import time

    for s in ("<a" * 50000, "<a>" * 33000, "<a " + "x" * 100000, "<system-reminder>" * 6000):
        t = time.time()
        clean_title(s)
        assert time.time() - t < 0.05


def test_prompt_event_emitted():
    import json

    p = LogParser("s1", "main")
    line = lambda c: json.dumps({"type": "user", "timestamp": "t", "message": {"content": c}})
    evs = p.feed(line("Add tests")) + p.feed(line([{"type": "text", "text": "<system-reminder>r</system-reminder>"}]))
    evs += p.feed(line([{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]))
    assert [(e["type"], e["text"]) for e in evs] == [("prompt", "Add tests")]
    assert evs[0]["session_id"] == "s1" and evs[0]["tool_use_id"] == ""


def test_clean_title_long_reminder_block():
    text = "<system-reminder>" + ("background line\n" * 700) + "</system-reminder>\n\nFix the login redirect"
    assert len(text) > 10_000
    assert clean_title(text) == "Fix the login redirect"


def test_clean_title_scheduled_task():
    text = '<scheduled-task name="daily-memory" file="/x/SKILL.md">\n' + "run it\n" * 300 + "</scheduled-task>"
    assert clean_title(text) == "Scheduled: daily-memory"
    assert clean_title(text, 120) == "Scheduled: daily-memory"


def test_clean_title_unclosed_tag_is_left():
    assert clean_title("<system-reminder>never closed").startswith("<system-reminder>")


def test_clean_title_many_blocks_fast():
    import time

    t = time.time()
    assert clean_title("<a>x</a>" * 40000 + "hello") == "hello"
    assert time.time() - t < 0.05


def test_clean_title_unwraps_pasted_content():
    assert clean_title('<pasted_content id="x">Build me a CLI</pasted_content>') == "Build me a CLI"


def test_meta_messages_are_not_prompts_but_results_are_kept():
    import json

    p = LogParser("s1", "main")
    p.feed(_a({"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "ls"}}))

    def meta(content, **extra):
        return json.dumps({"parentUuid": "p", "isSidechain": False, "promptId": "q", "type": "user",
                           "message": {"role": "user", "content": content}, "isMeta": True,
                           "uuid": "u", "timestamp": "t", **extra})

    assert p.feed(meta([{"type": "text", "text": "Base directory for this skill: /x"}], sourceToolUseID="z")) == []
    assert p.feed(meta("Another Claude session sent a message: hi", origin={"kind": "peer"})) == []
    evs = p.feed(meta([{"type": "tool_result", "tool_use_id": "a", "content": "ok"},
                       {"type": "text", "text": "extra"}]))
    assert [e["type"] for e in evs] == ["result"]
