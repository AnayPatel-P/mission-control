"""Label an agent's steps as Explore / Build / Test / Fix chapters. Pure rules, no I/O."""
import re
import shlex

_IGNORED_PROMPTS = ("[Request interrupted by user", "This session is being continued from a previous conversation")
_EXPLORE_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch"}
_HELPER_TOOLS = {"Task", "Agent"}
_MAX_CMD = 4000
_LOOK_WORDS = {
    "ls", "cat", "head", "tail", "wc", "grep", "rg", "find", "tree", "pwd", "echo", "printf", "sed",
    "uniq", "cut", "jq", "which", "file", "stat", "du", "diff", "readlink", "realpath", "basename",
    "dirname", "env", "test", "[", "column", "nl",
}
_GIT_LOOK = {"status", "log", "diff", "show", "branch", "rev-parse", "remote", "ls-files", "blame", "grep"}
_GIT_LOOK2 = {("worktree", "list"), ("stash", "list")}
_GIT_WRITE_FLAGS = {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "add", "remove", "rm", "rename", "set-url"}
_GIT_BRANCH_OK = {"-a", "-r", "-v", "-vv", "--list", "--show-current"}
_FIND_DENY = ("-delete", "-exec", "-execdir", "-fprint", "-fls", "-ok", "-fprintf")

_SPLIT = re.compile(r"&&|\|\||;|\||\n")
# Tokens that hide an operator (escape, quoted string, comment) are consumed whole; group 1 is a
# real operator, group 2 a quote that never closes.
_SHELL = re.compile(
    r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<![^\s;&|])#[^\n]*|(&&|\|\||;|\||\n)|(['"])""", re.S
)
_ENV = re.compile(r"^(?:[A-Za-z_]\w{0,40}=\S{0,200}\s+){1,10}")
_ENV_CMD = re.compile(r"^env\s+(?:(?:-\S{1,20}|[A-Za-z_]\w{0,40}=\S{0,200})\s+){0,10}")
_NOISE = re.compile(r"\s(?:\d?>\s?/dev/null|2>&1|>&2|&>\s?/dev/null)(?=\s|$)")
_SKIP = re.compile(
    r"^(?:cd(?:\s+\S{1,300})?|set(?:\s+\S{1,40}){0,5}|export\b.{0,300}|[A-Za-z_]\w{0,40}=\S{0,300}"
    r"|•••masked•••|true|sleep\s+[\d.]{1,8}[smh]?"
    r"|done|fi|do|then|else|esac)$"
)
_LOOP_HEAD = re.compile(r"^(?:for|while|until|if|elif)\s")
_LOOP_LEAD = re.compile(r"^(?:do|then|else)\s+")
_SUBST = re.compile(r"\$\(|`|<\(|>\(")
_REDIRECT = re.compile(r"(?<![0-9&=-])>")
_HEREDOC = re.compile(
    r"(?<=[\sA-Za-z_])<<-?\s{0,3}(?:'([A-Za-z_]\w{0,29})'|\"([A-Za-z_]\w{0,29})\"|([A-Za-z_]\w{0,29}))"
)
_WRITE_WORDS = {"tee", "cp", "mv", "mkdir", "rm", "touch", "ln", "chmod", "patch"}
_SED_LOOK = re.compile(
    r"^sed\s+-n\s+(?:(['\"])(?:\d+|\$|/[^/'\"]{1,80}/)?(?:,(?:\d+|\$|/[^/'\"]{1,80}/))?p\1"
    r"|(?:\d+|\$)(?:,(?:\d+|\$))?p)(?:\s|$)"
)
_SED_INPLACE = re.compile(r"^-[a-zA-Z]*i|^--in-place")
_RUN_WORDS = {
    "python", "python3", "node", "ruby", "bash", "sh", "zsh", "npx", "curl", "wget", "gh", "fly", "flyctl",
    "vercel", "ssh", "scp", "rsync", "pip", "pip3", "brew",
}
_RUN_GIT = {"commit", "push", "pull", "fetch", "merge", "rebase", "tag"}
_RUN_PKG = re.compile(r"^(?:npm|pnpm|yarn)\s+(?:install|i|add|ci)\b")
_SHELL_C = re.compile(r"^(?:bash|sh)\s+-l?c\s")
_TEST = re.compile(
    r"^(?:uv\s+run\s+(?:--\S+\s+)*)?(?:npx\s+)?(?:"
    r"pytest|py\.test|vitest|jest|python3?\s+-m\s+pytest"
    r"|npm\s+test|npm\s+run\s+test\S*"
    r"|(?:pnpm|yarn|bun)\s+(?:run\s+)?test\S*"
    r"|go\s+test|cargo\s+test|make\s+test)\b"
)


