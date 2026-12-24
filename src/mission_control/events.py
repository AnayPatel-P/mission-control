import json
import re

from .mask import mask_text

EDIT_TOOLS = {"Edit", "Write", "MultiEdit"}
# Look-around tools shown as steps on the timeline: tool name -> the input field that says what it looked at.
STEP_TOOLS = {"Read": "file_path", "Grep": "pattern", "Glob": "pattern", "WebFetch": "url",
              "WebSearch": "query", "Task": "description", "Agent": "description"}

# Injected wrappers (<system-reminder>, <command-name>, <scheduled-task>, ...) are not what the person typed.
# Leading blocks are skipped with a linear scan: an opening tag, then str.find for its close.
_OPEN = re.compile(r"<([A-Za-z][\w-]{0,40})(?=[\s>])")
_NAME_ATTR = re.compile(r'\sname="([^"\n]{1,80})"')


def clean_title(text: str, limit: int = 60) -> str:
    i, n, sched, unwrapped = 0, len(text), "", False
    while True:
        while i < n and text[i].isspace():
            i += 1
        m = _OPEN.match(text, i)
        if not m:
            break
        gt = text.find(">", m.end(), m.end() + 2000)
        if gt >= 0 and m.group(1) == "pasted_content":  # the user's own text: unwrap, keep the inside
            unwrapped = True
            i = gt + 1
            continue
        close = text.find(f"</{m.group(1)}>", gt + 1) if gt >= 0 else -1
        if close < 0:
            break
        if m.group(1) == "scheduled-task" and not sched:
            nm = _NAME_ATTR.search(text, m.end(), gt)
            sched = nm.group(1) if nm else ""
        i = close + len(m.group(1)) + 3
    rest = text[i : i + 4000]
    if unwrapped:
        rest = rest.replace("</pasted_content>", " ")
    rest = " ".join(rest.split())
    if not rest and sched:
        rest = f"Scheduled: {sched}"
    return mask_text(rest)[:limit].rstrip()


def user_text(content) -> str:
    if isinstance(content, list):
        content = " ".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")
    return content if isinstance(content, str) else ""


