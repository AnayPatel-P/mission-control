import asyncio
import collections
import contextlib
import json
import logging
import os
import re
import secrets
import time
from datetime import date
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ask, chapters, explanations, inbox, recap, repos
from . import narrator as narrator_mod
from .mask import mask_text
from .opener import QUIET_S, AutoOpener
from .watch import Watcher

SUBAGENT_NUDGES: bool = True
STATIC = Path(__file__).resolve().parents[2] / "static"
ID_RE = r"^[A-Za-z0-9_-]{1,128}$"
QUEUE_MAX = 1000
BUBBLES_PER_SESSION = 500
PENDING_EDITS = 500
PING_SECS = 15
CHAPTER_QUIET_S = 120  # a session quiet this long settles its last chapter (spec section 7)
SUMMARIES_PER_OPEN = 20
SUMMARY_CONCURRENCY = 2  # summary model calls at once, across all sessions
STEP_TYPES = ("edit", "bash", "step")
log = logging.getLogger("mission_control.server")
Level = Literal["beginner", "learner", "dev"]


def _steps_by_id(events: list[dict]) -> dict[str, dict]:
    """Each step of one agent with what came back for it: a Bash result, an edit's patch or error."""
    out: dict[str, dict] = {}
    for e in events:
        tid, t = e.get("tool_use_id"), e.get("type")
        if not tid:
            continue
        if t in STEP_TYPES:
            out[tid] = dict(e)
        elif tid in out:
            if t == "result":
                out[tid]["result"] = e
            elif t == "error":
                out[tid]["error"] = e.get("message") or ""
            elif t == "edit_result":
                out[tid]["patch"] = e.get("patch") or []
    return out


