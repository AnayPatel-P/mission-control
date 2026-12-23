import { S, $, el } from "./state.js";
import { postJSON } from "./api.js";

// The recap panel: asks the server for a recap of the open session, shows it as plain sections.

let ctl = null; // AbortController of the request in flight
let md = "";
let sid = "";

function render(text) {
  const body = $("recap-body");
  body.replaceChildren();
  let ul = null, para = [];
  const flush = () => { if (para.length) body.append(el("p", null, para.join(" "))); para = []; };
  for (const raw of text.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const h = line.match(/^#{1,6}\s+(.*)$/);
    const li = line.match(/^\s*[-*]\s+(.*)$/);
    if (h) { flush(); ul = null; body.append(el("h3", null, h[1])); }
    else if (li) { flush(); if (!ul) { ul = el("ul"); body.append(ul); } ul.append(el("li", null, li[1])); }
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

export function closeRecap() {
  if ($("recap").hidden) return;
  ctl?.abort();
  ctl = null;
  $("recap").hidden = true;
  $("recap-btn").setAttribute("aria-expanded", "false");
  $("recap-btn").focus();
}

async function load() {
  ctl?.abort();
  const mine = ctl = new AbortController();
  md = "";
  $("recap-body").replaceChildren();
  $("recap-wait").hidden = false;
  $("recap-actions").hidden = true;
  status("");
  try {
    const r = await postJSON(`/api/sessions/${encodeURIComponent(sid)}/recap`, { level: S.level, agent_id: S.tab?.agent || "main" }, mine.signal);
    if (mine.signal.aborted) return;
    if (r.error || typeof r.markdown !== "string") {
      status(typeof r.message === "string" && r.message ? r.message : "Bevo couldn't write the recap right now.", true);
    } else {
      md = r.markdown;
      render(md);
      $("recap-actions").hidden = false;
      $("recap-save").hidden = !S.cfg.vault;
    }
  } catch (err) {
    if (mine.signal.aborted) return;
    status(err.status === 404 ? "This session isn't available anymore." : "Couldn't reach the server. Is mission-control still running?", true);
  }
  $("recap-wait").hidden = true;
}

function openRecap() {
  if (!S.tab) return;
  sid = S.tab.sid;
  $("recap").hidden = false;
  $("recap-btn").setAttribute("aria-expanded", "true");
  $("recap-saved").textContent = "";
  $("recap-close").focus();
  load();
}

$("recap-btn").addEventListener("click", () => ($("recap").hidden ? openRecap() : closeRecap()));
$("recap-close").addEventListener("click", closeRecap);
$("recap").addEventListener("click", (e) => { if (e.target === $("recap")) closeRecap(); });
$("recap").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeRecap(); return; }
  if (e.key !== "Tab") return;
  const f = [...$("recap").querySelectorAll("button")].filter((b) => !b.hidden && !b.disabled && !b.closest("[hidden]"));
  if (!f.length) return;
  const first = f[0], last = f[f.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
});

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
  const b = $("recap-save");
  b.disabled = true;
  try {
    const r = await postJSON("/api/recap/save", { session_id: sid, markdown: md });
    $("recap-saved").textContent = `Saved to ${r.path}`;
    status("");
  } catch (err) {
    status(err.status === 404 ? "No vault found, so there is nowhere to save." : "Couldn't save the recap.", true);
  }
  b.disabled = false;
});
