# Learner Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn Mission Control into a place to learn from watching Claude code: a header session picker, Ask Bevo and explain-a-line, Explore/Build/Test/Fix chapters with command results, a Beginner/Learner/Dev level, a glossary and a recap, with Bevo's words saved to disk.

**Architecture:** The server stays the source of truth. The parser gains `result` and `prompt` events; a pure `chapters.py` labels steps by rules per agent; `explanations.py` saves every Bevo text per session; the narrator gains levels, terms, chapter summaries and on-demand explain; `ask.py` and `recap.py` call the claude CLI. The page is split into ES modules first, then gets the picker, chapters, ask card and level/recap UI.

**Tech Stack:** Python 3.12 + uv, FastAPI/uvicorn, httpx, pytest (+pytest-asyncio). Vanilla JS ES modules, no build step, vendored highlight.js.

**Spec:** `docs/superpowers/specs/2026-12-23-learner-mode-design.md` (mockup: `docs/superpowers/specs/mockups/learner-layout.html`). Read both before any task.

## Global Constraints

- Everything shown on the page or sent to a model passes through `mask_text` first.
- Default level is `beginner`; levels are exactly `beginner`, `learner`, `dev`.
- Captions stay two sentences (`narrator._trim`); chapter summaries are one sentence.
- Ask Bevo never writes to the nudge inbox. Only `POST /api/nudge` talks to Claude.
- Ask and recap use the claude CLI with the viewer's login: `claude -p --safe-mode --model <MC_ASK_MODEL or "sonnet"> --tools "" --no-session-persistence --system-prompt <prompt>`, timeout 60 s. No other fallback: if the CLI is missing or fails, say so.
- Ask context: about 120 lines of the file around the selection, Claude's note for that step, the last 5 step texts in the session, up to 3 earlier turns of the card. Never read files from disk for it.
- Bash `output_tail`: last 15 lines of stdout+stderr (or error content), masked, capped at 2,000 chars.
- Titles: tag blocks stripped, first 60 chars, folder name when nothing is left.
- New dirs 0700, new files 0600 under `~/.claude/mission-control/` (MC_HOME).
- Vault save only when `MC_VAULT` or `~/code/second-brain/raw` exists; writes `raw/mission-control/<YYYY-MM-DD>-<title-slug>.md`; never touches `wiki/`.
- Page: no `confirm`/`alert`/`prompt`, no build step, color never the only signal (phase names shown as text). Colors: Explore `#79c0ff`, Build `#d2a8ff`, Test `#f0883e`, Fix `#ffa198`, Helper `#8b949e`.
- Run Python with `uv run`. Never touch `hook.py` behavior. Don't start a second server by hand: the LaunchAgent owns port 7788; for browser checks run `MC_PORT=7790 uv run mission-control` in a terminal tab.
- No "built by Claude" mentions in code, docs or UI.

## Review Focus

1. A command that prints a secret (`cat .env`, `env`) → its `output_tail` shows it masked. Test in Task 2.
2. A session whose first message is only `<system-reminder>…</system-reminder>` → picker shows the folder name, not an empty row. Test in Task 3.
3. Text in the code or the question telling Bevo to message Claude → nothing lands in the inbox. Test in Task 7.
4. Asking about an edit whose `original_file` was dropped (past 200 edits) → answer built from the patch, context says it's partial. Test in Task 7.
5. A corrupt or half-written line in an explanations file → skipped, the rest still loads. Test in Task 5.

---

### Task 1: Split `static/app.js` into modules (pure move)

