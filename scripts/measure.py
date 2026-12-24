"""Time Ask Bevo and chapter summaries against a running server.

    uv run python scripts/measure.py --url http://127.0.0.1:7790 --key KEY [--session ID]

Makes real model calls, and the server saves the answers like any other.
"""
import argparse
import json
import queue
import statistics
import threading
import time
from pathlib import Path

import httpx

TARGET_STEPS = 150
QUESTIONS = [
    "What does this change do?",
    "Why was this needed?",
    "What could break here?",
    "Explain the first line.",
    "Is there a simpler way?",
    "What should I test?",
    "What does this file do?",
    "What did it look like before?",
    "Which word here should I learn?",
    "How does this fit the last steps?",
]


def pick_old_session(sessions: list[dict]) -> str:
    """The quiet session with closest to 150 tool calls, counted from the local logs (no server side effects)."""
    logs = {p.stem: p for p in (Path.home() / ".claude" / "projects").glob("*/*.jsonl")}
    counts = {s["id"]: logs[s["id"]].read_text(errors="replace").count('"type":"tool_use"')
              for s in sessions if not s["active"] and s["id"] in logs}
    if not counts:
        raise SystemExit("No quiet session found. Pass --session.")
    return min(counts, key=lambda sid: abs(counts[sid] - TARGET_STEPS))


def open_session(client: httpx.Client, sid: str) -> dict:
    """Load a session like the page does. That queues its missing summaries; time each as it arrives."""
    msgs: queue.Queue = queue.Queue()
    ready = threading.Event()

    def listen():
        try:
            with client.stream("GET", "/api/stream", timeout=None) as r:
                ready.set()
                for line in r.iter_lines():
                    if line.startswith("data: "):
                        msgs.put(json.loads(line[6:]))
        except (httpx.HTTPError, RuntimeError):
            pass  # the client closed at the end of the run

    threading.Thread(target=listen, daemon=True).start()
    ready.wait(10)
    start = time.perf_counter()
    hist = client.get(f"/api/sessions/{sid}/history").raise_for_status().json()
    load = time.perf_counter() - start
    saved = {r.get("chapter_key") for r in hist["explanations"] if r.get("kind") == "chapter"}
    pending = {c["key"] for cs in hist["chapters"].values() for c in cs if c["settled"] and c["key"] not in saved}
    wanted = min(len(pending), 20)  # the server's SUMMARIES_PER_OPEN
    times: list[float] = []
    deadline = time.perf_counter() + 90
    while len(times) < wanted and time.perf_counter() < deadline:
        try:
            m = msgs.get(timeout=1)
        except queue.Empty:
            continue
        if m.get("type") == "chapter_summary" and m["session_id"] == sid and m["chapter_key"] in pending:
            times.append(time.perf_counter() - start)
            deadline = time.perf_counter() + 90
    return {"history": hist, "load": load, "wanted": wanted, "times": times}


def edit_step(hist: dict) -> dict | None:
    """The newest main-agent edit that has a result."""
    done = {e["tool_use_id"] for e in hist["events"] if e["type"] == "edit_result"}
    return next((e for e in reversed(hist["events"])
                 if e["type"] == "edit" and e["agent_id"] == "main" and e["tool_use_id"] in done), None)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--session", help="session to time summaries on (default: quiet one nearest 150 steps)")
    args = ap.parse_args()
    url = args.url.rstrip("/")
    with httpx.Client(base_url=url, cookies={"mc_key": args.key}, headers={"Origin": url}, timeout=90) as client:
        sessions = client.get("/api/sessions").raise_for_status().json()

        sid = args.session or pick_old_session(sessions)
        s = open_session(client, sid)
        steps = sum(e["type"] in ("edit", "bash", "step") for e in s["history"]["events"])
        print(f"Summaries, session {sid[:8]}: {steps} steps, history and chapters loaded in {s['load']:.2f}s")
        if not s["wanted"]:
            print("  nothing to summarize: every settled chapter is already saved. Try another --session.")
        elif not s["times"]:
            print(f"  no summary arrived for {s['wanted']} queued chapters")
        else:
            print(f"  first chapter summary {s['times'][0]:.1f}s; {len(s['times'])}/{s['wanted']} "
                  f"in {s['times'][-1]:.1f}s")

        step = edit_step(s["history"])
        for other in sessions:
            if step:
                break
            s = open_session(client, other["id"])  # waits out its summaries so they don't slow the asks
            sid, step = other["id"], edit_step(s["history"])
        if not step:
            raise SystemExit("No edit step found to ask about.")

        times, errors = [], 0
        for q in QUESTIONS:
            body = {"session_id": sid, "tool_use_id": step["tool_use_id"], "question": q, "level": "beginner"}
            start = time.perf_counter()
            try:
                r = client.post("/api/ask", json=body).raise_for_status().json()
                if "error" in r:
                    raise ValueError(r["error"])
                times.append(time.perf_counter() - start)
            except (httpx.HTTPError, ValueError) as e:
                errors += 1
                print(f"  ask failed: {type(e).__name__} {e if isinstance(e, ValueError) else ''}")
        if len(times) > 1:
            cuts = statistics.quantiles(times, n=20, method="inclusive")
            print(f"Ask: p50 {statistics.median(times):.1f}s, p95 {cuts[-1]:.1f}s over {len(times)} answers, "
                  f"{errors} errored")
        else:
            print(f"Ask: {len(times)} answers, {errors} errored: not enough for p50/p95")


if __name__ == "__main__":
    main()
