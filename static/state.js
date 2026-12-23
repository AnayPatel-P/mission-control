// Shared state and small helpers. Mutable state lives only in S.
export const BUDGET_MS = 10000; // longest a single edit may take to type
export const CATCH_UP_MS = 2500; // when edits pile up behind, type faster
export const DELETE_PAUSE_MS = 450; // removed lines show in red this long before they go
export const ACTIVE_MS = 120000;
export const MAX_NUDGE = 2000;
export const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
export const $ = (id) => document.getElementById(id);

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
};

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
