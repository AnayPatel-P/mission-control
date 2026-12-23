"""Label an agent's steps as Explore / Build / Test / Fix chapters. Pure rules, no I/O."""
import re

_IGNORED_PROMPTS = ("[Request interrupted by user", "This session is being continued from a previous conversation")
_EXPLORE_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch"}
_HELPER_TOOLS = {"Task", "Agent"}
_LOOK_WORDS = {"ls", "cat", "grep", "rg", "find", "head", "tail", "wc", "pwd", "tree"}
_GIT_LOOK = {"status", "log", "diff", "show"}

_SPLIT = re.compile(r"&&|\|\||;|\|")
_ENV = re.compile(r"^(?:[A-Za-z_]\w{0,40}=\S{0,200}\s+){1,10}")
_CD = re.compile(r"^cd(?:\s+\S{1,300})?$")
_REDIRECT = re.compile(r"(?<![0-9&])>")
_TEST = re.compile(
    r"^(?:uv\s+run\s+(?:--\S+\s+)*)?(?:npx\s+)?(?:"
    r"pytest|py\.test|vitest|jest|python3?\s+-m\s+pytest"
    r"|npm\s+test|npm\s+run\s+test\S*"
    r"|(?:pnpm|yarn|bun)\s+(?:run\s+)?test\S*"
    r"|go\s+test|cargo\s+test|make\s+test)\b"
)


def _segments(cmd: str) -> list[str]:
    out = []
    for seg in _SPLIT.split(cmd[:2000]):
        seg = _ENV.sub("", seg.strip())
        if seg and not _CD.match(seg):
            out.append(seg)
    return out


def is_test_command(cmd: str) -> bool:
    return any(_TEST.match(s) for s in _segments(cmd))


def is_look_command(cmd: str) -> bool:
    segs = _segments(cmd)
    if not segs:
        return False
    for s in segs:
        if _REDIRECT.search(s.replace("2>&1", "")):
            return False
        words = s.split()
        if words[0] == "git":
            if len(words) < 2 or words[1] not in _GIT_LOOK:
                return False
        elif words[0] not in _LOOK_WORDS:
            return False
    return True


def phase_of(ev: dict) -> str | None:
    t = ev.get("type")
    if t == "edit":
        return "build"
    if t == "step":
        tool = ev.get("tool")
        if tool in _EXPLORE_TOOLS:
            return "explore"
        if tool in _HELPER_TOOLS:
            return "helper"
        return None
    if t == "bash":
        cmd = ev.get("command") or ""
        if is_test_command(cmd):
            return "test"
        if is_look_command(cmd):
            return "explore"
    return None


def _ignored(text: str) -> bool:
    return text.lstrip().startswith(_IGNORED_PROMPTS)


def _merge_short(cs: list[dict]) -> list[dict]:
    changed = True
    while changed:
        changed = False
        for i in range(1, len(cs) - 1):
            a, b, c = cs[i - 1], cs[i], cs[i + 1]
            if (len(b["steps"]) < 2 and b["phase"] not in ("fix", "test") and a["phase"] == c["phase"]
                    and b["prompt"] is None and c["prompt"] is None):
                a["steps"] += b["steps"] + c["steps"]
                cs[i - 1:i + 2] = [a]
                changed = True
                break
    return cs


def chapters(events: list[dict], quiet: bool = False) -> list[dict]:
    ok_by_id = {e["tool_use_id"]: e.get("ok") for e in events if e.get("type") == "result"}
    out: list[dict] = []
    pending_prompt = None
    cur = None          # chapter being built
    lead: list[str] = []  # unlabeled steps waiting for a labeled one
    in_fix = False

    def close():
        nonlocal cur, lead
        if lead:  # segment with no labeled step: fall back to build
            cur = {"phase": "build", "steps": lead, "prompt": pending_take()}
            out.append(cur)
            lead = []
        cur = None

    def pending_take():
        nonlocal pending_prompt
        p, pending_prompt = pending_prompt, None
        return p

    for ev in events:
        t = ev.get("type")
        if t == "prompt":
            if _ignored(ev.get("text") or ""):
                continue
            close()
            pending_prompt = ev.get("text") or ""
            continue
        if t not in ("edit", "bash", "step"):
            continue
        tid = ev["tool_use_id"]
        phase = phase_of(ev)
        if phase == "test":
            ok = ok_by_id.get(tid)
            if ok is False:
                in_fix = True
            elif ok is True:
                in_fix = False
        elif phase == "build" and in_fix:
            phase = "fix"
        if phase is None:
            if cur is not None:
                cur["steps"].append(tid)
            else:
                lead.append(tid)
            continue
        if cur is None or cur["phase"] != phase:
            cur = {"phase": phase, "steps": lead + [tid], "prompt": pending_take()}
            lead = []
            out.append(cur)
        else:
            cur["steps"].append(tid)
    close()

    out = _merge_short(out)
    for i, c in enumerate(out):
        nxt = out[i + 1] if i + 1 < len(out) else None
        c["key"] = f"{c['steps'][0]}:{c['phase']}"
        c["settled"] = len(nxt["steps"]) >= 2 if nxt else bool(quiet)
    return out
