import { setRobotState, say } from "./robot.js";
import { S, $, el, ms, rel, stepLine, itemLabel, chapterRuns, phaseName, BUDGET_MS, CATCH_UP_MS } from "./state.js";
import { renderEdit, renderBash, message } from "./editor.js";
import { renderTree, renderStat } from "./sessions.js";
import { renderLog } from "./story.js";
import { addTerms } from "./glossary.js";

export async function show(i, animate, tok, picked = false) {
  const it = S.items[i];
  if (!it) return;
  if (it.type !== "edit" && !picked && S.codeOnScreen) { // unless picked on the timeline: keep the last edit's code up, show the step above it
    $("note").textContent = stepLine(it);
    renderTimeline();
    const b = S.bubbles.get(it.tid);
    if (b) say(b.text);
    return;
  }
  $("note").textContent = it.note ? `✎ "${it.note}"` : "";
  $("file").textContent = it.type === "edit" ? `${it.kind} · ${rel(it.file)}` : it.type === "bash" ? "Bash" : it.tool;
  renderTree();
  renderTimeline();
  const b = S.bubbles.get(it.tid);
  if (b) say(b.text);
  if (it.type === "bash") return renderBash(it);
  if (it.type === "step") {
    S.codeOnScreen = false;
    return message(stepLine(it));
  }
  const behind = S.target - i; // live edits queued behind this one: type faster to catch up
  await renderEdit(it, animate, tok, behind > 1 ? CATCH_UP_MS : BUDGET_MS);
}

// ---------- playback ----------

export async function pump() {
  const tok = S.token;
  if (S.playing === tok) return;
  S.playing = tok;
  renderControls();
  while (S.token === tok) {
    if (S.cursor < S.target) {
      S.cursor++;
      await show(S.cursor, true, tok);
      continue;
    }
    if (S.replaying) { // replay caught up: back to live, play whatever queued meanwhile
      S.replaying = false;
      S.live = true;
      S.target = S.items.length - 1;
      S.liveSeen = S.target;
      continue;
    }
    break;
  }
  if (S.playing === tok) S.playing = 0;
  renderControls();
}

export function cancel() {
  S.token++;
  S.playing = 0;
}

export function jump(i) {
  if (!S.items.length) return;
  i = Math.max(0, Math.min(S.items.length - 1, i));
  cancel();
  S.live = false;
  S.replaying = false;
  S.cursor = S.target = i;
  show(i, false, S.token, true);
  renderControls();
}

export function replay() {
  if (!S.items.length) return;
  if (S.playing && S.replaying) { // pause
    cancel();
    S.live = false;
    S.replaying = false;
    S.target = S.cursor;
    renderControls();
    return;
  }
  cancel();
  S.live = false;
  S.replaying = true;
  S.cursor = Math.max(-1, S.cursor - 1); // replay the current edit too
  S.target = S.items.length - 1;
  pump();
}

export function goLive() {
  cancel();
  S.replaying = false;
  S.live = true;
  S.target = S.items.length - 1;
  if (S.liveSeen >= S.target) {
    S.cursor = S.target;
    show(S.cursor, false, S.token);
  } else {
    S.cursor = S.liveSeen;
  }
  S.liveSeen = S.target;
  pump();
}

// ---------- ingest ----------

export function ingest(ev, live) {
  const tid = ev.tool_use_id || "";
  if (ev.type === "bubble") {
    if (tid) S.bubbles.set(tid, ev);
    if ((ev.agent_id || "main") === S.tab.agent) addTerms(ev.terms);
    if (live) renderLog();
    if (live) {
      const idx = S.items.findIndex((x) => x.tid === tid);
      if (idx >= 0 && idx <= S.cursor && (S.live || idx === S.cursor)) say(ev.text);
    }
    return false;
  }
  if (ev.type === "chapter_summary") {
    if (ev.chapter_key && ev.text) S.summaries.set(ev.chapter_key, ev.text);
    if (live) renderTimeline();
    return false;
  }
  if (ev.type === "chapters") {
    S.chapters[ev.agent_id] = ev.chapters || [];
    if (live && ev.agent_id === S.tab.agent) renderTimeline();
    return false;
  }
  if (ev.agent_id !== S.tab.agent) return false;
  const t = ms(ev.ts);
  if (t) {
    S.firstTs = S.firstTs ? Math.min(S.firstTs, t) : t;
    S.lastTs = Math.max(S.lastTs, t);
  }
  if (ev.type === "edit") {
    S.notes.set(tid, { note: ev.note, kind: ev.kind });
    return false;
  }
  if (ev.type === "result") {
    if (tid) S.results.set(tid, ev);
    if (live) {
      if (ev.ok === false || ev.stopped) setRobotState("squint");
      const cur = S.items[S.cursor];
      if (cur?.tid === tid && $("code").dataset.bash === tid) renderBash(cur); // the card on screen gets its outcome
      renderTimeline();
    }
    return false;
  }
  if (ev.type === "error") {
    if (live) setRobotState("squint");
    return false;
  }
  if (ev.type !== "edit_result" && ev.type !== "bash" && ev.type !== "step") return false;
  const key = ev.type + ":" + tid;
  if (tid && S.seen.has(key)) return false;
  S.seen.add(key);
  if (ev.type === "bash") {
    S.items.push({ type: "bash", tid, ts: t, note: ev.note, command: ev.command });
  } else if (ev.type === "step") {
    S.items.push({ type: "step", tid, ts: t, note: ev.note, tool: ev.tool, detail: ev.detail || "" });
  } else {
    const n = S.notes.get(tid) || {};
    S.items.push({
      type: "edit", tid, ts: t, note: n.note || "", kind: n.kind || "Edit",
      file: ev.file_path, patch: ev.patch, original: ev.original_file,
      added: ev.added || 0, removed: ev.removed || 0,
    });
  }
  return true;
}

