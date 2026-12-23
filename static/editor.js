import { S, $, el, BUDGET_MS, DELETE_PAUSE_MS, reduceMotion, splitLines, langOf, highlight, resultMark, failLine } from "./state.js";
import { cancel, show, pump } from "./timeline.js";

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
  const code = $("code");
  delete code.dataset.bash;
  code.replaceChildren(el("p", "msg", text));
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
  const row = el("div", "ln ran");
  row.append(el("span", "no", ""), el("span", "src", it.command));
  const code = $("code");
  code.dataset.bash = it.tid;
  const r = S.results.get(it.tid), m = resultMark(r);
  if (!m) return code.replaceChildren(row);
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
