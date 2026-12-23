"""Bevo's saved words, one JSONL file per session under home/explanations."""
import json
import os
import re
from pathlib import Path

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _path(home: Path, session_id: str) -> Path:
    if not ID_RE.match(session_id):
        raise ValueError("bad session id")
    return home / "explanations" / f"{session_id}.jsonl"


def append(home: Path, session_id: str, rec: dict) -> None:
    p = _path(Path(home), session_id)
    for d in (p.parent.parent, p.parent):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(d, 0o700)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(rec) + "\n")


def load(home: Path, session_id: str) -> list[dict]:
    try:
        lines = _path(Path(home), session_id).read_text().splitlines()
    except (OSError, ValueError):
        return []
    out: list[dict] = []
    index: dict[tuple, int] = {}
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("kind")
        if kind in ("step", "chapter"):
            k = (kind, rec.get("tool_use_id") or rec.get("chapter_key"))
            if k in index:
                out[index[k]] = rec
                continue
            index[k] = len(out)
        out.append(rec)
    return out