export function onLive(ev) {
  if (!ingest(ev, true)) return;
  renderStat();
  renderTimeline();
  if (S.live) {
    S.target = S.items.length - 1;
    S.liveSeen = S.target;
    pump();
  } else {
    renderControls();
  }
}

export function tickPos(i) {
  const n = S.items.length;
  const t0 = S.items[0]?.ts, t1 = S.items[n - 1]?.ts;
  if (n < 2) return 50;
  if (t0 && t1 && t1 > t0 && S.items[i].ts) return 2 + 96 * (S.items[i].ts - t0) / (t1 - t0);
  return 2 + 96 * i / (n - 1);
}

let segsDrawn = {};
function renderSegments() {
  const box = $("segs");
  const runs = chapterRuns();
  const sig = S.items.length + "|" + runs.map((r) => r.phase + r.idx.length).join(",");
  if (segsDrawn.sig === sig && segsDrawn.tab === S.tab) return;
  segsDrawn = { sig, tab: S.tab };
  box.replaceChildren();
  if (!S.items.length || !(S.chapters[S.tab?.agent] || []).length) return;
  const edge = (i) => (i <= 0 ? 0 : i >= S.items.length ? 100 : (tickPos(i - 1) + tickPos(i)) / 2);
  for (const r of runs) {
    const a = r.idx[0], b = r.idx[r.idx.length - 1];
    const left = edge(a), right = edge(b + 1);
    const seg = el("div", `seg ph-${r.phase}`);
    seg.style.left = left + "%";
    seg.style.width = Math.max(0.5, right - left) + "%";
    const name = phaseName(r.phase);
    seg.title = `${name} · ${r.idx.length} step${r.idx.length === 1 ? "" : "s"}`;
    const lab = el("span", "seg-lab", name);
    seg.append(lab);
    seg.addEventListener("click", (e) => { e.stopPropagation(); jump(a); });
    box.append(seg);
  }
  for (const lab of box.querySelectorAll(".seg-lab")) { // the name only where it fits
    if (lab.offsetWidth > lab.parentNode.clientWidth - 6) lab.hidden = true;
  }
}

let resizeTimer = 0;
addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { segsDrawn = {}; if (S.tab) renderSegments(); }, 150);
});

export function renderTimeline() {
  const ticks = $("ticks");
  const resSig = S.items.length + "|" + S.results.size;
  if (ticks.dataset.sig !== resSig || ticks.childElementCount !== S.items.length) {
    ticks.dataset.sig = resSig;
    ticks.replaceChildren();
    S.items.forEach((it, i) => {
      const r = S.results.get(it.tid);
      const res = r && !r.stopped ? (r.ok ? " v" : " x") : "";
      const t = el("div", "tick" + (it.type === "bash" ? " b" : it.type === "step" ? " s" : it.kind === "Write" ? " w" : "") + res);
      t.style.left = tickPos(i) + "%";
      ticks.append(t);
    });
  }
  renderSegments();
  const n = S.items.length;
  const bar = $("bar");
  bar.setAttribute("aria-valuemax", String(Math.max(1, n)));
  bar.setAttribute("aria-valuenow", String(Math.max(1, S.cursor + 1)));
  const cur = S.items[S.cursor];
  const run = cur && (S.chapters[S.tab?.agent] || []).length ? chapterRuns().find((r) => r.idx.includes(S.cursor)) : null;
  const ph = run ? ` · ${phaseName(run.phase)}` : "";
  bar.setAttribute("aria-valuetext", cur ? `step ${S.cursor + 1} of ${n}${ph}, ${itemLabel(cur)}` : "no steps");
  const head = $("playhead");
  head.hidden = S.cursor < 0;
  if (S.cursor >= 0) head.style.left = tickPos(S.cursor) + "%";
  $("pos").textContent = `step ${S.cursor + 1} / ${n}${ph}`;
  renderLog();
}

export function renderControls() {
  const play = $("play");
  play.textContent = S.playing && S.replaying ? "⏸" : "▶";
  play.setAttribute("aria-label", S.playing && S.replaying ? "Pause replay" : "Replay from here");
  const live = $("live");
  const fresh = S.items.length - 1 - S.liveSeen;
  live.hidden = S.live;
  live.textContent = fresh > 0 ? `${fresh} new · jump to live` : "back to live";
}