class LogParser:
    def __init__(self, session_id: str, agent_id: str, pending_ttl: int = 500):
        self.session_id = session_id
        self.agent_id = agent_id
        self.pending_ttl = pending_ttl
        self._pending: dict[str, tuple[str, int]] = {}  # tool_use_id -> (file_path, line no)
        self._bash: dict[str, int] = {}  # tool_use_id -> line no, for Bash calls awaiting a result
        self._lines = 0
        self._note = ""  # latest assistant text block seen in this file

    def _base(self, typ: str, tid: str, ts: str) -> dict:
        return {
            "type": typ,
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "ts": ts,
            "tool_use_id": tid,
        }

    def feed(self, line: str) -> list[dict]:
        self._lines += 1
        if self._pending:
            cut = self._lines - self.pending_ttl
            for k in [k for k, (_, n) in self._pending.items() if n < cut]:
                del self._pending[k]
        if self._bash:
            cut = self._lines - self.pending_ttl
            for k in [k for k, n in self._bash.items() if n < cut]:
                del self._bash[k]
        line = line.strip()
        if not line:
            return []
        try:
            obj = json.loads(line)
        except ValueError:
            return []
        if not isinstance(obj, dict):
            return []
        kind = obj.get("type")
        if kind == "assistant":
            return self._assistant(obj)
        if kind == "user":
            return self._user(obj)
        return []

    def _assistant(self, obj: dict) -> list[dict]:
        content = (obj.get("message") or {}).get("content")
        if not isinstance(content, list):
            return []
        ts = obj.get("timestamp") or ""
        out = []
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                self._note = b.get("text") or ""
            elif b.get("type") == "tool_use":
                ev = self._tool_use(b, self._note, ts)
                if ev:
                    out.append(ev)
        return out

    def _tool_use(self, b: dict, note: str, ts: str) -> dict | None:
        name, inp, tid = b.get("name"), b.get("input"), b.get("id") or ""
        if not isinstance(inp, dict):
            return None
        if name in EDIT_TOOLS:
            path = inp.get("file_path") or ""
            if name == "Write":
                old, new = "", inp.get("content") or ""
            elif name == "Edit":
                old, new = inp.get("old_string") or "", inp.get("new_string") or ""
            else:
                edits = [e for e in inp.get("edits") or [] if isinstance(e, dict)]
                old = "\n".join(e.get("old_string") or "" for e in edits)
                new = "\n".join(e.get("new_string") or "" for e in edits)
            self._pending[tid] = (path, self._lines)
            ev = self._base("edit", tid, ts)
            ev.update(
                kind=name,
                file_path=path,
                note=mask_text(note, path),
                old_text=mask_text(old, path),
                new_text=mask_text(new, path),
            )
            return ev
        if name == "Bash":
            self._bash[tid] = self._lines
            ev = self._base("bash", tid, ts)
            ev.update(command=mask_text(inp.get("command") or ""), note=mask_text(note))
            return ev
        if name in STEP_TOOLS:
            ev = self._base("step", tid, ts)
            detail = str(inp.get(STEP_TOOLS[name]) or "")[:300]
            ev.update(tool=name, detail=mask_text(detail), note=mask_text(note))
            return ev
        return None

    def _user(self, obj: dict) -> list[dict]:
        content = (obj.get("message") or {}).get("content")
        if isinstance(content, str) or (
            isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in content)
        ):
            self._note = ""  # a new prompt: the last turn's note no longer describes what comes next
        ts = obj.get("timestamp") or ""
        out = []
        text = clean_title(user_text(content), 120)
        if text and not obj.get("isMeta"):  # isMeta: skill text and agent messages, not typed by the person
            ev = self._base("prompt", "", ts)
            ev["text"] = text
            out.append(ev)
        if not isinstance(content, list):
            return out
        res = obj.get("toolUseResult")
        for b in content:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            tid = b.get("tool_use_id") or ""
            if tid in self._bash:
                del self._bash[tid]
                out.append(self._bash_result(tid, ts, b, res if isinstance(res, dict) else {}))
            elif b.get("is_error"):
                self._pending.pop(tid, None)
                ev = self._base("error", tid, ts)
                ev["message"] = mask_text(_text(b.get("content"))[:2000])[:300]
                out.append(ev)
            elif tid in self._pending and isinstance(res, dict):
                path = res.get("filePath") or self._pending[tid][0]
                self._pending.pop(tid, None)
                out.append(self._edit_result(tid, ts, path, res))
        return out

    def _bash_result(self, tid: str, ts: str, b: dict, res: dict) -> dict:
        content = _text(b.get("content"))
        if "stdout" in res or "stderr" in res:
            raw = f"{res.get('stdout') or ''}\n{res.get('stderr') or ''}"
        else:
            raw = content
        raw = mask_text(raw[-20_000:])  # bound, then mask the whole text so multi-line secrets match
        tail = "\n".join(raw.strip("\n").split("\n")[-15:])
        m = re.match(r"Exit code (\d+)", content)
        ev = self._base("result", tid, ts)
        ev.update(
            ok=not b.get("is_error"),
            exit_code=int(m.group(1)) if m else None,
            stopped=bool(res.get("interrupted")),
            output_tail=tail[-2000:],
        )
        return ev

    def _edit_result(self, tid: str, ts: str, path: str, res: dict) -> dict:
        patch, added, removed = [], 0, 0
        for h in res.get("structuredPatch") or []:
            if not isinstance(h, dict):
                continue
            raw = [str(x) for x in h.get("lines") or []]
            added += sum(1 for x in raw if x.startswith("+"))
            removed += sum(1 for x in raw if x.startswith("-"))
            patch.append({**{k: h.get(k) for k in ("oldStart", "oldLines", "newStart", "newLines")}, "lines": _mask_hunk(raw, path)})
        content = res.get("content")
        if not patch and isinstance(content, str) and content:
            # A Write that creates a file logs an empty structuredPatch and the full text in `content`.
            lines = mask_text(content, path).split("\n")
            if lines[-1] == "":
                lines.pop()
            added = len(lines)
            patch.append({"oldStart": 0, "oldLines": 0, "newStart": 1, "newLines": added, "lines": ["+" + x for x in lines]})
        orig = res.get("originalFile")
        ev = self._base("edit_result", tid, ts)
        ev.update(
            file_path=path,
            patch=patch,
            original_file=mask_text(orig, path) if isinstance(orig, str) else None,
            added=added,
            removed=removed,
        )
        return ev


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def _mask_hunk(lines: list[str], path: str) -> list[str]:
    """Mask a hunk as one text (prefix stripped) so line- and block-level rules fire."""
    if not lines:
        return []
    prefixes = [x[:1] for x in lines]
    out = mask_text("\n".join(x[1:] for x in lines), path).split("\n")
    if len(out) == len(lines):
        return [p + o for p, o in zip(prefixes, out)]
    res, i = [], 0  # a multi-line secret collapsed: mask each run of same-prefix lines on its own
    while i < len(lines):
        j = i
        while j < len(lines) and prefixes[j] == prefixes[i]:
            j += 1
        chunk = mask_text("\n".join(x[1:] for x in lines[i:j]), path).split("\n")
        res += [prefixes[i] + o for o in chunk]
        i = j
    return res
