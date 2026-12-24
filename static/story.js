import { S, $, el, sessionName, itemLabel, chapterRuns, phaseName, resultMark, failLine, failLabel, tailLines } from "./state.js";
import { jump } from "./timeline.js";
import { addTerms } from "./glossary.js";

// ---------- story: every step with its explanation ----------

export function explain(it) {
  return S.bubbles.get(it.tid)?.text || (it.note || "").trim().split(/(?<=[.!?])\s+/).slice(0, 2).join(" ");
}

export const level = () => S.level;

const asked = new Map(); // "sid|tid" -> "busy" or the text to show where the Explain button was
let askVer = 0;
const opened = new Set(); // "sid|tid" of failure outputs the viewer expanded

// An Ask Bevo answer about a step; it shows under that step if the tab is still open (else on return, from history).
export function addAsk(sid, agent, tid, question, text) {
  if (S.tab?.sid !== sid || S.tab?.agent !== agent) return;
  putAsk(tid, question, text);
  askVer++;
  renderLog();
}

// The same question about the same step shows once, with its latest answer.
export function putAsk(tid, question, text) {
  const q = question.toLowerCase();
  const rest = (S.asks.get(tid) || []).filter((x) => x.question.toLowerCase() !== q);
  S.asks.set(tid, [...rest, { question, text }]);
}

const answered = new Map(); // "sid|tid" -> bubble, so an answer that lands after a tab switch shows on return

async function askExplain(it) {
  const tab = S.tab;
  const key = tab.sid + "|" + it.tid;
  asked.set(key, "busy");
  askVer++;
  renderLog();
  let msg = null;
  try {
    const r = await fetch("/api/explain", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: tab.sid, agent_id: tab.agent, tool_use_id: it.tid, level: level() }),
    });
    const body = await r.json().catch(() => ({}));
    if (r.ok && body.text) {
      answered.set(key, { type: "bubble", session_id: tab.sid, agent_id: tab.agent, tool_use_id: it.tid, text: body.text, terms: body.terms || [] });
      if (S.tab?.sid === tab.sid && S.tab.agent === tab.agent) addTerms(body.terms);
    } else if (r.status === 404) {
      msg = "This step isn't in the session anymore.";
    } else {
      msg = (typeof body.detail === "string" && body.detail) || "Bevo couldn't explain this step right now.";
    }
  } catch {
    msg = "Couldn't reach the server.";
  }
  if (msg) asked.set(key, msg);
  else asked.delete(key);
  askVer++;
  renderLog();
}

function stepRow(it, i, btns) {
  const li = el("li");
  const b = el("button", "log-item");
  b.type = "button";
  b.dataset.n = String(i + 1);
  const why = explain(it);
  b.append(el("span", `log-what k-${it.type}`, itemLabel(it)));
  if (why) b.append(el("span", "log-why", why));
  b.addEventListener("click", () => jump(i));
  btns[i] = b;
  li.append(b);
  const r = S.results.get(it.tid), m = resultMark(r);
  if (m) {
    const res = el("div", `log-res ${m.cls}`);
    const mark = el("span", `mark ${m.cls}`, m.sym);
    const why = r.ok || r.stopped ? "" : failLine(r);
    const rest = tailLines(r);
    const more = rest.length > 1 || (rest[0] || "").trim().length > 160; // only when "more" shows something new
    const label = () => [mark, ...(m.sr ? [el("span", "sr", m.sr)] : []), ...(r.ok || r.stopped ? [] : [el("span", "log-fail", failLabel(r))]),
      ...(why ? [el("span", "log-err", why)] : [])];
    if (r.ok || r.stopped || !more) {
      res.append(...label());
    } else {
      const key = S.tab.sid + "|" + it.tid;
      const d = el("details", "log-out");
      d.open = opened.has(key);
      d.addEventListener("toggle", () => (d.open ? opened.add(key) : opened.delete(key)));
      const sum = el("summary");
      sum.append(...label());
      d.append(sum, el("pre", null, r.output_tail));
      res.append(d);
    }
    li.append(res);
  }
  (S.asks.get(it.tid) || []).forEach((q) => {
    const key = `ask|${S.tab.sid}|${it.tid}|${q.question.toLowerCase()}`;
    const d = el("details", "log-asked");
    d.open = opened.has(key);
    d.addEventListener("toggle", () => (d.open ? opened.add(key) : opened.delete(key)));
    d.append(el("summary", null, `You asked: ${q.question}`), el("p", null, q.text));
    li.append(d);
  });
  if (!S.bubbles.has(it.tid)) {
    const state = asked.get(S.tab.sid + "|" + it.tid);
    const failed = state && state !== "busy";
    if (failed) li.append(el("p", "log-ask-msg", state));
    const x = el("button", "log-explain", state === "busy" ? "Explaining…" : failed ? "Try again" : "Explain");
    x.type = "button";
    x.disabled = state === "busy";
    x.setAttribute("aria-label", failed ? `Try explaining step ${i + 1} again` : `Explain step ${i + 1}`);
    x.addEventListener("click", () => askExplain(it));
    li.append(x);
  }
  return li;
}

