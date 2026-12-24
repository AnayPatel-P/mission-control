import { S, $, el } from "./state.js";
import { postJSON } from "./api.js";

// The recap panel: asks the server for a recap of the open session, shows it as plain sections.

const cache = new Map(); // "sid|agent|level" -> {md, error, pending}; kept so reopening doesn't ask again
let md = "";
let sid = "";
let key = ""; // the recap the panel is showing

// One line of recap text as nodes: **bold** becomes <strong>, everything else stays plain text.
function inline(tag, text) {
  const node = el(tag);
  text.split(/\*\*(.+?)\*\*/).forEach((part, i) => { if (part) node.append(i % 2 ? el("strong", null, part) : part); });
  return node;
}

function render(text) {
  const body = $("recap-body");
  body.replaceChildren();
  let ul = null, para = [];
  const flush = () => { if (para.length) body.append(inline("p", para.join(" "))); para = []; };
  for (const raw of text.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const h = line.match(/^#{1,6}\s+(.*)$/);
    const li = line.match(/^\s*(?:[-*]|\d+[.)])\s+(.*)$/);
    if (h) { flush(); ul = null; body.append(inline("h3", h[1].replace(/\*\*/g, ""))); }
    else if (li) { flush(); if (!ul) { ul = el("ul"); body.append(ul); } ul.append(inline("li", li[1])); }
    else if (!line.trim()) { flush(); ul = null; }
    else { ul = null; para.push(line.trim()); }
  }
  flush();
}

function status(text, bad) {
  const s = $("recap-status");
  s.textContent = text;
  s.classList.toggle("bad", !!bad);
}

function today() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const isOpen = () => !$("recap").hidden;
const page = () => document.querySelector(".mc");

function closeRecap() {
  if (!isOpen()) return;
  $("recap").hidden = true;
  page().inert = false;
  $("recap-btn").setAttribute("aria-expanded", "false");
  $("recap-btn").focus();
}

function paint() {
  const e = cache.get(key);
  md = e.md;
  $("recap-body").replaceChildren();
  $("recap-wait").hidden = !e.pending;
  $("recap-actions").hidden = e.pending;
  for (const id of ["recap-download", "recap-copy"]) $(id).hidden = !md;
  $("recap-save").hidden = !md || !S.cfg.vault;
  $("recap-saved").textContent = "";
  status(e.error, !!e.error);
  if (md) render(md);
}

async function load(agent, level) {
  const mine = key, from = sid;
  const e = { md: "", error: "", pending: true };
  cache.set(mine, e);
  paint();
  try {
    const r = await postJSON(`/api/sessions/${encodeURIComponent(from)}/recap`, { level, agent_id: agent });
    if (r.error || typeof r.markdown !== "string") {
      e.error = typeof r.message === "string" && r.message ? r.message : "Bevo couldn't write the recap right now.";
    } else {
      e.md = r.markdown;
    }
  } catch (err) {
    e.error = err.status === 404 ? "This session isn't available anymore."
      : err.status === 429 ? "Bevo is already writing a recap."
      : "Couldn't reach the server. Is mission-control still running?";
  }
  e.pending = false;
  if (key === mine) paint();
}

function openRecap() {
  if (!S.tab) return;
  sid = S.tab.sid;
  const agent = S.tab.agent || "main";
  key = `${sid}|${agent}|${S.level}`;
  $("recap").hidden = false;
  page().inert = true;
  $("recap-btn").setAttribute("aria-expanded", "true");
  $("recap-close").focus();
  const e = cache.get(key);
  if (e && (e.pending || e.md)) paint();
  else load(agent, S.level);
}

$("recap-btn").addEventListener("click", () => (isOpen() ? closeRecap() : openRecap()));
$("recap-close").addEventListener("click", closeRecap);
$("recap").addEventListener("click", (e) => { if (e.target === $("recap")) closeRecap(); });
$("recap-again").addEventListener("click", () => {
  const [, agent, level] = key.split("|");
  $("recap-close").focus();
  load(agent, level);
});
// On document, in the capture phase: keys reach the dialog even after a click on its text moved focus to body,
// and the page's own shortcuts stay quiet underneath.
document.addEventListener("keydown", (e) => {
  if (!isOpen()) return;
  if (e.key === "/" || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k")) { e.preventDefault(); e.stopPropagation(); return; }
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeRecap(); return; }
  if (e.key !== "Tab") return;
  const f = [...$("recap").querySelectorAll("button")].filter((b) => !b.disabled && !b.closest("[hidden]"));
  if (!f.length) return;
  const first = f[0], last = f[f.length - 1], inside = f.includes(document.activeElement);
  if (e.shiftKey && (!inside || document.activeElement === first)) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && (!inside || document.activeElement === last)) { e.preventDefault(); first.focus(); }
}, true);

$("recap-download").addEventListener("click", () => {
  if (!md) return;
  const url = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${today()}-recap.md`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

$("recap-copy").addEventListener("click", async () => {
  if (!md) return;
  try {
    await navigator.clipboard.writeText(md);
    status("Copied.");
  } catch {
    status("Copy failed: select the text and copy it", true);
  }
});

$("recap-save").addEventListener("click", async () => {
  if (!md) return;
  const b = $("recap-save"), shown = key;
  b.disabled = true;
  try {
    const r = await postJSON("/api/recap/save", { session_id: sid, markdown: md });
    if (key === shown) {
      $("recap-saved").textContent = `Saved to ${r.path}`;
      status("");
    }
  } catch (err) {
    status(err.status === 404 ? "No vault found, so there is nowhere to save." : "Couldn't save the recap.", true);
  }
  b.disabled = false;
  if (isOpen() && !b.hidden) b.focus();
});
