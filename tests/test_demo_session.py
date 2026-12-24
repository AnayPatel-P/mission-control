import runpy
import subprocess
import sys
from pathlib import Path

from mission_control.chapters import chapters
from mission_control.events import LogParser

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "demo_session.py"


def test_demo_session_parses_into_the_story_and_its_tests_pass(tmp_path):
    log = runpy.run_path(str(SCRIPT))["build"](tmp_path)
    parser = LogParser(log.stem, "main")
    events = [e for line in log.read_text().splitlines() for e in parser.feed(line)]

    assert [e["text"] for e in events if e["type"] == "prompt"] == ["Add retries to fetch and prove they work"]
    steps = [e for e in events if e["type"] in ("step", "edit", "bash")]
    assert [e.get("tool") or e.get("kind") or e["command"] for e in steps] == [
        "Read", "Edit", "Write", "uv run pytest -q", "Edit", "Edit", "uv run pytest -q",
        'git commit -m "retry on network errors"']
    assert [e["ok"] for e in events if e["type"] == "result"] == [False, True, True]
    assert [e["added"] > 0 for e in events if e["type"] == "edit_result"] == [True] * 4
    assert "AssertionError" in next(e for e in events if e["type"] == "result")["output_tail"]
    assert [c["phase"] for c in chapters(events, quiet=True)] == ["explore", "build", "test", "fix", "test", "run"]

    demo = tmp_path / "code" / "demo"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=demo, check=True,
                   capture_output=True)
