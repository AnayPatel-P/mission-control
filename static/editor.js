import { S, $, el, BUDGET_MS, DELETE_PAUSE_MS, reduceMotion, splitLines, langOf, highlight, resultMark, failLine } from "./state.js";
import { cancel, show, pump } from "./timeline.js";
import { level, addAsk } from "./story.js";
import { addTerms } from "./glossary.js";

// ---------- code pane: typing replay, diffs, Bash cards ----------

// Context lines show at once; only added lines type, at a human pace (20 ms a character)
// for small edits, sped up so even a big file finishes within budgetMs.
export function typingPlan(patchLines, budgetMs = BUDGET_MS) {
  const instant = [], typed = [];
  for (const l of patchLines) {
    if (l[0] === "+") typed.push(l.slice(1));
    else if (l[0] === " ") instant.push(l.slice(1));
  }
  const chars = typed.reduce((n, l) => n + l.length + 1, 0); // +1 for each newline
  return { instant, typed, msPerChar: chars ? Math.min(25, Math.min(budgetMs, Math.max(1500, chars * 20)) / chars) : 25 };
}

function sleep(msDelay, tok) {
  return new Promise((done) => setTimeout(done, S.token === tok ? msDelay : 0));
}

export function message(text) {
  S.codeOnScreen = false;
  shownEdit = null;
  const code = $("code");
  delete code.dataset.bash;
  code.replaceChildren(el("p", "msg", text));
  keepCard();
}

// ---------- lines of an edit ----------

export function buildLines(it) {
  const out = [];
  const hunks = it.patch || [];
  const push = (raw, n) => {
    const p = raw[0], s = raw.slice(1);
    if (p === "-") out.push({ t: "-", s });
    else if (p === "+") out.push({ t: "+", s, n: n.v++ });
    else if (p === " ") out.push({ t: " ", s, n: n.v++ });
    return p;
  };
  if (typeof it.original === "string") {
    const orig = splitLines(it.original);
    let o = 0;
    const n = { v: 1 };
    for (const h of hunks) {
      const start = h.oldLines === 0 ? h.oldStart : h.oldStart - 1;
      while (o < start && o < orig.length) out.push({ t: " ", s: orig[o++], n: n.v++ });
      for (const raw of h.lines) {
        const p = push(raw, n);
        if (p === "-" || p === " ") o++;
      }
    }
    while (o < orig.length) out.push({ t: " ", s: orig[o++], n: n.v++ });
  } else {
    hunks.forEach((h, i) => {
      if (i > 0 || h.oldStart > 1) out.push({ t: "gap" });
      const n = { v: h.newStart || 1 };
      for (const raw of h.lines) push(raw, n);
    });
  }
  return out;
}

// ---------- rendering an edit ----------

export function lineRow(l, diff) {
  const row = el("div", "ln");
  if (l.t === "gap") {
    row.classList.add("gap");
    row.append(el("span", "no", ""), el("span", "src", "⋯"));
    return { row, src: null };
  }
  if (diff && l.t === "+") row.classList.add("t-add");
  if (diff && l.t === "-") row.classList.add("t-del");
  const src = el("span", "src");
  row.append(el("span", "no", l.n != null ? String(l.n) : ""));
  if (l.n != null && l.t !== "-") {
    row.dataset.n = String(l.n);
    row.tabIndex = -1; // arrow keys move between lines inside the code region
  }
  if (diff) row.append(el("span", "sg", l.t === " " ? " " : l.t));
  row.append(src);
  return { row, src };
}

function follow(row) {
  const c = $("code");
  const top = row.offsetTop;
  if (top < c.scrollTop || top + row.offsetHeight > c.scrollTop + c.clientHeight) {
    c.scrollTop = Math.max(0, top - c.clientHeight / 2);
  }
}

