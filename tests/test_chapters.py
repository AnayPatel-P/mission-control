from mission_control.chapters import chapters, is_look_command, is_test_command, phase_of


def step(tid, tool="Read"):
    return {"type": "step", "tool_use_id": tid, "tool": tool, "detail": "", "note": ""}


def edit(tid, kind="Edit"):
    return {"type": "edit", "tool_use_id": tid, "kind": kind, "file_path": "a.py", "note": ""}


def bash(tid, command):
    return {"type": "bash", "tool_use_id": tid, "command": command, "note": ""}


def result(tid, ok=True):
    return {"type": "result", "tool_use_id": tid, "ok": ok, "exit_code": 0 if ok else 1,
            "stopped": False, "output_tail": ""}


def prompt(text):
    return {"type": "prompt", "tool_use_id": "", "text": text}


def shape(evs):
    return [(c["phase"], c["steps"]) for c in chapters(evs)]


def test_explore_build_fail_fix_pass():
    evs = [step("r1", "Read"), step("g1", "Grep"), edit("e1"), edit("e2"),
           bash("t1", "uv run pytest -q"), result("t1", ok=False),
           edit("e3"), bash("t2", "uv run pytest -q"), result("t2", ok=True)]
    assert shape(evs) == [
        ("explore", ["r1", "g1"]), ("build", ["e1", "e2"]), ("test", ["t1"]),
        ("fix", ["e3"]), ("test", ["t2"])]


def test_unknown_command_joins_neighbour():
    evs = [edit("e1"), bash("n1", "npm install"), edit("e2")]
    assert shape(evs) == [("build", ["e1", "n1", "e2"])]


def test_leading_unknown_joins_next():
    cs = chapters([bash("n1", "npm install"), edit("e1"), edit("e2")])
    assert [(c["phase"], c["steps"], c["key"]) for c in cs] == [("build", ["n1", "e1", "e2"], "n1:build")]


def test_short_chapter_merged():
    evs = [edit("e1"), edit("e2"), step("r1", "Read"), edit("e3"), edit("e4")]
    assert [c["phase"] for c in chapters(evs)] == ["build"]


def test_prompt_starts_new_chapter():
    evs = [edit("e1"), edit("e2"), prompt("Now add docs"), edit("e3"), edit("e4")]
    cs = chapters(evs)
    assert len(cs) == 2 and cs[1]["prompt"] == "Now add docs" and cs[0]["prompt"] is None


def test_ignored_prompts_do_not_break():
    evs = [edit("e1"), prompt("[Request interrupted by user]"), edit("e2"),
           prompt("This session is being continued from a previous conversation..."), edit("e3")]
    assert shape(evs) == [("build", ["e1", "e2", "e3"])]


def test_settled():
    cs = chapters([step("r1", "Read"), step("r2", "Read"), edit("e1")])
    assert [c["settled"] for c in cs] == [False, False]
    cs = chapters([step("r1", "Read"), step("r2", "Read"), edit("e1"), edit("e2")], quiet=True)
    assert [c["settled"] for c in cs] == [True, True]


def test_helper_step():
    assert phase_of({"type": "step", "tool": "Task"}) == "helper"
    assert phase_of({"type": "step", "tool": "Agent"}) == "helper"
    assert phase_of({"type": "edit"}) == "build"
    assert phase_of({"type": "result"}) is None


def test_test_without_result_does_not_start_fix():
    evs = [bash("t1", "pytest"), edit("e1"), edit("e2")]
    assert shape(evs) == [("test", ["t1"]), ("build", ["e1", "e2"])]


def test_test_command_detection():
    assert is_test_command("cd web && npm run test:unit") and not is_test_command("cat test.txt")
    for c in ["pytest", "uv run pytest -q", "python -m pytest x", "npm test", "pnpm test", "yarn test",
              "vitest run", "jest", "go test ./...", "cargo test", "make test", "bun test",
              "FOO=1 pytest | tail -5"]:
        assert is_test_command(c), c


def test_look_command_detection():
    for c in ["ls -la", "cd src && cat a.py", "git status", "git log --oneline | head", "FOO=1 grep x y"]:
        assert is_look_command(c), c
    for c in ["git commit -m x", "ls && rm a", "cat a > b", "npm install", "make build"]:
        assert not is_look_command(c), c


def test_real_compound_shapes():
    assert phase_of(bash("a", "cd /a && cat x; echo ---; sed -n 1,40p y")) == "explore"
    assert phase_of(bash("a", "grep -n foo src/*.py 2>/dev/null | head -20")) == "explore"
    assert phase_of(bash("a", "sed -i '' s/a/b/ f")) == "build"
    assert phase_of(bash("a", "echo hi > out.txt")) == "build"
    assert phase_of(bash("a", "set -e\ncd /a\nls")) == "explore"
    assert phase_of(bash("a", "FOO=1; git -C x log --oneline 2>&1 | head")) == "explore"
    assert phase_of(bash("a", "git branch -D x")) is None
    assert phase_of(bash("a", "for f in *; do cat $f; done")) is None


def test_all_unlabeled_segment_is_other():
    assert shape([bash("n1", "npm install"), bash("n2", "make build")]) == [("other", ["n1", "n2"])]


def test_bash_writes_are_build():
    assert phase_of(bash("a", "cat > a.py <<'EOF'\nx\nEOF")) == "build"
    assert phase_of(bash("a", "cd /a && sed -i '' s/x/y/ f && grep y f")) == "build"
    assert phase_of(bash("a", "python3 - <<'EOF'\nprint(1)\nEOF")) is None
    assert phase_of(bash("a", "python3 - <<'EOF'\nif a > b: cp()\nEOF")) is None
    assert phase_of(bash("a", "mkdir -p out && cp a out/")) == "build"
    assert phase_of(bash("a", "ls 2>/dev/null; echo x | tee out.txt")) == "build"
    assert phase_of(bash("a", "uv run pytest > log.txt")) == "test"
    assert phase_of(bash("a", "curl -s x")) is None


def test_bash_write_after_failed_test_is_fix():
    evs = [bash("t1", "pytest"), result("t1", ok=False), bash("w1", "sed -i '' s/a/b/ f.py"), edit("e1")]
    assert shape(evs) == [("test", ["t1"]), ("fix", ["w1", "e1"])]