def _strip_heredocs(cmd: str) -> str:
    """Drop heredoc bodies so their text is not read as commands. Unterminated: keep everything."""
    out, pos, search = [], 0, 0
    while True:
        m = _HEREDOC.search(cmd, search)
        if not m:
            out.append(cmd[pos:])
            break
        line_start = cmd.rfind("\n", 0, m.start()) + 1
        if "((" in cmd[line_start:m.start()]:
            search = m.end()
            continue
        eol = cmd.find("\n", m.end())
        tag = m.group(1) or m.group(2) or m.group(3)
        end = re.search(r"^\s*" + re.escape(tag) + r"\s*$", cmd[eol + 1:], re.M) if eol >= 0 else None
        if not end:
            out.append(cmd[pos:])
            break
        out.append(cmd[pos:eol])
        pos = search = eol + 1 + end.end()
    return "".join(out)


def _split(cmd: str) -> list[str]:
    """Split on shell operators outside quotes. Unclosed quote: split on every operator."""
    parts, start = [], 0
    for m in _SHELL.finditer(cmd):
        if m.group(2):
            return _SPLIT.split(cmd)
        if m.group(1):
            parts.append(cmd[start:m.start()])
            start = m.end()
    parts.append(cmd[start:])
    return parts


def _segments(cmd: str) -> list[str]:
    out = []
    for seg in _split(_strip_heredocs(cmd[:_MAX_CMD])):
        seg = seg.strip()
        for _ in range(3):
            seg = _LOOP_LEAD.sub("", seg)
            seg = _ENV.sub("", seg)
            m = _ENV_CMD.match(seg)
            if m and seg[m.end():]:
                seg = seg[m.end():]
        if _SKIP.match(seg) or not seg:
            continue
        if _LOOP_HEAD.match(seg) and not _SUBST.search(seg):
            continue
        out.append(seg)
    return out


def _inner(seg: str) -> str:
    """The script handed to `bash -c` / `sh -c`, or "" for anything else."""
    if not _SHELL_C.match(seg):
        return ""
    try:
        words = shlex.split(seg)
    except ValueError:
        return ""
    return words[2] if len(words) > 2 else ""


def is_test_command(cmd: str) -> bool:
    return any(_TEST.match(s) or is_test_command(_inner(s)) for s in _segments(cmd))


def _git_rest(words: list[str]) -> list[str]:
    rest = words[1:]
    while len(rest) >= 2 and rest[0] == "-C":
        rest = rest[2:]
    return rest


def _look_segment(seg: str) -> bool:
    if _SUBST.search(seg):
        return False
    seg = _NOISE.sub(" ", " " + seg).strip()
    if _REDIRECT.search(seg):
        return False
    words = seg.split()
    if not words:
        return False
    w = words[0]
    if w == "git":
        rest = _git_rest(words)
        if not rest or any(t.startswith("--output") for t in rest):
            return False
        if (rest[0], rest[1] if len(rest) > 1 else "") in _GIT_LOOK2:
            return True
        if rest[0] == "branch":
            return all(t in _GIT_BRANCH_OK for t in rest[1:])
        return rest[0] in _GIT_LOOK and not (set(rest[1:]) & _GIT_WRITE_FLAGS)
    if w not in _LOOK_WORDS:
        return False
    if w == "env":
        return len(words) == 1
    if w == "sed":
        return bool(_SED_LOOK.match(seg))
    if w == "find":
        return not any(t.startswith(_FIND_DENY) for t in words)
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
        return any(_SED_INPLACE.match(t) for t in words[1:])
    if w == "git":
        rest = _git_rest(words)
        return bool(rest) and (rest[0] in ("apply", "restore") or rest[:2] == ["checkout", "--"])
    return False


def _run_segment(seg: str) -> bool:
    words = seg.split()
    if not words:
        return False
    w = words[0]
    if w in _RUN_WORDS or w.startswith("./"):
        return True
    if w == "uv":
        return len(words) > 1 and words[1] in ("run", "add", "sync", "pip")
    if w == "make":
        return True
    if w == "git":
        rest = _git_rest(words)
        return bool(rest) and rest[0] in _RUN_GIT
    return bool(_RUN_PKG.match(seg))


def is_write_command(cmd: str) -> bool:
    return any(_write_segment(s) for s in _segments(cmd))


def is_run_command(cmd: str) -> bool:
    return any(_run_segment(s) for s in _segments(cmd))


def is_look_command(cmd: str) -> bool:
    if len(cmd) > _MAX_CMD:
        return False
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
        if len(cmd) > _MAX_CMD:  # a trailing write could be hidden past the bound
            return None
        if is_run_command(cmd):
            return "run"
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
            in_fix = False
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