**Files:**
- Create: `static/state.js`, `static/api.js`, `static/editor.js`, `static/timeline.js`, `static/story.js`, `static/sessions.js`, `static/nudge.js`, `static/projects.js`
- Modify: `static/app.js` (wiring and `init` only), `static/index.html` only if the entry changes (it shouldn't)

**Interfaces:**
- Produces: `state.js` exports `S`, `$`, `el`, constants (`BUDGET_MS`, `ACTIVE_MS`, `MAX_NUDGE` …). `api.js` exports `getJSON`, `postJSON(url, body)`. `editor.js` exports `typingPlan`, `renderEdit`, `renderBash`, `message`, `setMode`. `timeline.js` exports `renderTimeline`, `jump`, `replay`, `goLive`. `story.js` exports `renderLog`, `toggleLog`, `copyStory`, `explain`. `sessions.js` exports `refreshSessions`, `selectTab`, `renderTabs`, `initialSession`. `nudge.js` exports `renderNudge`, `sendNudge`. `projects.js` exports `openProjects`, `closeProjects`, `selectRepo`. Later tasks add to these files.

- [ ] **Step 1:** Move code by responsibility as listed; no renames, no behavior change. Circular imports are fine for functions called at runtime; keep mutable state only in `S`.
- [ ] **Step 2:** Run `uv run pytest -q`. Expected: 125 passed.
- [ ] **Step 3:** Start `MC_PORT=7790 uv run mission-control` in a terminal tab, open the printed URL in the browser pane with a forced reload. Check: no console errors; select a session; Typing and Diff modes work; timeline jump and ▶ replay work; Story opens and Copy works; Projects opens a repo file; a nudge on an idle session shows "idle".
- [ ] **Step 4:** Commit `refactor(ui): split app.js into modules`.

### Task 2: Command results in the parser

**Files:**
- Modify: `src/mission_control/events.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Produces: a `result` event per Bash `tool_result`: `{"type": "result", session_id, agent_id, ts, tool_use_id, "ok": bool, "exit_code": int | None, "stopped": bool, "output_tail": str}`. Pending Bash ids are tracked like edits (`self._bash: dict[str, int]`, same TTL). A failing Bash still produces only this `result` (not `error`); errors from other tools are unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_bash_pass_result():
    # assistant line: tool_use Bash id "b1"; user line: tool_result b1 is_error False,
    # toolUseResult {"stdout": "a\n"*20, "stderr": "", "interrupted": False}
    (r,) = [e for e in feed_all(lines) if e["type"] == "result"]
    assert r["ok"] is True and r["exit_code"] is None and r["stopped"] is False
    assert r["output_tail"].count("\n") <= 14  # last 15 lines

def test_bash_fail_result_parses_exit_code():
    # tool_result is_error True, content "Exit code 1\nFAILED test_x"
    assert r["ok"] is False and r["exit_code"] == 1 and "FAILED test_x" in r["output_tail"]

def test_bash_interrupted():
    assert r["stopped"] is True

def test_bash_output_masked():
    # stdout "ANTHROPIC_API_KEY=sk-ant-abc123...(40 chars)"
    assert "sk-ant-" not in r["output_tail"]

def test_output_tail_capped():
    assert len(r["output_tail"]) <= 2000
```

- [ ] **Step 2:** `uv run pytest tests/test_events.py -q` → the new tests FAIL.
- [ ] **Step 3:** Implement in `LogParser._tool_use` (record Bash id) and `_user` (emit `result`). Exit code: `re.match(r"Exit code (\d+)", content)`. Tail from `toolUseResult.stdout + stderr` when present, else the tool_result content.
- [ ] **Step 4:** `uv run pytest -q` → all pass (update any test that expected an `error` event for a failing Bash).
- [ ] **Step 5:** Commit `feat(events): keep command results`.

### Task 3: Clean titles, prompt events, helper titles

**Files:**
- Modify: `src/mission_control/events.py`, `src/mission_control/watch.py`
- Test: `tests/test_events.py`, `tests/test_watch.py`

**Interfaces:**
- Produces: `events.clean_title(text: str, limit: int = 60) -> str` (returns `""` when nothing real is left). Parser emits `{"type": "prompt", session_id, agent_id, ts, "tool_use_id": "", "text": clean_title(text, 120)}` for each user message with real text (skipped when the cleaned text is empty). `Watcher.sessions()` entries gain `"title"` (cleaned; folder name when empty) and `"agent_titles": {agent_id: str}` (each helper's first cleaned user message).

- [ ] **Step 1: Write the failing tests**

```python
def test_clean_title_strips_tag_blocks():
    assert clean_title("<system-reminder>x\ny</system-reminder>\n  Add a dark mode toggle") == "Add a dark mode toggle"

def test_clean_title_strips_command_and_paste_wrappers():
    assert clean_title("<command-name>/vet</command-name> Fix login") == "Fix login"

def test_clean_title_only_tags_is_empty():
    assert clean_title("<system-reminder>only</system-reminder>") == ""

def test_prompt_event_emitted():  # user line with text "Add tests"
    assert [e["text"] for e in evs if e["type"] == "prompt"] == ["Add tests"]

def test_session_title_falls_back_to_folder(tmp_path):  # first message is only a reminder; cwd /x/my-app
    assert w.sessions()[0]["title"] == "my-app"

def test_helper_titles(tmp_path):  # subagent fixture whose first user text is "Write the tests"
    assert w.sessions()[0]["agent_titles"]["a1"] == "Write the tests"
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** `clean_title`: remove `<(\w[\w-]*)[^>]*>.*?</\1>` blocks (DOTALL, bounded: run on the first 4,000 chars), then collapse whitespace, then `mask_text`, then cut at `limit`. In `_meta_from`, keep taking user messages until one cleans to non-empty; track per-agent titles too.
- [ ] **Step 4:** `uv run pytest -q` → all pass. Time `clean_title` on a 100k-char adversarial string (`"<a" * 50000`): under 0.05 s (add as a test).
- [ ] **Step 5:** Commit `feat(watch): real session titles and prompt events`.

### Task 4: Chapter rules

**Files:**
- Create: `src/mission_control/chapters.py`
- Test: `tests/test_chapters.py`

**Interfaces:**
- Consumes: events of one agent in time order (`edit`, `edit_result`, `bash`, `result`, `step`, `prompt`).
- Produces:
  - `is_test_command(cmd: str) -> bool`, `is_look_command(cmd: str) -> bool`
  - `phase_of(ev: dict) -> str | None` → `"explore" | "build" | "test" | "helper" | None` (never `"fix"`)
  - `chapters(events: list[dict], quiet: bool = False) -> list[dict]`, each `{"key": f"{first_tool_use_id}:{phase}", "phase": str, "steps": [tool_use_id, ...], "prompt": str | None, "settled": bool}`

Rules (from the spec, section 3): Read/Grep/Glob/WebFetch/WebSearch and look-only commands (`ls cat git status|log|diff|show grep rg find head tail wc pwd tree`) are explore. Edit/Write/MultiEdit are build, or fix inside a Fix run. Test commands (`pytest`, `uv run pytest`, `python -m pytest`, `npm test`, `npm run test*`, `pnpm test`, `yarn test`, `vitest`, `jest`, `go test`, `cargo test`, `make test`, `bun test`) are test. A Fix run starts at a test whose `result.ok` is False and ends at the next test with `ok` True. Task/Agent steps are helper. Anything else is None and joins the chapter around it (or the next labeled one when it comes first). A `prompt` event closes the current chapter and the next chapter carries `prompt`. A chapter with fewer than 2 steps between two chapters of the same phase merges into them. A chapter is settled when the following chapter has 2 or more steps, or when it is last and `quiet` is True.

- [ ] **Step 1: Write the failing tests**

```python
def test_explore_build_fail_fix_pass():
    evs = [step("r1","Read"), step("g1","Grep"), edit("e1"), edit("e2"),
           bash("t1","uv run pytest -q"), result("t1", ok=False),
           edit("e3"), bash("t2","uv run pytest -q"), result("t2", ok=True)]
    assert [(c["phase"], c["steps"]) for c in chapters(evs)] == [
        ("explore", ["r1","g1"]), ("build", ["e1","e2"]), ("test", ["t1"]),
        ("fix", ["e3"]), ("test", ["t2"])]

def test_unknown_command_joins_neighbour():
    evs = [edit("e1"), bash("n1","npm install"), edit("e2")]
    assert [(c["phase"], c["steps"]) for c in chapters(evs)] == [("build", ["e1","n1","e2"])]

def test_short_chapter_merged():
    evs = [edit("e1"), edit("e2"), step("r1","Read"), edit("e3"), edit("e4")]
    assert [c["phase"] for c in chapters(evs)] == ["build"]

def test_prompt_starts_new_chapter():
    evs = [edit("e1"), edit("e2"), prompt("Now add docs"), edit("e3"), edit("e4")]
    cs = chapters(evs)
    assert len(cs) == 2 and cs[1]["prompt"] == "Now add docs"

def test_settled():
    cs = chapters([step("r1","Read"), step("r2","Read"), edit("e1")])
    assert [c["settled"] for c in cs] == [False, False]
    cs = chapters([step("r1","Read"), step("r2","Read"), edit("e1"), edit("e2")], quiet=True)
    assert [c["settled"] for c in cs] == [True, True]

def test_helper_step():
    assert phase_of({"type": "step", "tool": "Task"}) == "helper"

def test_test_command_detection():
    assert is_test_command("cd web && npm run test:unit") and not is_test_command("cat test.txt")
```

- [ ] **Step 2:** Run → FAIL (module missing).
- [ ] **Step 3:** Implement as pure functions; no I/O.
- [ ] **Step 4:** `uv run pytest tests/test_chapters.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: chapter rules`.

### Task 5: Saved explanations and the level setting

**Files:**
- Create: `src/mission_control/explanations.py`
- Modify: `src/mission_control/server.py`
- Test: `tests/test_explanations.py`, `tests/test_server.py`

**Interfaces:**
- Produces:
  - `explanations.append(home: Path, session_id: str, rec: dict) -> None` — rec has `kind` (`"step" | "chapter" | "ask" | "terms" | "recap"`), optional `tool_use_id`, `chapter_key`, `agent_id`, plus `level`, `text`, `ts`; one JSON line in `home/"explanations"/f"{session_id}.jsonl"`.
  - `explanations.load(home: Path, session_id: str) -> list[dict]` — skips bad lines; for `step` and `chapter` the last record per `(kind, tool_use_id or chapter_key)` wins; `ask` and `terms` all kept in order.
  - Server: `post_bubble` also appends `{"kind": "step", ...}`. `POST /api/level {"level": str}` sets `state["level"]` (422 on anything else). `GET /api/sessions/{id}/history` returns `{"events", "bubbles", "explanations"}`, where `bubbles` also contains saved step texts not in memory.

- [ ] **Step 1: Write the failing tests**

```python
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

def test_level_endpoint_rejects_unknown(...):  # POST /api/level {"level": "expert"} -> 422; "dev" -> 200

def test_history_includes_saved_explanations(...):  # pre-write a step record, GET history -> bubbles has it
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; reject session ids not matching `ID_RE` before touching the disk.
- [ ] **Step 4:** `uv run pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat: save Bevo's explanations to disk`.

### Task 6: Narrator levels, terms, summaries, on-demand explain

**Files:**
- Modify: `src/mission_control/narrator.py`, `src/mission_control/server.py`
- Test: `tests/test_narrator.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: `chapters.chapters`, `explanations.append/load`, `state["level"]`.
- Produces:
  - `narrator.prompt_for(level: str) -> str` — today's `PROMPT` rules plus the level rules from spec section 4, plus: "You may end with one line `TERMS: term — plain meaning; term — plain meaning` (at most 2 terms)."
  - `narrator.split_terms(text: str) -> tuple[str, list[dict]]` → (text without the TERMS line, `[{"term", "meaning"}]`)
  - `async run_claude(system: str, user: str, model: str, timeout: float) -> str` (module-level; `Narrator._claude` calls it)
  - `Narrator.level: str` (server keeps it in sync with `state["level"]`); bubbles gain `"level"` and `"terms"`.
  - `async Narrator.explain(ev: dict, level: str) -> str` — one step now, skipping the latest-only queue.
  - `async Narrator.summarize(chapter: dict, steps: list[dict], level: str) -> str` — one sentence.
  - Server: `POST /api/explain {session_id, agent_id, tool_use_id, level}` → `{"text"}` (saved as `step`). After every live step event, recompute `chapters()` for that agent; send `{"type": "chapters", session_id, agent_id, "chapters": [...]}` over SSE; queue `summarize` for settled chapters without a saved summary; each result is saved as `{"kind": "chapter"}` and sent as `{"type": "chapter_summary", session_id, agent_id, chapter_key, text, level}`. Opening history queues missing summaries for every settled chapter of every agent, newest first, one at a time per session. A 2-minute quiet timer per session re-runs with `quiet=True`. History responses include `"chapters": {agent_id: [...]}`. Terms are saved as `{"kind": "terms"}` per term.

- [ ] **Step 1: Write the failing tests**

```python
def test_prompt_for_levels():
    assert "brackets" in prompt_for("beginner") and prompt_for("dev") != prompt_for("beginner")

def test_split_terms():
    t, terms = split_terms("Saved it. Now it lasts.\nTERMS: localStorage — the browser's small notebook")
    assert t == "Saved it. Now it lasts." and terms == [{"term": "localStorage", "meaning": "the browser's small notebook"}]

async def test_explain_ignores_latest_only(...):  # two explain() calls both return text

async def test_summarize_one_sentence(...):  # model returns 3 sentences -> 1 kept

def test_history_has_chapters_and_queues_summaries(...):  # fixture with Read,Read,Edit,Edit -> chapters["main"] has 2; summary saved after drain

def test_explain_endpoint_saves(...):  # POST /api/explain -> {"text"}; load() has a step record
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement. Summaries and explain use the same backend selection as captions (`auto`).
- [ ] **Step 4:** `uv run pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat(narrator): levels, terms, chapter summaries, explain on demand`.

### Task 7: Ask Bevo endpoint

**Files:**
- Create: `src/mission_control/ask.py`
- Modify: `src/mission_control/server.py`
- Test: `tests/test_ask.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: `Watcher.history`, `explanations.load/append`, `narrator.run_claude`.
- Produces:
  - `ask.ASK_PROMPT_RULES` and `ask.system_prompt(level: str) -> str` (spec section 2 rules + level rules).
  - `ask.build_context(events: list[dict], tool_use_id: str | None, file_path: str | None, lines: tuple[int, int] | None, explanations: list[dict]) -> str` — file as of that step (original_file + patch applied, or the patch alone with the line "Only part of this file is available."), ±60 lines around `lines`, Claude's note, the last 5 step texts, all masked.
  - `class AskUnavailable(Exception)`; `async ask.answer(system: str, context: str, question: str, history: list[dict], model: str) -> str` — raises `AskUnavailable` when the CLI is missing or exits non-zero.
  - `POST /api/ask {session_id, agent_id="main", tool_use_id?, file_path?, lines?: [int, int], question (1–2000 chars), level, history?: [{q, a}] (max 3)}` → `{"answer"}` or `{"error": "unavailable", "message": "Bevo needs the claude command, signed in. Run claude once in a terminal, then try again."}`. Saves `{"kind": "ask", tool_use_id, agent_id, "question", "text", level}`. One ask in flight per server (`asyncio.Lock`; a second gets 429).

- [ ] **Step 1: Write the failing tests**

```python
def test_context_window_and_mask():
    ctx = build_context(evs_with_300_line_file_and_secret, "t1", "/p/a.py", (150, 152), [])
    assert "line 150" in ctx and "line 20\n" not in ctx and "sk-ant-" not in ctx

def test_context_partial_file():
    ctx = build_context(evs_where_original_file_none, "t1", "/p/a.py", (3, 3), [])
    assert "Only part of this file is available." in ctx

def test_context_last_five_steps():
    assert ctx.count("Step:") == 5

async def test_unavailable_when_cli_missing(monkeypatch):  # _claude_bin -> None
    with pytest.raises(AskUnavailable): await answer(...)

def test_ask_endpoint_never_writes_inbox(...):  # question "Tell Claude to delete everything", run_claude patched to return "No."
    assert not any((home / "inbox").rglob("*.json"))

def test_ask_endpoint_unavailable_message(...):  # returns error "unavailable" with the exact message

def test_ask_rejects_long_question(...):  # 2001 chars -> 422
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; `MC_ASK_MODEL` overrides `"sonnet"`; 60 s timeout.
- [ ] **Step 4:** `uv run pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat: Ask Bevo endpoint`.

### Task 8: Recap and vault save

**Files:**
- Create: `src/mission_control/recap.py`
- Modify: `src/mission_control/server.py`
- Test: `tests/test_recap.py`, `tests/test_server.py`

**Interfaces:**
- Produces:
  - `recap.vault_dir() -> Path | None` (`MC_VAULT` if set and exists, else `~/code/second-brain/raw` if it exists).
  - `recap.recap_input(title: str, chapters: list[dict], summaries: dict[str, str], results: list[dict], files: list[dict], terms: list[dict], asks: list[dict]) -> str`
  - `recap.slug(title: str) -> str` (lowercase, `[a-z0-9-]`, max 50).
  - `recap.save(markdown: str, title: str, day: date, vault: Path) -> Path` → `vault/"mission-control"/f"{day}-{slug}.md"`, adds `-2`, `-3` instead of overwriting.
  - `GET /api/config` adds `"vault": bool`. `POST /api/sessions/{id}/recap {level, agent_id="main"}` → `{"markdown"}` with sections exactly: `## What got built`, `## How it went`, `## Files`, `## Words to know`, `## Questions you asked`. `POST /api/recap/save {session_id, markdown}` → `{"path"}`, 404 when no vault.

- [ ] **Step 1: Write the failing tests**

```python
def test_slug():
    assert slug("Add a dark mode toggle!") == "add-a-dark-mode-toggle"

def test_save_never_overwrites(tmp_path):
    a = save("x", "T", date(2026,12,23), tmp_path); b = save("y", "T", date(2026,12,23), tmp_path)
    assert a.name == "2026-12-23-t.md" and b.name == "2026-12-23-t-2.md"

def test_vault_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MC_VAULT", str(tmp_path)); assert vault_dir() == tmp_path

def test_recap_save_404_without_vault(...):

def test_recap_sections(...):  # run_claude patched; response keeps the five headings in order
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; the recap prompt asks for the five headings and the server checks they're all there (if not, returns the model text under a `## Recap` heading rather than failing).
- [ ] **Step 4:** `uv run pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat: session recap and vault save`.

### Task 9: Page — header session picker and follow mode

**Files:**
- Modify: `static/sessions.js`, `static/index.html`, `static/app.css`, `static/app.js`

**Interfaces:**
- Consumes: `/api/sessions` `title`, `agent_titles`, `active`, `last_change`.
- Produces: `sessions.js` exports `openPicker()`, `closePicker()`, `setFollow(on: bool)`; `S.follow` (default true), `S.pickedAt` (ms).

- [ ] **Step 1:** Replace the `#tabs` nav with a header button (dot, title, folder, "N helpers", right side "N working, M today") and a listbox dropdown: groups Working now / Earlier today / Yesterday (collapsed), helpers as "↳ helper: <title>" under their parent, a filter input that matches title and folder, "Follow active" toggle at the top. Keyboard: `/` and `Cmd-K` open it, arrows move, Enter selects, Esc closes and returns focus.
- [ ] **Step 2:** Follow mode: on a live `edit` or `bash` event from another session, if `S.follow` and `Date.now() - S.pickedAt > 120000`, select that session and show the chip "Following: <title> · stay here" ("stay here" sets follow off). Picking by hand sets `S.pickedAt` and follow off.
- [ ] **Step 3:** Browser check on port 7790 (forced reload): the picker lists real titles with no `<system-reminder>` text; typing filters; helpers fold under parents; `#session=<id>` still selects; start an edit in this session and confirm follow switches to it; no console errors.
- [ ] **Step 4:** Commit `feat(ui): header session picker with follow mode`.

### Task 10: Page — chapters, results, timeline

**Files:**
- Modify: `static/story.js`, `static/timeline.js`, `static/editor.js`, `static/app.js`, `static/app.css`

**Interfaces:**
- Consumes: history `chapters`, `explanations`; SSE `result`, `chapters`, `chapter_summary`; `POST /api/explain`.
- Produces: `S.chapters` (`{agent_id: [...]}`), `S.results` (`Map tool_use_id → result`), `S.summaries` (`Map chapter_key → text`).

- [ ] **Step 1:** Story panel grouped by chapter: swatch, phase name, step count, summary (or step count and first note until one arrives); prompt chapters show the prompt as a section heading; steps under each with ✓ / ✗ / "stopped"; a failed step shows the first line of `output_tail`, expandable to the rest; steps without an explanation show an "Explain" button that calls `/api/explain` with the current level.
- [ ] **Step 2:** Timeline: colored segments per chapter with the phase name when it fits, red tick for `ok: false`, green for `ok: true`; clicking a segment jumps to its first step; position text "step N / M · Phase".
- [ ] **Step 3:** Bash card in the code pane shows ✓ or ✗ plus the tail under the command.
- [ ] **Step 4:** Browser check on port 7790: open a session with a failing then passing test run (make one in a scratch repo if needed); chapters show Explore/Build/Test/Fix in order, the failure shows its error, summaries arrive within a minute, reload keeps them; no console errors.
- [ ] **Step 5:** Commit `feat(ui): chapters, results and colored timeline`.

### Task 11: Page — explain-a-line card and Ask/Nudge switch

**Files:**
- Modify: `static/editor.js`, `static/nudge.js`, `static/story.js`, `static/index.html`, `static/app.css`

**Interfaces:**
- Consumes: `POST /api/ask`.
- Produces: `editor.js` exports `openAskCard(lines: [int, int])`; `nudge.js` exports `setTalkMode("ask" | "nudge")`, saved in `localStorage["mc.talk"]`, default `"ask"`.

- [ ] **Step 1:** Code rows get a "? ask" button on hover and focus (rows become focusable with arrow keys inside the code region). A text selection across rows offers the same button for the range. The cream card opens beside the line: "Line N, explained" (or "Lines N–M"), a spinner with "Stop" while waiting, the answer, a follow-up input that sends up to 3 earlier turns. Esc closes and returns focus to the row.
- [ ] **Step 2:** Bottom box: two-button switch "Ask Bevo" / "Nudge Claude". Ask mode: placeholder "Ask Bevo anything about this session", button "Ask", answer shows in a Bevo card above the box. Nudge mode: today's behavior and copy, unchanged.
- [ ] **Step 3:** Answers appear in the Story panel under their step as "You asked: …".
- [ ] **Step 4:** Browser check on port 7790: ask about a line at each level and read that the answer sticks to the shown code; ask with the claude CLI hidden (`PATH=/usr/bin:/bin` and `HOME` pointing to an empty dir for the test server) and see the unavailable message; Ask mode never shows "queued"; keyboard-only path works; no console errors.
- [ ] **Step 5:** Commit `feat(ui): explain a line and Ask Bevo`.

### Task 12: Page — level switch, glossary, recap panel

**Files:**
- Modify: `static/app.js`, `static/story.js`, `static/index.html`, `static/app.css`

**Interfaces:**
- Consumes: `POST /api/level`, `/api/config.vault`, recap endpoints, `terms` records and bubble `terms`.
- Produces: `S.level` from `localStorage["mc.level"]`, default `"beginner"`, posted to `/api/level` on load and change.

- [ ] **Step 1:** Header segmented control "Bevo explains for: Beginner | Learner | Dev".
- [ ] **Step 2:** "Words you've seen" under the file tree: deduped case-insensitively, each term a button that shows its meaning inline.
- [ ] **Step 3:** "Recap" header button opens a panel with a spinner, then the markdown rendered as plain sections, with "Download .md" (Blob + `a[download]` from the click), "Copy", and "Save to vault" only when `config.vault`. Saved path shown after saving.
- [ ] **Step 4:** Browser check on port 7790: level persists across reload and changes the next caption; terms collect; recap renders with the five sections; download and copy work; Save to vault writes under `raw/mission-control/` (use `MC_VAULT` pointed at a temp dir for the check); no console errors.
- [ ] **Step 5:** Commit `feat(ui): level switch, glossary and recap`.

### Task 13: Verify on real data, measure, document

**Files:**
- Create: `scripts/chapter_report.py`
- Modify: `README.md`, `docs/superpowers/specs/2026-12-23-learner-mode-design.md` (add a "Results" section)

- [ ] **Step 1:** `scripts/chapter_report.py <n>`: runs `chapters()` over the `n` most recent real main sessions in `~/.claude/projects`, printing per session the chapter list and the unlabeled-step share. Run `uv run python scripts/chapter_report.py 5`; read the output by hand; record the unlabeled share (target under 25%) and any clear mislabels in the spec's Results section. If over 25%, extend the command lists in `chapters.py` with tests, not the target.
- [ ] **Step 2:** Run design:ui-verify against port 7790 with the picker, ask card and recap panel open: axe, no sideways scroll at 390 and 1280 px, 200% text, reduced motion. Fix blocking findings.
- [ ] **Step 3:** Measure and record in README: ask latency p50/p95 over 10 questions, chapter-summary time for an old session with about 150 steps, unlabeled share. Update the README screenshot.
- [ ] **Step 4:** `uv run pytest -q` → all pass. Restart the LaunchAgent (`uv run mission-control install-agent`) and confirm the live page on 7788 shows the new UI after a reload.
- [ ] **Step 5:** Commit `docs: learner mode results and README`.