export function highlightLater(rows, lang, tok) {
  if (!lang) return;
  let i = 0;
  const step = () => {
    if (S.token !== tok) return;
    for (const end = Math.min(rows.length, i + 300); i < end; i++) highlight(rows[i].src, rows[i].s, lang);
    if (i < rows.length) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function typeRows(rows, msPerChar, lang, tok) {
  return new Promise((done) => {
    const caret = el("span", "caret");
    let i = 0, pos = 0, last = performance.now();
    const frame = (now) => {
      if (S.token !== tok) return done();
      let chunk = Math.ceil((now - last) / msPerChar);
      last = now;
      while (chunk > 0 && i < rows.length) {
        const r = rows[i];
        const take = Math.min(chunk, r.s.length + 1 - pos);
        pos += take;
        chunk -= take;
        if (pos > r.s.length) {
          highlight(r.src, r.s, lang); // once per finished line
          i++;
          pos = 0;
        } else {
          r.src.textContent = r.s.slice(0, pos);
          r.src.append(caret);
        }
      }
      if (i < rows.length) {
        rows[i].row.hidden = false; // lines appear as they're typed, not as an empty skeleton
        if (!rows[i].src.contains(caret)) rows[i].src.append(caret);
        follow(rows[i].row);
        requestAnimationFrame(frame);
      } else {
        done();
      }
    };
    requestAnimationFrame(frame);
  });
}

export function renderEdit(it, animate, tok, budgetMs = BUDGET_MS) {
  S.codeOnScreen = true;
  shownEdit = it;
  const diff = S.mode === "diff";
  const lang = langOf(it.file);
  const typing = animate && !diff && !reduceMotion.matches;
  // Typing mode shows removed lines too while animating: they flash red, then go, then the new lines type in.
  const lines = buildLines(it).filter((l) => diff || typing || l.t !== "-");
  const frag = document.createDocumentFragment();
  const instant = [], blocks = []; // blocks: [{dels: [row], adds: [{row, src, s}]}] in file order
  let firstChange = null, block = null;
  for (const l of lines) {
    const { row, src } = lineRow(l, diff);
    if (l.t === "-" && !diff) row.classList.add("t-del", "doomed");
    frag.append(row);
    if (!src) { block = null; continue; }
    if (l.t !== " " && !firstChange) firstChange = row;
    if (typing && l.t !== " ") {
      if (!block || (l.t === "-" && block.adds.length)) blocks.push(block = { dels: [], adds: [] });
      if (l.t === "-") {
        src.textContent = l.s;
        instant.push({ src, s: l.s });
        block.dels.push(row);
      } else {
        row.hidden = true;
        block.adds.push({ row, src, s: l.s });
      }
      continue;
    }
    block = null;
    src.textContent = l.s;
    instant.push({ src, s: l.s });
  }
  const code = $("code");
  const maxNo = lines.reduce((m, l) => Math.max(m, l.n || 0), 0);
  code.style.setProperty("--nw", `${String(maxNo).length + 1.5}ch`);
  delete code.dataset.bash;
  code.replaceChildren(frag);
  if (!lines.length) code.append(el("p", "msg", "This edit has no line changes."));
  keepCard();
  highlightLater(instant, lang, tok);
  if (!blocks.length) {
    if (firstChange) follow(firstChange);
    return Promise.resolve();
  }
  const plan = typingPlan(lines.filter((l) => l.t !== "gap").map((l) => l.t + l.s), budgetMs);
  return (async () => {
    for (const bl of blocks) {
      if (S.token !== tok) return;
      if (bl.dels.length) {
        follow(bl.dels[0]);
        await sleep(DELETE_PAUSE_MS, tok);
        if (S.token !== tok) return;
        for (const r of bl.dels) r.remove();
      }
      await typeRows(bl.adds, plan.msPerChar, lang, tok);
    }
  })();
}

export function renderBash(it) {
  S.codeOnScreen = false;
  shownEdit = null;
  const row = el("div", "ln ran");
  row.append(el("span", "no", ""), el("span", "src", it.command));
  const code = $("code");
  code.dataset.bash = it.tid;
  const r = S.results.get(it.tid), m = resultMark(r);
  if (!m) {
    code.replaceChildren(row);
    return keepCard();
  }
  const out = el("div", `ran-out ${m.cls}`);
  const head = el("p", "ran-res");
  head.append(el("span", `mark ${m.cls}`, m.sym));
  if (m.sr) head.append(el("span", "sr", m.sr));
  head.append(el("span", null, r.stopped ? " Stopped before it finished" : r.ok ? " Finished" : ` Failed${r.exit_code != null ? ` (exit code ${r.exit_code})` : ""}`));
  out.append(head);
  const why = !r.ok && !r.stopped && failLine(r);
  if (why) out.append(el("p", "ran-why", why));
  if (r.output_tail) out.append(el("pre", "ran-tail", r.output_tail));
  code.replaceChildren(row, out);
  keepCard();
}

export function setMode(mode) {
  if (S.mode === mode) return;
  S.mode = mode;
  $("mode-typing").setAttribute("aria-pressed", String(mode === "typing"));
  $("mode-diff").setAttribute("aria-pressed", String(mode === "diff"));
  if (S.cursor < 0) return;
  const wasPlaying = S.playing;
  cancel();
  show(S.cursor, false, S.token);
  if (wasPlaying || S.cursor < S.target) pump();
}

// ---------- Ask Bevo: the cream answer card ----------

let shownEdit = null; // the edit whose code is on screen (line numbers are that file as of that step)
let inflight = null; // AbortController of the one question this page has out
const ASK_BUSY = "Bevo is answering another question. Try again in a moment.";

async function postAsk(body, signal) {
  try {
    const r = await fetch("/api/ask", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal,
    });
    if (r.status === 429) return { error: ASK_BUSY };
    if (r.status === 422) return { error: "Couldn't ask: keep the question under 2,000 characters." };
    if (r.status === 403) return { error: "This page needs its key. Open the link mission-control printed in the terminal." };
    const b = await r.json().catch(() => ({}));
    if (r.ok && b.error) return { error: typeof b.message === "string" && b.message ? b.message : "Bevo couldn't answer right now." };
    if (r.ok && typeof b.answer === "string") return { answer: b.answer, terms: b.terms };
    return { error: "Bevo couldn't answer right now." };
  } catch (err) {
    return { error: err.name === "AbortError" ? "Stopped. Ask again when you're ready." : "Couldn't reach the server. Is mission-control still running?" };
  }
}

// base(): the request minus question, level and history. onClose(): where focus goes back to.
export function makeCard(title, base, onClose) {
  const box = el("section", "ask-card");
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", "Bevo's answer");
  box.tabIndex = -1;
  const head = el("div", "ask-head");
  const x = el("button", "ask-x", "×");
  x.type = "button";
  x.setAttribute("aria-label", "Close Bevo's answer");
  head.append(el("h3", null, title), x);
  const thread = el("div", "ask-thread");
  thread.setAttribute("aria-live", "polite");
  const wait = el("p", "ask-wait");
  wait.setAttribute("role", "status");
  wait.hidden = true;
  const stop = el("button", "ask-stop", "Stop");
  stop.type = "button";
  wait.append(el("span", "spin"), el("span", null, "Bevo is thinking… "), stop);
  const form = el("form", "ask-more");
  const input = el("input");
  input.maxLength = 2000;
  input.autocomplete = "off";
  input.placeholder = "Ask a follow-up";
  input.setAttribute("aria-label", "Ask Bevo a follow-up");
  const send = el("button", null, "Ask");
  send.type = "submit";
  form.append(input, send);
  box.append(head, thread, wait, form);

  const card = { el: box, turns: [], ctl: null };
  const abort = () => {
    if (!card.ctl) return;
    card.ctl.abort();
    if (inflight === card.ctl) inflight = null; // the server may still finish it; that's fine
  };
  card.close = (quiet = false) => { // quiet: closed by the page (tab switch), focus stays put
    abort();
    box.remove();
    onClose(quiet);
  };
  card.ask = async (question, showQ) => {
    if (showQ) thread.append(el("p", "ask-q", `You asked: ${question}`));
    if (inflight) {
      thread.append(el("p", "ask-err", ASK_BUSY));
      return;
    }
    const body = base();
    const ctl = inflight = card.ctl = new AbortController();
    wait.hidden = false;
    send.disabled = true;
    box.dataset.busy = "1";
    const r = await postAsk({ ...body, question, level: level(), history: card.turns.slice(-3) }, ctl.signal);
    if (inflight === ctl) inflight = null;
    card.ctl = null;
    delete box.dataset.busy;
    wait.hidden = true;
    send.disabled = false;
    if (r.answer != null) {
      if (S.tab?.sid === body.session_id && S.tab.agent === body.agent_id) addTerms(r.terms);
      card.turns.push({ q: question, a: r.answer.slice(0, 4000) });
      thread.append(el("p", "ask-a", r.answer));
      if (body.tool_use_id) addAsk(body.session_id, body.agent_id, body.tool_use_id, question, r.answer);
      return;
    }
    const err = el("p", "ask-err", r.error + " ");
    const again = el("button", "ask-again", "Try again");
    again.type = "button";
    again.addEventListener("click", () => { err.remove(); card.ask(question, false); });
    err.append(again);
    thread.append(err);
  };
  x.addEventListener("click", () => card.close());
  stop.addEventListener("click", abort);
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation();
    card.close();
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = input.value.trim();
    if (!q) return;
    input.value = "";
    card.ask(q, true);
  });
  return card;
}

