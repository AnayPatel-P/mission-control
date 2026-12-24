"""Label the n most recent real main sessions and report how many steps stay unlabeled. Read-only."""
import collections
import sys
from datetime import datetime
from pathlib import Path

from mission_control.chapters import chapters, phase_of
from mission_control.mask import mask_text
from mission_control.watch import Watcher

PROJECTS = Path.home() / ".claude" / "projects"
STEPS = ("edit", "bash", "step")


def short(text: str, limit: int = 100) -> str:
    return " ".join(mask_text(text or "").split())[:limit]


def load(path: Path) -> list[dict]:
    """One main log, read exactly as the server reads it."""
    w = Watcher(PROJECTS, lambda e: None, history_days=36500)
    w._discover = lambda: [(path, path.stem, "main", path.parent.name)]
    w.scan()
    return w.agent_events(path.stem, "main")


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    verbose = "-v" in sys.argv
    total = collections.Counter()
    done = 0
    for path in sorted(PROJECTS.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        if done == n:
            break
        events = load(path)
        steps = {e["tool_use_id"]: e for e in events if e["type"] in STEPS}
        if not steps:
            continue  # chat only: nothing to label
        done += 1
        chs = chapters(events, quiet=True)
        unlabeled = sum(phase_of(e) is None for e in steps.values())
        other = sum(len(c["steps"]) for c in chs if c["phase"] == "other")
        total.update(steps=len(steps), unlabeled=unlabeled, other=other)
        when = datetime.fromtimestamp(path.stat().st_mtime).strftime("%m-%d %H:%M")
        print(f"\n== {path.stem[:8]} {short(path.parent.name.replace(str(Path.home()).replace("/", "-"), "~"), 50)} ({when}): {len(steps)} steps, {len(chs)} chapters, "
              f"unlabeled {unlabeled / len(steps):.1%}, in 'other' chapters {other / len(steps):.1%}")
        for c in chs:
            print(f"  {c['phase']:8}{len(c['steps']):4}  {short(c['prompt'], 80)}")
            if verbose:
                for t in c["steps"]:
                    e = steps[t]
                    what = e.get("command") or e.get("file_path") or f"{e.get('tool')} {e.get('detail')}"
                    print(f"      {phase_of(e) or '?':8} {short(what, 160)}")
    if total["steps"]:
        print(f"\nOverall, {done} sessions, {total['steps']} steps: unlabeled {total['unlabeled'] / total['steps']:.1%}, "
              f"in 'other' chapters {total['other'] / total['steps']:.1%}")


if __name__ == "__main__":
    main()
