import { S, $, el, sessionName, rel, ACTIVE_MS, duration } from "./state.js";
import { getJSON } from "./api.js";
import { message } from "./editor.js";
import { cancel, show, onLive, ingest, renderTimeline, renderControls } from "./timeline.js";
import { renderNudge } from "./nudge.js";
import { leaveBrowse } from "./projects.js";
import { addTerms, resetTerms } from "./glossary.js";
import { tellLevel } from "./level.js";

// ---------- chrome ----------

function tabActive(s, agent) {
  const seen = S.activity.get(s.id + "|" + agent) || 0;
  if (Date.now() - seen < ACTIVE_MS) return true;
  return agent === "main" && s.active;
}

// ---------- session picker (header button + listbox dropdown) ----------

const PICK_HOLD_MS = 120000; // a hand pick holds the page this long before follow may move it
const FOLLOW_DWELL_MS = 15000; // after follow moves, stay put this long so two busy sessions don't flip-flop
const pickBtn = $("pick-btn");
const pop = $("pick-pop");
const filter = $("pick-filter");
const list = $("pick-list");
const yBtn = $("pick-yday-btn");
const yList = $("pick-yday");
const followBtn = $("pick-follow");
let showYesterday = false;
let activeKey = null;
let followedAt = 0;
let listSig = ""; // what the open list was last built from; unchanged data skips the rebuild

// 0 working now, 1 earlier today, 2 yesterday, -1 older (not listed). Local dates.
function groupOf(s) {
  if (s.active) return 0;
  const day = new Date(s.last_change * 1000).toDateString();
  const now = new Date();
  if (day === now.toDateString()) return 1;
  now.setDate(now.getDate() - 1);
  return day === now.toDateString() ? 2 : -1;
}

function ago(sec) {
  const m = Math.floor((Date.now() / 1000 - sec) / 60);
  return m < 1 ? "now" : m < 60 ? `${m}m` : `${Math.floor(m / 60)}h`;
}

function helperTitle(s, agent) {
  return s.agent_titles?.[agent] || agent.slice(0, 8);
}

export function renderTabs() {
  const s = S.browse ? null : S.sessions.find((x) => x.id === S.tab?.sid);
  const agent = S.tab?.agent || "main";
  const on = !!s && tabActive(s, agent);
  $("pick-dot").className = on ? "dot" : "dot idle";
  $("pick-state").textContent = s ? (on ? "Working: " : "Idle: ") : "";
  $("pick-title").textContent = s
    ? (agent === "main" ? s.title : `helper: ${helperTitle(s, agent)}`)
    : S.sessions.length ? "Pick a session" : "No sessions yet";
  const helpers = s ? s.agents.length - 1 : 0;
  $("pick-meta").textContent = s ? sessionName(s) + (helpers ? ` · ${helpers} ${helpers === 1 ? "helper" : "helpers"}` : "") : "";
  const g = S.sessions.map(groupOf);
  $("pick-count").textContent = `${g.filter((x) => x === 0).length} working, ${g.filter((x) => x === 0 || x === 1).length} today`;
  const followed = S.follow && s && S.followed === s.id;
  $("follow-chip").hidden = !followed;
  if (followed) $("follow-title").textContent = s.title;
  followBtn.setAttribute("aria-pressed", String(S.follow));
  if (!pop.hidden) renderList();
}

function option(s, agent) {
  const main = agent === "main";
  const o = el("div", main ? "pick-opt" : "pick-opt sub");
  o.setAttribute("role", "option");
  o.dataset.key = s.id + "|" + agent;
  o.dataset.sid = s.id;
  o.dataset.agent = agent;
  o.setAttribute("aria-selected", String(!S.browse && S.tab?.sid === s.id && S.tab.agent === agent));
  if (main) {
    const on = tabActive(s, agent);
    const dot = el("span", on ? "dot" : "dot idle");
    dot.setAttribute("aria-hidden", "true");
    o.append(dot, el("span", "pick-name", s.title), el("span", "sr", on ? " (working)" : " (idle)"),
      el("small", null, `${sessionName(s)} · ${ago(s.last_change)}`));
  } else {
    o.append(el("span", "pick-name", `↳ helper: ${helperTitle(s, agent)}`));
  }
  return o;
}

