"""Label an agent's steps as Explore / Build / Test / Fix chapters. Pure rules, no I/O."""
import re

_IGNORED_PROMPTS = ("[Request interrupted by user", "This session is being continued from a previous conversation")
_EXPLORE_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch"}
_HELPER_TOOLS = {"Task", "Agent"}
_LOOK_WORDS = {
    "ls", "cat", "head", "tail", "wc", "grep", "rg", "find", "tree", "pwd", "echo", "printf", "sed", "awk",
    "sort", "uniq", "cut", "jq", "which", "file", "stat", "du", "diff", "readlink", "realpath", "basename",
    "dirname", "date", "env", "test", "[", "column", "nl", "less", "more",
}
_GIT_LOOK = {"status", "log", "diff", "show", "branch", "rev-parse", "remote", "ls-files", "blame", "grep"}
_GIT_LOOK2 = {("worktree", "list"), ("stash", "list")}
_GIT_WRITE_FLAGS = {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "add", "remove", "rm", "rename", "set-url"}

_SPLIT = re.compile(r"&&|\|\||;|\||\n")
_ENV = re.compile(r"^(?:[A-Za-z_]\w{0,40}=\S{0,200}\s+){1,10}")
_NOISE = re.compile(r"\s(?:\d?>\s?/dev/null|2>&1|>&2|&>\s?/dev/null)(?=\s|$)")
_SKIP = re.compile(
    r"^(?:cd(?:\s+\S{1,300})?|set(?:\s+\S{1,40}){0,5}|export\b.{0,300}|[A-Za-z_]\w{0,40}=\S{0,300}"
    r"|•••masked•••|true|sleep\s+[\d.]{1,8}[smh]?)$"
)
_REDIRECT = re.compile(r"(?<![0-9&=-])>")
_HEREDOC = re.compile(r"<<-?\s{0,3}['\"]?(\w{1,30})['\"]?")
_WRITE_WORDS = {"tee", "cp", "mv", "mkdir", "rm", "touch", "ln", "chmod", "patch"}
_TEST = re.compile(
    r"^(?:uv\s+run\s+(?:--\S+\s+)*)?(?:npx\s+)?(?:"
    r"pytest|py\.test|vitest|jest|python3?\s+-m\s+pytest"
    r"|npm\s+test|npm\s+run\s+test\S*"
    r"|(?:pnpm|yarn|bun)\s+(?:run\s+)?test\S*"
    r"|go\s+test|cargo\s+test|make\s+test)\b"
)


def _strip_heredocs(cmd: str) -> str:
    """Drop heredoc bodies so their text is not read as commands."""
    out, pos = [], 0
    while True:
        m = _HEREDOC.search(cmd, pos)
        if not m:
            out.append(cmd[pos:])
            break
        eol = cmd.find("\n", m.end())
        if eol < 0:
            out.append(cmd[pos:])
            break
        out.append(cmd[pos:eol])
        end = re.search(r"^\s*" + re.escape(m.group(1)) + r"\s*$", cmd[eol + 1:], re.M)
        if not end:
            break
        pos = eol + 1 + end.end()
    return "".join(out)


def _segments(cmd: str) -> list[str]:
    out = []
    for seg in _SPLIT.split(_strip_heredocs(cmd[:4000])[:2000]):
        seg = seg.strip()
        if _SKIP.match(seg):
            continue
        seg = _ENV.sub("", seg)
        if seg and not _SKIP.match(seg):
            out.append(seg)
    return out


def is_test_command(cmd: str) -> bool:
    return any(_TEST.match(s) for s in _segments(cmd))


def _look_segment(seg: str) -> bool:
    seg = _NOISE.sub(" ", " " + seg).strip()
    if _REDIRECT.search(seg):
        return False
    words = seg.split()
    if not words:
        return False
    w = words[0]
    if w == "git":
        rest = words[1:]
        while len(rest) >= 2 and rest[0] == "-C":
            rest = rest[2:]
        if not rest:
            return False
        if (rest[0], rest[1] if len(rest) > 1 else "") in _GIT_LOOK2:
            return True
        return rest[0] in _GIT_LOOK and not (set(rest[1:]) & _GIT_WRITE_FLAGS)
    if w not in _LOOK_WORDS:
        return False
    if w == "sed" and any(re.match(r"^-[a-zA-Z]*i|^--in-place", t) for t in words[1:]):
        return False
    if w == "find" and ({"-delete", "-exec", "-execdir"} & set(words)):
        return False
    return True


def _write_segment(seg: str) -> bool:
    seg = _NOISE.sub(" ", " " + seg).strip()
    if _REDIRECT.search(seg):
        return True
    words = seg.split()
    if not words:
        return False
    w = words[0]
    if w in _WRITE_WORDS:
        return True
    if w == "sed":
        return any(re.match(r"^-[a-zA-Z]*i|^--in-place", t) for t in words[1:])
    if w == "git":
        rest = words[1:]
        while len(rest) >= 2 and rest[0] == "-C":
            rest = rest[2:]
        return bool(rest) and (rest[0] in ("apply", "restore") or rest[:2] == ["checkout", "--"])
    return False


def is_write_command(cmd: str) -> bool:
    return any(_write_segment(s) for s in _segments(cmd))


def is_look_command(cmd: str) -> bool:
    segs = _segments(cmd)
    return bool(segs) and all(_look_segment(s) for s in segs)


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
        if is_write_command(cmd):
            return "build"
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
        if lead:  # segment with no labeled step: chapter of "other"
            cur = {"phase": "other", "steps": lead, "prompt": pending_take()}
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