function chapterBox(run, btns) {
  const sec = el("li", `chap ph-${run.phase}`);
  const n = run.idx.length;
  const h = el("h4", "chap-head");
  h.append(el("span", "sw"), el("span", "chap-name", phaseName(run.phase)), el("span", "chap-n", `· ${n} step${n === 1 ? "" : "s"}`));
  sec.append(h);
  const sum = run.ch && S.summaries.get(run.ch.key);
  const first = run.idx.map((i) => S.items[i]).find((it) => explain(it));
  if (run.first && sum) sec.append(el("p", "chap-sum", sum));
  else if (run.first && first) sec.append(el("p", "chap-sum pending", explain(first)));
  const ol = el("ol", "chap-steps");
  for (const i of run.idx) ol.append(stepRow(S.items[i], i, btns));
  sec.append(ol);
  return sec;
}

let logDrawn = {};
let btns = [];
export function renderLog() {
  const box = $("log");
  if (box.hidden) return;
  const ol = $("log-list");
  for (const [k, b] of answered) { // answers that came back while another tab was open
    if (S.tab && b.session_id === S.tab.sid && b.agent_id === S.tab.agent) {
      if (!S.bubbles.has(b.tool_use_id)) S.bubbles.set(b.tool_use_id, b);
      answered.delete(k);
    }
  }
  const chs = S.chapters[S.tab?.agent];
  const sig = [S.items.length, S.bubbles.size, S.results.size, S.summaries.size, askVer].join("|");
  if (logDrawn.sig !== sig || logDrawn.tab !== S.tab || logDrawn.chs !== chs) {
    logDrawn = { sig, tab: S.tab, chs };
    const keep = ol.scrollTop;
    btns = [];
    const out = [];
    const shown = new Set(); // a chapter split into several runs: prompt and summary on its first run only
    for (const run of chapterRuns()) {
      run.first = !run.ch || !shown.has(run.ch);
      if (run.ch) shown.add(run.ch);
      if (run.first && run.ch?.prompt) {
        const p = el("li", "chap-prompt");
        p.append(el("h3", null, run.ch.prompt));
        out.push(p);
      }
      out.push(chapterBox(run, btns));
    }
    ol.replaceChildren(...out);
    ol.scrollTop = keep;
    if (!S.items.length) ol.append(el("li", "msg", "Steps show up here as Claude works."));
  }
  ol.querySelectorAll("[aria-current]").forEach((x) => x.removeAttribute("aria-current"));
  const cur = btns[S.cursor];
  if (cur) {
    cur.setAttribute("aria-current", "step");
    cur.scrollIntoView?.({ block: "nearest" });
  }
}

export function toggleLog() {
  const box = $("log");
  box.hidden = !box.hidden;
  $("log-btn").setAttribute("aria-expanded", String(!box.hidden));
  document.querySelector(".body").classList.toggle("log-open", !box.hidden);
  logDrawn = {};
  renderLog();
}

export async function copyStory() {
  const s = S.sessions.find((x) => x.id === S.tab?.sid);
  const lines = S.items.map((it, i) => `${i + 1}. ${itemLabel(it)}: ${explain(it) || "(no explanation)"}`);
  const text = `What Claude did${s ? ` in ${sessionName(s)}` : ""}:\n` + lines.join("\n");
  try {
    await navigator.clipboard.writeText(text);
    $("log-copy").textContent = "Copied";
  } catch {
    $("log-copy").textContent = "Couldn't copy";
  }
  setTimeout(() => { $("log-copy").textContent = "Copy as text"; }, 2000);
}
