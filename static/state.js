// Shared state and small helpers. Mutable state lives only in S.
export const BUDGET_MS = 10000; // longest a single edit may take to type
export const CATCH_UP_MS = 2500; // when edits pile up behind, type faster
export const DELETE_PAUSE_MS = 450; // removed lines show in red this long before they go
export const ACTIVE_MS = 120000;
export const MAX_NUDGE = 2000;
export const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
export const $ = (id) => document.getElementById(id);

function savedLevel() {
  try {
    const v = localStorage.getItem("mc.level");
    return v === "learner" || v === "dev" ? v : "beginner";
  } catch {
    return "beginner";
  }
}

export const S = {
  cfg: { subagent_nudges: false },
  sessions: [],
  tab: null, // {sid, agent}
  items: [], // edit_result and bash events for the tab, in order
  seen: new Set(),
  notes: new Map(), // tool_use_id -> {note, kind}
  bubbles: new Map(), // tool_use_id -> bubble
  firstTs: 0,
  lastTs: 0,
  cursor: -1,
  target: -1,
  live: true,
  liveSeen: -1,
  replaying: false,
  token: 0,
  playing: 0,
  mode: "typing",
  loading: false,
  buffer: [],
  activity: new Map(), // "sid|agent" -> ms of last live event
  browse: null, // {repo, path} while browsing a project, else null
  codeOnScreen: false, // the code pane holds an edit (not a Bash card or a message)
  follow: true, // move to the session that is editing, unless picked by hand lately
  pickedAt: 0, // ms of the last hand pick in the session picker
  followed: null, // session id follow moved the page to (shows the chip)
  chapters: {}, // agent_id -> [{key, phase, steps, prompt, settled}]
  results: new Map(), // tool_use_id -> Bash result {ok, exit_code, stopped, output_tail}
  summaries: new Map(), // chapter key -> one-sentence summary
  level: savedLevel(), // beginner | learner | dev, kept in localStorage "mc.level"
  terms: [], // [{term, meaning}] this session's glossary, newest first
  asks: new Map(), // tool_use_id -> [{question, text}] the viewer asked Bevo about that step
};

// Phase names shown next to every color, so color is never the only signal.
export const PHASE_NAME = { explore: "Explore", build: "Build", test: "Test", fix: "Fix", run: "Run", helper: "Helper", other: "Other steps" };
export const phaseName = (p) => PHASE_NAME[p] || PHASE_NAME.other;

// Chapters of the open tab, each with the indices of its steps in S.items. Steps no chapter
// claims yet (live, before the server recomputes) form "other" runs so nothing goes missing.
export function chapterRuns() {
  const chs = S.chapters[S.tab?.agent] || [];
  const of = new Map();
  chs.forEach((c) => c.steps.forEach((tid) => of.set(tid, c)));
  const runs = [];
  S.items.forEach((it, i) => {
    const c = of.get(it.tid) || null;
    const last = runs[runs.length - 1];
    if (last && last.ch === c) last.idx.push(i);
    else runs.push({ ch: c, phase: c?.phase || "other", idx: [i] });
  });
  return runs;
}

// The line of a failed command's output that says why: skip the leading "Exit code N", prefer
// the last line that names an error, else the last line. Cut to about 160 characters.
const FAIL_WORDS = /error|fail|exception|assert|invalid|not found|denied|traceback/i;
const TALLY = /^[=\s]*\d+ (?:failed|passed|errors?)\b/i; // a test runner's count line, e.g. "1 failed, 4 passed"
export function tailLines(r) { // non-empty output lines, without the leading "Exit code N"
  const lines = (r?.output_tail || "").split("\n");
  if (/^\s*Exit code \d+\s*$/.test(lines[0] || "")) lines.shift();
  return lines.filter((x) => x.trim());
}
export function failLine(r) {
  const full = tailLines(r);
  const line = (full.findLast((x) => FAIL_WORDS.test(x) && !TALLY.test(x)) || full[full.length - 1] || "").trim();
  return line.length > 160 ? line.slice(0, 159) + "…" : line;
}
export const failLabel = (r) => `failed${r.exit_code != null ? ` (exit ${r.exit_code})` : ""}`;

export function resultMark(r) {
  if (!r) return null;
  if (r.stopped) return { cls: "stop", sym: "stopped", sr: "" };
  return r.ok ? { cls: "ok", sym: "✓", sr: "passed" } : { cls: "bad", sym: "✗", sr: "failed" };
}

export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

export function splitLines(s) {
  const out = s.replace(/\r\n/g, "\n").split("\n");
  if (out.length && out[out.length - 1] === "") out.pop();
  return out;
}

export function langOf(path) {
  const ext = (path.split("/").pop() || "").split(".").pop().toLowerCase();
  return window.hljs && ext && window.hljs.getLanguage(ext) ? ext : null;
}

export function highlight(node, text, lang) {
  if (!lang || !text) { node.textContent = text; return; }
  try {
    // hljs escapes the source text, so this never injects markup from the edit.
    node.innerHTML = window.hljs.highlight(text, { language: lang, ignoreIllegals: true }).value;
  } catch {
    node.textContent = text;
  }
}

export function rel(path) {
  const s = S.sessions.find((x) => x.id === S.tab?.sid);
  const cwd = s?.cwd ? s.cwd.replace(/\/$/, "") + "/" : "";
  return cwd && path.startsWith(cwd) ? path.slice(cwd.length) : path;
}

export function sessionName(s) {
  return (s.cwd || "").split("/").filter(Boolean).pop() || s.project || s.id.slice(0, 8);
}

export function ms(ts) {
  const t = Date.parse(ts);
  return Number.isNaN(t) ? 0 : t;
}

export function duration(msDiff) {
  const m = Math.max(0, Math.round(msDiff / 60000));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

const STEP_LABEL = { Read: "Read", Grep: "Searched code for", Glob: "Listed files", WebFetch: "Opened", WebSearch: "Searched the web for", Task: "Asked a helper agent to", Agent: "Asked a helper agent to" };

export function stepLine(it) {
  if (it.type === "bash") return `$ ${it.command.split("\n")[0]}`;
  const d = it.tool === "Read" ? rel(it.detail) : it.detail;
  return `${STEP_LABEL[it.tool] || it.tool} ${d}`.trim();
}

export function itemLabel(it) {
  if (it.type === "edit") return `${it.kind === "Write" ? "Wrote" : "Edited"} ${rel(it.file)}`;
  return it.type === "bash" ? "Ran a command" : stepLine(it);
}