def load_key(home: Path) -> str:
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = home / "key"
    try:
        key = path.read_text().strip()
    except OSError:
        key = ""
    if len(key) < 32:  # missing, empty or truncated: replace atomically
        key = secrets.token_urlsafe(32)
        tmp = path.with_name(f"key.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
        os.replace(tmp, path)
    os.chmod(path, 0o600)
    return key


class NudgeIn(BaseModel):
    session_id: str = Field(pattern=ID_RE)
    agent_id: str = Field("main", pattern=ID_RE)
    text: str = Field(min_length=1, max_length=inbox.MAX_TEXT)


def create_app(
    home: Path,
    projects: Path,
    port: int,
    narrator_backend: str | None = None,
    narrator_client: httpx.AsyncClient | None = None,
    code_root: Path | None = None,
    open_page: Callable[[str], None] | None = None,
    open_quiet_s: float = QUIET_S,
    chapter_quiet_s: float = CHAPTER_QUIET_S,
) -> FastAPI:
    home, projects = Path(home), Path(projects)
    key = load_key(home)
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    clients: set[asyncio.Queue] = set()
    bubbles: dict[str, collections.deque] = {}
    edits: collections.OrderedDict[str, dict] = collections.OrderedDict()
    state = {"live": False, "level": "beginner"}

    def fan_out(msg: dict) -> None:
        for q in list(clients):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                with contextlib.suppress(asyncio.QueueEmpty, asyncio.QueueFull):
                    q.get_nowait()  # slow client: drop its oldest message
                    q.put_nowait(msg)

    def save(sid: str, rec: dict) -> None:
        try:
            explanations.append(home, sid, {**rec, "ts": time.time()})
        except (OSError, ValueError):
            pass  # saving is best effort; what is live still goes out

    def save_terms(sid: str, terms: list[dict], base: dict) -> None:
        for t in terms:
            save(sid, {**base, "kind": "terms", "term": t["term"], "meaning": t["meaning"],
                       "text": f"{t['term']} — {t['meaning']}"})

    async def post_bubble(b: dict) -> None:
        b = {**b, "text": mask_text(b["text"]), "level": b.get("level") or state["level"],
             "terms": [{"term": mask_text(t["term"]), "meaning": mask_text(t["meaning"])} for t in b.get("terms") or []]}
        bubbles.setdefault(b["session_id"], collections.deque(maxlen=BUBBLES_PER_SESSION)).append(b)
        base = {"tool_use_id": b.get("tool_use_id"), "agent_id": b.get("agent_id"), "level": b["level"]}
        save(b["session_id"], {**base, "kind": "step", "text": b["text"], "source": b.get("source")})
        save_terms(b["session_id"], b["terms"], base)
        fan_out(b)

    narrator = narrator_mod.Narrator(post_bubble, backend=narrator_backend, client=narrator_client)

    opener = (
        AutoOpener(lambda sid: f"http://127.0.0.1:{port}/?key={key}#session={sid}", lambda: len(clients), launch=open_page, quiet_s=open_quiet_s)
        if open_page
        else None
    )

    # Chapters: worked out per agent on every live step; summaries run one at a time per session.
    chapter_done: dict[str, set] = {}       # session -> chapter keys with a saved summary
    settled_seen: dict[tuple, set] = {}     # (session, agent) -> settled keys already handled live
    live_count: dict[tuple, int] = {}       # (session, agent) -> events seen live before its first compute
    computing: dict[tuple, asyncio.Task] = {}
    again: dict[tuple, bool] = {}           # (session, agent) -> recompute once more after this one (quiet?)
    # Per app, not module level: an asyncio.Semaphore binds to one event loop.
    summary_slots = asyncio.Semaphore(SUMMARY_CONCURRENCY)
    summary_jobs: dict[str, collections.deque] = {}
    summary_tasks: dict[str, asyncio.Task] = {}
    queued: set[tuple] = set()              # (session, chapter key) waiting or running
    quiet_timers: dict[str, asyncio.TimerHandle] = {}
    quiet_agents: dict[str, set] = {}
    dirty: set[tuple] = set()

    def done_keys(sid: str) -> set:
        if sid not in chapter_done:
            chapter_done[sid] = {r["chapter_key"] for r in explanations.load(home, sid)
                                 if r.get("kind") == "chapter" and r.get("chapter_key")}
        return chapter_done[sid]

    async def summary_worker(sid: str) -> None:
        try:
            while summary_jobs.get(sid):
                aid, ch = summary_jobs[sid].popleft()
                try:
                    if ch["key"] in done_keys(sid):
                        continue
                    by_id = _steps_by_id(watcher.agent_events(sid, aid))
                    steps = [by_id[t] for t in ch["steps"] if t in by_id]
                    if not steps:
                        continue  # the session's log is gone: nothing to sum up
                    level = state["level"]
                    async with summary_slots:
                        text = mask_text(await narrator.summarize(ch, steps, level))
                    if not text:
                        continue  # model failed: the page keeps the step count and first note
                    save(sid, {"kind": "chapter", "chapter_key": ch["key"], "agent_id": aid,
                               "level": level, "text": text})
                    done_keys(sid).add(ch["key"])
                    fan_out({"type": "chapter_summary", "session_id": sid, "agent_id": aid,
                             "chapter_key": ch["key"], "text": text, "level": level})
                except Exception:
                    log.exception("chapter summary failed")
                finally:
                    queued.discard((sid, ch["key"]))
        finally:
            summary_tasks.pop(sid, None)
            summary_jobs.pop(sid, None)

    def queue_summaries(sid: str, jobs: list[tuple[str, dict]]) -> None:
        """jobs: (agent, chapter), already newest first. Skips saved, queued and unsettled ones."""
        fresh = [(a, c) for a, c in jobs
                 if c["settled"] and c["key"] not in done_keys(sid) and (sid, c["key"]) not in queued]
        for a, c in fresh[:SUMMARIES_PER_OPEN]:
            queued.add((sid, c["key"]))
            summary_jobs.setdefault(sid, collections.deque()).append((a, c))
        if summary_jobs.get(sid) and sid not in summary_tasks:
            summary_tasks[sid] = asyncio.create_task(summary_worker(sid))

    def _compute(evs: list[dict], base: list[dict] | None, quiet: bool) -> tuple[list[dict], set | None]:
        chs = chapters.chapters(evs, quiet=quiet)
        seed = None if base is None else {c["key"] for c in chapters.chapters(base) if c["settled"]}
        return chs, seed

    async def compute_loop(key: tuple, quiet: bool) -> None:
        sid, aid = key
        try:
            while True:
                evs = watcher.agent_events(sid, aid)  # a copy, taken on the loop
                base = None
                if key not in settled_seen:  # first live compute: what was settled before startup is old
                    base = evs[:max(0, len(evs) - live_count.get(key, 0))]
                try:
                    chs, seed = await asyncio.to_thread(_compute, evs, base, quiet)
                except Exception:
                    log.exception("chapters failed")
                else:
                    if seed is not None and key not in settled_seen:
                        settled_seen[key] = seed
                        live_count.pop(key, None)
                    fan_out({"type": "chapters", "session_id": sid, "agent_id": aid, "chapters": chs})
                    seen = settled_seen.setdefault(key, set())
                    new = [c for c in chs if c["settled"] and c["key"] not in seen]
                    seen.update(c["key"] for c in new)
                    queue_summaries(sid, [(aid, c) for c in reversed(new)])
                if key not in again:
                    return
                quiet = again.pop(key)
        finally:
            computing.pop(key, None)

    def recompute(sid: str, aid: str, quiet: bool = False) -> None:
        """At most one compute per agent at a time; steps arriving meanwhile get one more run after it."""
        key = (sid, aid)
        if key in computing:
            again[key] = again.get(key, False) or quiet
        else:
            computing[key] = asyncio.create_task(compute_loop(key, quiet))

    def flush() -> None:
        jobs = list(dirty)
        dirty.clear()
        for sid, aid in jobs:
            recompute(sid, aid)

    def quiet_fire(sid: str) -> None:
        quiet_timers.pop(sid, None)
        for aid in quiet_agents.pop(sid, set()):
            recompute(sid, aid, quiet=True)

    def chapter_event(ev: dict) -> None:
        sid, aid = ev["session_id"], ev.get("agent_id") or "main"
        loop = asyncio.get_running_loop()
        if not dirty:
            loop.call_soon(flush)  # one recompute per agent per batch of new lines
        dirty.add((sid, aid))
        if ev["type"] in STEP_TYPES:
            if sid in quiet_timers:
                quiet_timers[sid].cancel()
            quiet_agents.setdefault(sid, set()).add(aid)
            quiet_timers[sid] = loop.call_later(chapter_quiet_s, quiet_fire, sid)

    def on_event(ev: dict) -> None:
        fan_out(ev)
        if state["live"]:
            key = (ev["session_id"], ev.get("agent_id") or "main")
            if key not in settled_seen:
                live_count[key] = live_count.get(key, 0) + 1
            if ev["type"] in (*STEP_TYPES, "result", "prompt"):
                chapter_event(ev)
        if opener and state["live"] and ev["type"] in ("edit", "edit_result"):
            opener.maybe_open(ev["session_id"])
        tid = ev.get("tool_use_id")
        if ev["type"] == "edit" and tid:
            edits[tid] = ev
            while len(edits) > PENDING_EDITS:
                edits.popitem(last=False)
        elif ev["type"] == "edit_result" and tid:
            src = edits.pop(tid, None)
            if not state["live"]:
                return  # history replay on startup is not narrated
            merged = dict(ev)
            if src:
                merged["note"], merged["kind"] = src.get("note"), src.get("kind")
            narrator.submit(merged)
        elif ev["type"] in ("bash", "step") and tid and state["live"]:
            narrator.submit(ev)

    watcher = Watcher(projects, on_event)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        watcher.scan()
        state["live"] = True
        task = asyncio.create_task(watcher.run())
        try:
            yield
        finally:
            task.cancel()
            for h in quiet_timers.values():
                h.cancel()
            quiet_timers.clear()
            workers = [task, *summary_tasks.values(), *computing.values()]
            for t in workers:
                t.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            await narrator.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        supplied = request.query_params.get("key")
        from_query = supplied is not None
        supplied = supplied if from_query else request.cookies.get("mc_key", "")
        if not supplied or not secrets.compare_digest(supplied.encode(), key.encode()):
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        if request.method == "POST" and request.headers.get("origin") not in origins:
            return JSONResponse({"detail": "bad origin"}, status_code=403)
        if from_query and request.method == "GET":
            rest = [(k, v) for k, v in request.query_params.multi_items() if k != "key"]
            resp = RedirectResponse(request.url.path + (f"?{urlencode(rest)}" if rest else ""), status_code=303)
        else:
            resp = await call_next(request)
        if from_query:
            resp.set_cookie("mc_key", key, httponly=True, samesite="strict")
        # Revalidate every time (a cheap 304 when unchanged), so an update shows on the next reload.
        resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/config")
    async def config():
        return {"subagent_nudges": SUBAGENT_NUDGES, "vault": recap.vault_dir() is not None}

    @app.get("/api/sessions")
    async def sessions():
        return watcher.sessions()

    @app.get("/api/sessions/{session_id}/history")
    async def history(session_id: str):
        if not re.fullmatch(ID_RE, session_id):
            raise HTTPException(422)
        live = list(bubbles.get(session_id, []))
        seen = {b.get("tool_use_id") for b in live if b.get("tool_use_id")}
        saved = explanations.load(home, session_id)
        old = [
            {"type": "bubble", "session_id": session_id, "agent_id": r.get("agent_id"),
             "tool_use_id": r.get("tool_use_id"), "text": r.get("text", ""), "source": r.get("source")}
            for r in saved
            if r.get("kind") == "step" and r.get("tool_use_id") and r["tool_use_id"] not in seen and r.get("text")
        ]
        events = watcher.history(session_id)
        info = next((s for s in watcher.sessions() if s["id"] == session_id), None)
        per = {aid: watcher.agent_events(session_id, aid) for aid in (info["agents"] if info else [])}
        quiet = not (info and info["active"])  # quiet for 2 minutes: the last chapter is settled too
        chs = await asyncio.to_thread(lambda: {a: chapters.chapters(e, quiet=quiet) for a, e in per.items()})
        ts = {e["tool_use_id"]: e.get("ts") or "" for e in events if e.get("tool_use_id")}
        jobs = sorted(((a, c) for a, cs in chs.items() for c in cs), key=lambda j: ts.get(j[1]["steps"][-1], ""),
                      reverse=True)
        chapter_done.setdefault(session_id, set()).update(
            r["chapter_key"] for r in saved if r.get("kind") == "chapter" and r.get("chapter_key"))
        queue_summaries(session_id, jobs)
        return {"events": events, "bubbles": old + live, "explanations": saved, "chapters": chs}

    class LevelBody(BaseModel):
        level: Level

    @app.post("/api/level")
    async def set_level(body: LevelBody):
        state["level"] = narrator.level = body.level
        return {"level": body.level}

    class ExplainIn(BaseModel):
        session_id: str = Field(pattern=ID_RE)
        agent_id: str = Field("main", pattern=ID_RE)
        tool_use_id: str = Field(pattern=ID_RE)
        level: Level

    @app.post("/api/explain")
    async def explain(body: ExplainIn):
        step = _steps_by_id(watcher.agent_events(body.session_id, body.agent_id)).get(body.tool_use_id)
        if step is None:
            raise HTTPException(404)
        saved = await asyncio.to_thread(explanations.load, home, body.session_id)
        done = [r for r in saved if r.get("kind") == "step" and r.get("tool_use_id") == body.tool_use_id
                and r.get("level") == body.level and r.get("text")]
        if done:  # already explained at this level: no model call
            return {"text": done[-1]["text"], "terms": [
                {"term": r.get("term", ""), "meaning": r.get("meaning", "")} for r in saved
                if r.get("kind") == "terms" and r.get("tool_use_id") == body.tool_use_id and r.get("level") == body.level]}
        if step["type"] == "edit" and "patch" not in step:  # the edit's result was not logged: use what it asked for
            step["patch"] = [{"lines": [f"-{x}" for x in (step.get("old_text") or "").split("\n") if x]
                              + [f"+{x}" for x in (step.get("new_text") or "").split("\n") if x]}]
        terms: list[dict] = []
        async with explain_slots:
            text = mask_text(await narrator.explain(step, body.level, terms))
        if not text:
            raise HTTPException(503, "Bevo couldn't explain this step right now.")
        terms = [{"term": mask_text(t["term"]), "meaning": mask_text(t["meaning"])} for t in terms]
        base = {"tool_use_id": body.tool_use_id, "agent_id": body.agent_id, "level": body.level}
        save(body.session_id, {**base, "kind": "step", "text": text, "source": "model"})
        save_terms(body.session_id, terms, base)
        return {"text": text, "terms": terms}

    class AskTurn(BaseModel):
        q: str = Field(max_length=2000)
        a: str = Field(max_length=4000)

    class AskIn(BaseModel):
        session_id: str = Field(pattern=ID_RE)
        agent_id: str = Field("main", pattern=ID_RE)
        tool_use_id: str | None = Field(None, pattern=ID_RE)
        file_path: str | None = Field(None, max_length=1000)
        lines: tuple[int, int] | None = None
        question: str = Field(min_length=1, max_length=2000)
        level: Level
        history: list[AskTurn] = Field(default_factory=list, max_length=3)

    ask_lock = asyncio.Lock()  # per app: one ask in flight
    recap_lock = asyncio.Lock()  # and one recap
    explain_slots = asyncio.Semaphore(SUMMARY_CONCURRENCY)  # extra Explain clicks queue

    @app.post("/api/ask")
    async def ask_bevo(body: AskIn, request: Request):
        if ask_lock.locked():
            raise HTTPException(429, "Bevo is answering another question.")
        async with ask_lock:
            events = await asyncio.to_thread(watcher.agent_events, body.session_id, body.agent_id)
            saved = await asyncio.to_thread(explanations.load, home, body.session_id)
            context = ask.build_context(events, body.tool_use_id, body.file_path, body.lines, saved)
            job = asyncio.create_task(ask.answer(ask.system_prompt(body.level), context, body.question,
                                                 [t.model_dump() for t in body.history], ask.model()))
            # The body is read, so the next message is the disconnect (the viewer pressed Stop).
            # request.is_disconnected() never sees it behind the guard middleware.
            gone = asyncio.create_task(request.receive())
            try:
                while True:
                    await asyncio.wait([job, gone], return_when=asyncio.FIRST_COMPLETED)
                    if not gone.done():
                        break
                    if gone.result()["type"] == "http.disconnect":
                        return Response(status_code=204)  # nothing to save
                    gone = asyncio.create_task(request.receive())  # anything else: keep waiting
            finally:
                gone.cancel()
                job.cancel()  # no-op once it has finished
                await asyncio.wait([job, gone])  # run_claude kills the process before the lock is freed
            try:
                text = job.result()
            except ask.AskUnavailable:
                return {"error": "unavailable", "message": ask.UNAVAILABLE}
            except ask.AskTimeout:
                return {"error": "timeout", "message": ask.TIMED_OUT}
            text, found = narrator_mod.split_terms(mask_text(text))
            terms = [{"term": mask_text(t["term"]), "meaning": mask_text(t["meaning"])} for t in found]
            base = {"tool_use_id": body.tool_use_id, "agent_id": body.agent_id, "level": body.level}
            save(body.session_id, {**base, "kind": "ask", "question": body.question, "text": text})
            save_terms(body.session_id, terms, base)
            return {"answer": text, "terms": terms}

    class RecapIn(BaseModel):
        level: Level
        agent_id: str = Field("main", pattern=ID_RE)

    def _title(session_id: str) -> str:
        return next((s["title"] for s in watcher.sessions() if s["id"] == session_id), session_id)

    @app.post("/api/sessions/{session_id}/recap")
    async def make_recap(session_id: str, body: RecapIn):
        if not re.fullmatch(ID_RE, session_id):
            raise HTTPException(404)
        if recap_lock.locked():
            return JSONResponse({"error": "busy", "message": "Bevo is already writing a recap."}, status_code=429)
        async with recap_lock:
            return await write_recap(session_id, body)

    async def write_recap(session_id: str, body: RecapIn):
        events = await asyncio.to_thread(watcher.agent_events, session_id, body.agent_id)
        if not events:
            raise HTTPException(404)
        saved = await asyncio.to_thread(explanations.load, home, session_id)
        chs = await asyncio.to_thread(chapters.chapters, events)
        summaries = {r["chapter_key"]: r["text"] for r in saved
                     if r.get("kind") == "chapter" and r.get("chapter_key") and r.get("text")}
        mine = [r for r in saved if (r.get("agent_id") or "main") == body.agent_id]
        terms = list({r["term"]: r for r in mine if r.get("kind") == "terms" and r.get("term")}.values())
        asks = [r for r in mine if r.get("kind") == "ask" and r.get("question")]
        files, results = recap.collect(events)
        material = recap.recap_input(_title(session_id), chs, summaries, results, files, terms, asks)
        try:
            md = await recap.make(recap.system_prompt(body.level), material, ask.model())
        except ask.AskUnavailable:
            return {"error": "unavailable", "message": ask.UNAVAILABLE}
        except ask.AskTimeout:
            return {"error": "timeout", "message": ask.TIMED_OUT}
        return {"markdown": md}

    class RecapSaveIn(BaseModel):
        session_id: str = Field(pattern=ID_RE)
        markdown: str

    @app.post("/api/recap/save")
    async def save_recap(body: RecapSaveIn):
        vault = recap.vault_dir()
        if vault is None:
            raise HTTPException(404, "No vault found.")
        if len(body.markdown.encode("utf-8")) > recap.MAX_MD:
            raise HTTPException(422, "Recap is too long.")
        path = await asyncio.to_thread(recap.save, body.markdown, _title(body.session_id), date.today(), vault)
        return {"path": str(path)}

    def repo_path(repo_id: str) -> Path:
        if code_root is None or not re.match(repos.REPO_RE, repo_id):
            raise HTTPException(404)
        for r in repos.list_repos(Path(code_root)):
            if r["id"] == repo_id:
                return Path(r["path"])
        raise HTTPException(404)

    @app.get("/api/repos")
    async def repo_list():
        return repos.list_repos(Path(code_root)) if code_root else []

    @app.get("/api/repos/{repo_id}/files")
    async def repo_files(repo_id: str):
        return {"files": await asyncio.to_thread(repos.list_files, repo_path(repo_id))}

    @app.get("/api/repos/{repo_id}/file")
    async def repo_file(repo_id: str, path: str):
        try:
            return await asyncio.to_thread(repos.read_file, repo_path(repo_id), path)
        except (FileNotFoundError, OSError):
            raise HTTPException(404)

    @app.get("/api/stream")
    async def stream():
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)

        async def gen():
            clients.add(q)
            if opener:
                opener.page_event()
            try:
                while True:
                    try:
                        msg = await asyncio.wait_for(q.get(), PING_SECS)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    yield f"data: {json.dumps(msg)}\n\n"
            finally:
                clients.discard(q)
                if opener:
                    opener.page_event()

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/seen")
    async def seen():
        if opener:
            opener.seen()
        return {"ok": True}

    @app.post("/api/nudge")
    async def nudge(body: NudgeIn):
        active = any(s["id"] == body.session_id and s["active"] for s in watcher.sessions())
        if not active or (home / "stopped" / body.session_id).exists():  # the hook marks a finished turn
            return {"status": "idle"}
        n = inbox.enqueue(home, body.session_id, body.agent_id, body.text)
        return {"id": n["id"], "status": "queued"}

    @app.get("/api/nudge/{nudge_id}")
    async def nudge_status(nudge_id: str, session_id: str = ""):
        if not re.fullmatch(ID_RE, nudge_id) or not re.fullmatch(ID_RE, session_id):
            raise HTTPException(404)
        return {"status": inbox.status(home, nudge_id, session_id, time.time())}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