function renderList() {
  const q = filter.value.trim().toLowerCase();
  const groups = [[], [], []];
  for (const s of S.sessions) {
    const g = groupOf(s);
    if (g < 0) continue;
    const hay = [s.title, sessionName(s), s.project, ...Object.values(s.agent_titles || {})].join("\n").toLowerCase();
    if (!q || hay.includes(q)) groups[g].push(s);
  }
  const sig = JSON.stringify([q, showYesterday, S.browse ? null : S.tab, groups.map((ss) => ss.map((s) => [
    s.id, s.title, sessionName(s), ago(s.last_change), s.agents.map((a) => (a === "main" ? tabActive(s, a) : helperTitle(s, a)))]))]);
  if (sig === listSig) return;
  listSig = sig;
  const rows = (ss) => ss.flatMap((s) => s.agents.map((a) => option(s, a)));
  const parts = [];
  [["Working now", groups[0]], ["Earlier today", groups[1]]].forEach(([label, ss], i) => {
    if (!ss.length) return;
    const g = el("div", "pick-group");
    g.setAttribute("role", "group");
    const lab = el("div", "pick-lab", label);
    lab.id = `pick-lab${i}`;
    lab.setAttribute("role", "presentation");
    g.setAttribute("aria-labelledby", lab.id);
    g.append(lab, ...rows(ss));
    parts.push(g);
  });
  list.replaceChildren(...parts);
  list.hidden = !parts.length;
  yBtn.hidden = !groups[2].length;
  yBtn.setAttribute("aria-expanded", String(showYesterday));
  yBtn.textContent = `${showYesterday ? "▾" : "▸"} Yesterday (${groups[2].length})`;
  yList.hidden = !showYesterday || !groups[2].length;
  yList.replaceChildren(...(showYesterday ? rows(groups[2]) : []));
  const empty = !parts.length && !groups[2].length;
  $("pick-empty").hidden = !empty;
  $("pick-empty").textContent = q ? "No sessions match." : "No sessions from today or yesterday.";
  const opts = options();
  opts.forEach((o, i) => { o.id = `pick-o${i}`; });
  setActive(opts.find((o) => o.dataset.key === activeKey) || opts.find((o) => o.getAttribute("aria-selected") === "true") || opts[0]);
}

function options() {
  return [...pop.querySelectorAll('[role="option"]')];
}

function setActive(o, scroll = false) {
  for (const x of options()) x.classList.toggle("act", x === o);
  activeKey = o ? o.dataset.key : null;
  if (o) {
    filter.setAttribute("aria-activedescendant", o.id);
    if (scroll) o.scrollIntoView?.({ block: "nearest" });
  } else {
    filter.removeAttribute("aria-activedescendant");
  }
}

function pick(sid, agent) {
  closePicker(true);
  setFollow(false);
  S.pickedAt = Date.now();
  selectTab(sid, agent);
}

export function openPicker() {
  if (!pop.hidden) return filter.focus();
  pop.hidden = false;
  listSig = "";
  pickBtn.setAttribute("aria-expanded", "true");
  filter.value = "";
  activeKey = S.tab && !S.browse ? S.tab.sid + "|" + S.tab.agent : null;
  renderList();
  pop.querySelector(".pick-opt.act")?.scrollIntoView?.({ block: "nearest" });
  filter.focus();
}

export function closePicker(focusBtn = false) {
  if (pop.hidden) return;
  pop.hidden = true;
  pickBtn.setAttribute("aria-expanded", "false");
  if (focusBtn) pickBtn.focus();
}

export function setFollow(on) {
  S.follow = on;
  if (on) S.pickedAt = 0;
  else S.followed = null;
  renderTabs();
}