let lineCard = null; // {card, lines, tid}

function rowFor(n) {
  return $("code").querySelector(`.ln[data-n="${n}"]`);
}

function placeCard() {
  const code = $("code"), box = lineCard.card.el;
  const row = rowFor(lineCard.lines[1]);
  box.style.top = `${row ? row.offsetTop + row.offsetHeight + 4 : code.scrollTop + 8}px`;
  box.style.left = `${code.scrollLeft + 48}px`;
}

function keepCard() { // a redraw of the same edit keeps the open card on its line; any other step closes it
  if (!lineCard) return;
  if (shownEdit?.tid !== lineCard.tid) return lineCard.card.close(true);
  $("code").append(lineCard.card.el);
  placeCard();
}

export function closeLineCard(quiet = false) {
  lineCard?.card.close(quiet);
}

export function openAskCard(lines) {
  const it = shownEdit, tab = S.tab;
  if (!it || !tab || S.browse) return;
  const a = Math.min(lines[0], lines[1]), b = Math.max(lines[0], lines[1]);
  if (lineCard) lineCard.card.close(true);
  const card = makeCard(a === b ? `Line ${a}, explained` : `Lines ${a}–${b}, explained`,
    () => ({ session_id: tab.sid, agent_id: tab.agent, tool_use_id: it.tid, file_path: it.file, lines: [a, b] }),
    (quiet) => {
      if (lineCard?.card === card) lineCard = null;
      if (!quiet) (rowFor(a) || $("code")).focus({ preventScroll: true });
    });
  lineCard = { card, lines: [a, b], tid: it.tid };
  keepCard();
  card.el.focus({ preventScroll: true });
  card.el.scrollIntoView?.({ block: "nearest" });
  card.ask(a === b ? `What does line ${a} do?` : `What do lines ${a} to ${b} do?`, false);
}

