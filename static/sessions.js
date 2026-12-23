import { S, $, el, sessionName, rel, ACTIVE_MS, duration } from "./state.js";
import { getJSON } from "./api.js";
import { message } from "./editor.js";
import { cancel, show, onLive, ingest, renderTimeline, renderControls } from "./timeline.js";
import { renderNudge } from "./nudge.js";
import { leaveBrowse } from "./projects.js";

// ---------- chrome ----------

function tabActive(s, agent) {
  const seen = S.activity.get(s.id + "|" + agent) || 0;
  if (Date.now() - seen < ACTIVE_MS) return true;
  return agent === "main" && s.active;
}

export function renderTabs() {
  const nav = $("tabs");
  const focused = nav.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  nav.replaceChildren();
  for (const s of S.sessions) {
    for (const agent of s.agents) {
      const b = el("button", "tab");
      b.type = "button";
      const on = !S.browse && S.tab && S.tab.sid === s.id && S.tab.agent === agent;
      b.setAttribute("aria-pressed", String(on));
      if (s.title) b.title = s.title;
      const active = tabActive(s, agent);
      const dot = el("span", active ? "dot" : "dot idle");
      dot.setAttribute("aria-hidden", "true");
      const label = agent === "main" ? `${sessionName(s)} · main` : `${sessionName(s)} · subagent ${agent.slice(0, 8)}`;
      b.append(dot, el("span", null, label), el("span", "sr", active ? " (working)" : " (idle)"));
      b.dataset.key = s.id + "|" + agent;
      b.addEventListener("click", () => selectTab(s.id, agent));
      nav.append(b);
      if (b.dataset.key === focused) b.focus();
    }
  }
}

export function renderStat() {
  const edits = S.items.filter((x) => x.type === "edit");
  const add = edits.reduce((n, x) => n + x.added, 0);
  const del = edits.reduce((n, x) => n + x.removed, 0);
  const s = S.sessions.find((x) => x.id === S.tab?.sid);
  const end = s?.active ? Date.now() : S.lastTs;
  const stat = $("stat");
  stat.replaceChildren(
    el("span", "add", `+${add}`), " ", el("span", "del", `−${del}`),
    ` · ${edits.length} ${edits.length === 1 ? "edit" : "edits"} · ${S.firstTs ? duration(end - S.firstTs) : "0 min"}`,
  );
}

export function renderTree() {
  const ul = $("tree");
  ul.replaceChildren();
  const cur = S.items[S.cursor];
  const hot = cur?.type === "edit" ? rel(cur.file) : null;
  const dirs = new Map();
  for (const it of S.items) {
    if (it.type !== "edit") continue;
    const p = rel(it.file);
    const cut = p.lastIndexOf("/");
    const dir = cut >= 0 ? p.slice(0, cut + 1) : "";
    if (!dirs.has(dir)) dirs.set(dir, new Set());
    dirs.get(dir).add(p);
  }
  for (const dir of [...dirs.keys()].sort()) {
    if (dir) ul.append(el("li", "d", dir));
    for (const p of [...dirs.get(dir)].sort()) {
      const li = el("li", dir ? "f" : "", p.slice(dir.length) + (p === hot ? " ●" : ""));
      if (p === hot) {
        li.classList.add("hot");
        li.setAttribute("aria-current", "true");
      }
      ul.append(li);
    }
  }
  ul.querySelector(".hot")?.scrollIntoView?.({ block: "nearest" });
}

// ---------- sessions ----------

export async function refreshSessions() {
  S.sessions = await getJSON("/api/sessions");
  renderTabs();
  renderStat();
  if (!S.tab && !S.browse && S.sessions.length) selectTab(initialSession().id, "main");
}

// Auto-open links point at the session that started editing: /#session=<id>. Falls back to the newest.
export function initialSession() {
  const m = location.hash.match(/^#session=([A-Za-z0-9_-]{1,128})$/);
  if (m) history.replaceState(null, "", location.pathname);
  return (m && S.sessions.find((s) => s.id === m[1])) || S.sessions[0];
}

let refreshTimer = 0;
function refreshSoon() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => refreshSessions().catch(() => {}), 500);
}

export async function selectTab(sid, agent) {
  cancel();
  if (S.browse) leaveBrowse();
  Object.assign(S, {
    tab: { sid, agent }, items: [], seen: new Set(), notes: new Map(), bubbles: new Map(),
    firstTs: 0, lastTs: 0, cursor: -1, target: -1, live: true, liveSeen: -1, replaying: false,
    loading: true, buffer: [],
  });
  renderTabs();
  renderNudge();
  renderTimeline();
  renderTree();
  $("note").textContent = "";
  $("file").textContent = "";
  message("Loading this session…");
  let hist;
  try {
    hist = await getJSON(`/api/sessions/${encodeURIComponent(sid)}/history`);
  } catch {
    if (!S.browse && S.tab.sid === sid && S.tab.agent === agent) {
      S.loading = false;
      message("Couldn't load this session's history. Pick the tab again to retry.");
    }
    return;
  }
  if (S.browse || S.tab.sid !== sid || S.tab.agent !== agent) return; // switched away (or to a project) meanwhile
  for (const b of hist.bubbles || []) ingest(b, false);
  for (const ev of hist.events || []) ingest(ev, false);
  S.loading = false;
  const n = S.items.length;
  S.cursor = S.target = S.liveSeen = n - 1;
  renderStat();
  renderControls();
  if (n) {
    const lastEdit = S.items.findLastIndex((x) => x.type === "edit");
    if (lastEdit >= 0 && lastEdit < n - 1) show(lastEdit, false, S.token); // paint code first, the newer Bash goes above it
    show(n - 1, false, S.token);
  }
  else {
    renderTimeline();
    message("Nothing in this session yet. Edits type in here as they happen.");
  }
  for (const ev of S.buffer.splice(0)) onLive(ev);
}

export function openStream() {
  const es = new EventSource("/api/stream", { withCredentials: true });
  let dropped = false;
  es.onerror = () => { dropped = true; };
  es.onopen = () => {
    if (dropped && S.tab && !S.browse) { // fill any gap left while disconnected
      dropped = false;
      selectTab(S.tab.sid, S.tab.agent);
    }
  };
  es.onmessage = (e) => {
    let ev;
    try { ev = JSON.parse(e.data); } catch { return; }
    if (!ev || !ev.session_id) return;
    const s = S.sessions.find((x) => x.id === ev.session_id);
    if (ev.type !== "bubble") {
      S.activity.set(ev.session_id + "|" + ev.agent_id, Date.now());
      if (!s || !s.agents.includes(ev.agent_id)) refreshSoon();
      else renderTabs();
    }
    if (S.browse || !S.tab || ev.session_id !== S.tab.sid) return;
    if (S.loading) S.buffer.push(ev);
    else onLive(ev);
  };
}