// A live edit or Bash in another session moves the page there, unless the viewer picked a session lately.
function maybeFollow(ev) {
  if (ev.type !== "edit" && ev.type !== "bash") return;
  if (!S.follow || S.browse || !S.tab || ev.session_id === S.tab.sid) return;
  // don't pull the page away while Bevo is answering or the viewer is in the answer card
  if ([...document.querySelectorAll(".ask-card")].some((c) => c.dataset.busy || c.matches(":focus-within"))) return;
  const agent = ev.agent_id || "main";
  const s = S.sessions.find((x) => x.id === ev.session_id);
  if (!s || !s.agents.includes(agent)) return; // not listed yet: refreshSoon runs, the next edit or Bash follows
  const now = Date.now();
  if (now - S.pickedAt <= PICK_HOLD_MS || now - followedAt < FOLLOW_DWELL_MS) return;
  followedAt = now;
  S.followed = ev.session_id;
  selectTab(ev.session_id, agent);
}

pickBtn.addEventListener("click", () => (pop.hidden ? openPicker() : closePicker(false)));
filter.addEventListener("input", renderList);
// One delegated listener: options are rebuilt on live updates, so a per-row listener could die mid-click.
pop.addEventListener("click", (e) => {
  const o = e.target.closest('[role="option"]');
  if (o) pick(o.dataset.sid, o.dataset.agent);
});
yBtn.addEventListener("click", () => { showYesterday = !showYesterday; renderList(); });
followBtn.addEventListener("click", () => setFollow(!S.follow));
$("follow-stay").addEventListener("click", () => setFollow(false));
pop.addEventListener("keydown", (e) => {
  const opts = options();
  const i = opts.findIndex((o) => o.dataset.key === activeKey);
  if (e.key === "Escape") {
    e.preventDefault();
    closePicker(true);
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!opts.length) return;
    const step = e.key === "ArrowDown" ? 1 : -1;
    setActive(opts[i < 0 ? 0 : Math.min(opts.length - 1, Math.max(0, i + step))], true);
    filter.focus();
  } else if (e.key === "Enter" && e.target === filter) {
    e.preventDefault();
    if (opts[i]) pick(opts[i].dataset.sid, opts[i].dataset.agent);
  }
});
document.addEventListener("click", (e) => {
  if (!pop.hidden && !e.target.closest(".pick")) closePicker(false);
});
$("pick").addEventListener("focusout", (e) => {
  if (e.relatedTarget && !$("pick").contains(e.relatedTarget)) closePicker(false);
});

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
    loading: true, buffer: [], chapters: {}, results: new Map(), summaries: new Map(), asks: new Map(),
  });
  resetTerms();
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
  S.chapters = hist.chapters || {};
  const lvl = S.level;
  for (const pass of [false, true]) { // any saved summary, then the ones at the viewer's level win
    for (const r of hist.explanations || []) {
      if (r.kind === "chapter" && r.chapter_key && r.text && (!pass || r.level === lvl)) S.summaries.set(r.chapter_key, r.text);
    }
  }
  addTerms((hist.explanations || []).filter((r) => r.kind === "terms" && (r.agent_id || "main") === agent));
  for (const r of hist.explanations || []) { // "You asked" lines under their step in the Story
    if (r.kind === "ask" && r.tool_use_id && r.question && r.text && (r.agent_id || "main") === agent) {
      if (!S.asks.has(r.tool_use_id)) S.asks.set(r.tool_use_id, []);
      S.asks.get(r.tool_use_id).push({ question: r.question, text: r.text });
    }
  }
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
    if (dropped) tellLevel(); // a restarted server is back at its default level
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
      maybeFollow(ev);
      if (!s || !s.agents.includes(ev.agent_id)) refreshSoon();
      else renderTabs();
    }
    if (S.browse || !S.tab || ev.session_id !== S.tab.sid) return;
    if (S.loading) S.buffer.push(ev);
    else onLive(ev);
  };
}