// One "? ask" button moves to the hovered or focused line, or the end of a selection.
const askBtn = el("button", "ask-line", "? ask");
askBtn.type = "button";
let askRange = [0, 0];

function attach(row, range) {
  askRange = range;
  askBtn.setAttribute("aria-label", range[0] === range[1] ? `Ask Bevo about line ${range[0]}` : `Ask Bevo about lines ${range[0]}–${range[1]}`);
  if (askBtn.parentNode !== row) row.append(askBtn);
}

function selRange() {
  const s = getSelection();
  if (!s || s.isCollapsed || !s.rangeCount) return null;
  const rowOf = (n) => (n?.nodeType === 1 ? n : n?.parentElement)?.closest(".ln[data-n]");
  const r1 = rowOf(s.anchorNode), r2 = rowOf(s.focusNode);
  const code = $("code");
  if (!r1 || !r2 || !code.contains(r1) || !code.contains(r2)) return null;
  const n1 = Number(r1.dataset.n), n2 = Number(r2.dataset.n);
  return { row: n2 >= n1 ? r2 : r1, range: [Math.min(n1, n2), Math.max(n1, n2)] };
}

const codeBox = $("code");
codeBox.addEventListener("mouseover", (e) => {
  const row = !S.browse && e.target.closest(".ln[data-n]");
  if (row && !selRange()) attach(row, [Number(row.dataset.n), Number(row.dataset.n)]);
});
codeBox.addEventListener("mouseleave", () => {
  if (document.activeElement !== askBtn && !askBtn.parentNode?.matches(":focus") && !selRange()) askBtn.remove();
});
codeBox.addEventListener("focusin", (e) => {
  if (!S.browse && e.target.matches?.(".ln[data-n]")) attach(e.target, [Number(e.target.dataset.n), Number(e.target.dataset.n)]);
});
let selTimer = 0; // mouse or Shift+arrow selections across lines get the range button
document.addEventListener("selectionchange", () => {
  clearTimeout(selTimer);
  selTimer = setTimeout(() => {
    const sel = !S.browse && selRange();
    if (sel) return attach(sel.row, sel.range);
    const row = askBtn.parentNode; // selection gone: back to that one line
    if (row?.dataset?.n && askRange[0] !== askRange[1]) attach(row, [Number(row.dataset.n), Number(row.dataset.n)]);
  }, 150);
});
codeBox.addEventListener("keydown", (e) => {
  const t = e.target;
  if (t !== codeBox && !t.matches?.(".ln[data-n]")) return;
  if (e.key === "Enter" && t !== codeBox && !S.browse) {
    e.preventDefault();
    return openAskCard([Number(t.dataset.n), Number(t.dataset.n)]);
  }
  const k = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (!k) return;
  const rows = [...codeBox.querySelectorAll(".ln[data-n]")].filter((r) => !r.hidden);
  if (!rows.length) return;
  const i = rows.indexOf(t);
  const next = i < 0 ? rows[Math.max(0, rows.findIndex((r) => r.offsetTop >= codeBox.scrollTop))] // from the region: first line in view
    : rows[Math.min(rows.length - 1, Math.max(0, i + k))];
  e.preventDefault();
  next.focus();
});
askBtn.addEventListener("mousedown", (e) => e.preventDefault()); // keep the selection
askBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  openAskCard(askRange);
});
