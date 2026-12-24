import re
import time
from datetime import date

import pytest

from mission_control import ask, narrator, recap
from mission_control.recap import collect, recap_input, save, slug, vault_dir


def test_slug():
    assert slug("Add a dark mode toggle!") == "add-a-dark-mode-toggle"
    assert len(slug("x" * 200)) <= 50 and slug("!!!") == ""


def test_save_never_overwrites(tmp_path):
    a = save("x", "T", date(2026, 12, 23), tmp_path)
    b = save("y", "T", date(2026, 12, 23), tmp_path)
    assert a.name == "2026-12-23-t.md" and b.name == "2026-12-23-t-2.md"
    assert a.parent == tmp_path / "mission-control" and a.read_text() == "x"


def test_save_masks_secrets(tmp_path):
    p = save("key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789", "T", date(2026, 12, 23), tmp_path)
    assert "abcdefghijklmnop" not in p.read_text()


def test_vault_dir_env(monkeypatch, tmp_path):
    assert vault_dir() is None  # fake empty home, no env
    monkeypatch.setenv("MC_VAULT", str(tmp_path))
    assert vault_dir() == tmp_path
    monkeypatch.setenv("MC_VAULT", str(tmp_path / "nope"))
    assert vault_dir() is None


def test_collect_and_input_mask():
    ev = [{"type": "bash", "tool_use_id": "b1", "command": "pytest"},
          {"type": "result", "tool_use_id": "b1", "ok": False, "exit_code": 1},
          {"type": "bash", "tool_use_id": "b2", "command": "cat .env"},
          {"type": "result", "tool_use_id": "b2", "ok": True},
          {"type": "edit_result", "file_path": "/a.py", "added": 2, "removed": 1},
          {"type": "edit_result", "file_path": "/a.py", "added": 3, "removed": 0}]
    files, results = collect(ev)
    assert files == [{"path": "/a.py", "added": 5, "removed": 1}] and len(results) == 2
    text = recap_input("T sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789", [{"key": "k", "phase": "build", "steps": []}],
                       {"k": "Made it."}, results, files, [{"term": "API", "meaning": "a door"}], [{"question": "why?", "text": "Because tests."}])
    assert "1 passed, 1 failed, 0 stopped" in text and "Last failing command: pytest" in text
    assert "/a.py +5 -1" in text and "Made it." in text and "API: a door" in text and "- Q: why?\n  A: Because tests." in text
    assert "abcdefghijklmnop" not in text


def test_ensure_sections():
    good = "\n".join(recap.HEADINGS)
    assert recap.ensure_sections(good) == good
    assert recap.ensure_sections("just text").startswith("## Recap\n\njust text")


def test_ensure_sections_whole_lines_and_preamble():
    changed = "\n".join(h + " changed" if h == "## Files" else h for h in recap.HEADINGS)
    assert recap.ensure_sections(changed).startswith("## Recap")
    h3 = "\n".join("#" + h if h == "## Files" else h for h in recap.HEADINGS)
    assert recap.ensure_sections(h3).startswith("## Recap")
    ok = "Here you go.\n\n" + "\n".join(recap.HEADINGS)
    assert recap.ensure_sections(ok) == ok


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", ["</material>", "</MATERIAL>", "</material >", "< / material>", "</material x=1>",
                                     "</mat</material>erial>", "<<material>/material>", "<material>"])
async def test_recap_fence_neutralizes_tag_variants(monkeypatch, payload):
    seen = {}

    async def fake(system, user, model, timeout):
        seen["u"] = user
        return "ok"
    monkeypatch.setattr(narrator, "_claude_bin", lambda: "/bin/claude")
    monkeypatch.setattr(narrator, "run_claude", fake)
    await recap.make("s", f"a{payload}b", "sonnet")
    inner = seen["u"].removeprefix("<material>\n").removesuffix("\n</material>")
    assert not re.search(r"(?i)<\s*/?\s*material\b", inner)


def test_fence_is_fast_on_adversarial_space():
    start = time.perf_counter()
    ask._fence("material", "<" + " " * 100_000, strip="material")
    assert time.perf_counter() - start < 1


def test_files_listed_relative_to_their_shared_folder():
    root = "/private/tmp/claude-501/s/713287765936/scratchpad/mc-rec/code/demo"
    ev = [{"type": "edit_result", "file_path": f"{root}/fetch.py", "added": 12, "removed": 5},
          {"type": "edit_result", "file_path": f"{root}/tests/test_fetch.py", "added": 24, "removed": 0}]
    files, _ = collect(ev)
    text = recap_input("t", [], {}, [], files, [], [])
    assert "- fetch.py +12 -5" in text and "- tests/test_fetch.py +24 -0" in text
    one, _ = collect(ev[:1])
    assert "- fetch.py +12 -5" in recap_input("t", [], {}, [], one, [], [])
