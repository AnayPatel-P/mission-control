"""Write a small made-up project and one Claude Code session log about it, for the README screenshot.

    uv run python scripts/demo_session.py OUT_DIR

Creates OUT_DIR/code/demo (the project) and OUT_DIR/projects/-demo/<uuid>.jsonl (the session).
"""
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

GAP_SECS = 4

FETCH_V1 = '''import urllib.request


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.read().decode()


def fetch(url, opener=get):
    return opener(url)
'''

OLD_1 = '''def fetch(url, opener=get):
    return opener(url)
'''
NEW_1 = '''def fetch(url, opener=get, retries=3, delay=0.5):
    for attempt in range(retries + 1):
        try:
            return opener(url)
        except OSError:
            return None
'''

OLD_2 = '''        except OSError:
            return None
'''
NEW_2 = '''        except OSError:
            if attempt == retries:
                raise
            time.sleep(delay * 2**attempt)
'''

OLD_IMPORT = "import urllib.request\n"
NEW_IMPORT = "import time\nimport urllib.request\n"

TESTS = '''import pytest

from fetch import fetch


def flaky(failures):
    calls = []

    def opener(url):
        calls.append(url)
        if len(calls) <= failures:
            raise ConnectionError("network down")
        return "ok"

    return opener


def test_retries_until_it_works():
    assert fetch("u", opener=flaky(2), delay=0) == "ok"


def test_gives_up_after_the_last_retry():
    with pytest.raises(ConnectionError):
        fetch("u", opener=flaky(9), delay=0)
'''

FAILED = '''FF                                                                       [100%]
>       assert fetch("u", opener=flaky(2), delay=0) == "ok"
E       AssertionError: assert None == 'ok'
tests/test_fetch.py:20: AssertionError
FAILED tests/test_fetch.py::test_retries_until_it_works - AssertionError: assert None == 'ok'
FAILED tests/test_fetch.py::test_gives_up_after_the_last_retry - Failed: DID NOT RAISE ConnectionError
2 failed in 0.03s'''

PASSED = '''..                                                                       [100%]
2 passed in 0.01s'''


def apply(text: str, old: str, new: str) -> tuple[str, list[dict]]:
    """One replacement and its structuredPatch hunk, with three lines of context."""
    before, after = text.split(old, 1)
    head, tail = before.split("\n")[:-1][-3:], after.split("\n")[:-1][:3]
    removed, added = old.rstrip("\n").split("\n"), new.rstrip("\n").split("\n")
    start = before.count("\n") - len(head) + 1
    hunk = {
        "oldStart": start, "oldLines": len(head) + len(removed) + len(tail),
        "newStart": start, "newLines": len(head) + len(added) + len(tail),
        "lines": [" " + x for x in head] + ["-" + x for x in removed] + ["+" + x for x in added]
                 + [" " + x for x in tail],
    }
    return before + new + after, [hunk]


def build(out: Path) -> Path:
    out = out.resolve()
    project = out / "code" / "demo"
    (project / "tests").mkdir(parents=True, exist_ok=True)
    fetch_py, test_py = str(project / "fetch.py"), str(project / "tests" / "test_fetch.py")
    session = str(uuid.uuid4())
    lines: list[dict] = []

    def add(kind: str, content, **extra) -> None:
        lines.append({"parentUuid": lines[-1]["uuid"] if lines else None, "isSidechain": False,
                      "type": kind, "message": {"role": kind, "content": content}, "uuid": str(uuid.uuid4()),
                      "userType": "external", "cwd": str(project), "sessionId": session, "gitBranch": "main",
                      **extra})

    def call(note: str, name: str, inp: dict, result: str, extra, error: bool = False) -> None:
        tid = f"toolu_{uuid.uuid4().hex[:24]}"
        add("assistant", [{"type": "text", "text": note}])
        add("assistant", [{"type": "tool_use", "id": tid, "name": name, "input": inp}])
        block = {"tool_use_id": tid, "type": "tool_result", "content": result}
        if name == "Bash":
            block["is_error"] = error
        add("user", [block], toolUseResult=extra)

    def edit(note: str, text: str, old: str, new: str) -> str:
        after, patch = apply(text, old, new)
        call(note, "Edit", {"file_path": fetch_py, "old_string": old, "new_string": new, "replace_all": False},
             f"The file {fetch_py} has been updated.",
             {"filePath": fetch_py, "oldString": old, "newString": new, "originalFile": text,
              "structuredPatch": patch, "userModified": False, "replaceAll": False})
        return after

    def bash(note: str, command: str, output: str, error: bool = False) -> None:
        result = f"Exit code 1\n{output}" if error else output
        extra = f"Error: {result}" if error else {
            "stdout": output, "stderr": "", "interrupted": False, "isImage": False, "noOutputExpected": False}
        call(note, "Bash", {"command": command}, result, extra, error)

    add("user", "Add retries to fetch and prove they work")
    call("First I'll read fetch.py to see how it downloads today.", "Read", {"file_path": fetch_py}, FETCH_V1,
         {"type": "text", "file": {"filePath": fetch_py, "content": FETCH_V1}})
    text = edit("fetch gives up on the first network error, so I'll wrap it in a retry loop.",
                FETCH_V1, OLD_1, NEW_1)
    call("Now a test with a fake network that fails a few times before it answers.", "Write",
         {"file_path": test_py, "content": TESTS}, f"File created successfully at: {test_py}",
         {"type": "create", "filePath": test_py, "content": TESTS, "structuredPatch": [],
          "originalFile": None, "userModified": False})
    bash("Running the tests to see if the retries work.", "uv run pytest -q", FAILED, error=True)
    text = edit("The loop returns None on the first failure. It should wait, try again, and raise at the end.",
                text, OLD_2, NEW_2)
    text = edit("The wait uses time.sleep, so time needs importing.", text, OLD_IMPORT, NEW_IMPORT)
    bash("Running the tests again.", "uv run pytest -q", PASSED)
    bash("Both pass, so I'll commit.", 'git commit -m "retry on network errors"',
         "[main 3f2a9c1] retry on network errors\n 2 files changed, 34 insertions(+), 1 deletion(-)")

    start = datetime.now(timezone.utc) - timedelta(seconds=GAP_SECS * (len(lines) - 1))
    for i, line in enumerate(lines):
        line["timestamp"] = (start + timedelta(seconds=GAP_SECS * i)).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    Path(fetch_py).write_text(text)
    Path(test_py).write_text(TESTS)
    (project / "conftest.py").write_text("")  # lets the tests import fetch.py
    log = out / "projects" / "-demo" / f"{session}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return log


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(build(Path(sys.argv[1])))
