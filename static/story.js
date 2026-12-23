import { S, $, el, sessionName, itemLabel } from "./state.js";
import { jump } from "./timeline.js";

// ---------- story: every step with its explanation ----------

export function explain(it) {
  return S.bubbles.get(it.tid)?.text || (it.note || "").trim().split(/(?<=[.!?])\s+/).slice(0, 2).join(" ");
}

let logDrawn = {};
export function renderLog() {
  const box = $("log");
  if (box.hidden) return;
  const ol = $("log-list");
  if (logDrawn.n !== S.items.length || logDrawn.b !== S.bubbles.size || logDrawn.tab !== S.tab) {
    logDrawn = { n: S.items.length, b: S.bubbles.size, tab: S.tab };
    ol.replaceChildren(...S.items.map((it, i) => {
      const li = el("li");
      const b = el("button", "log-item");
      b.type = "button";
      b.append(el("span", `log-what k-${it.type}`, itemLabel(it)), el("span", "log-why", explain(it) || "No explanation for this step."));
      b.addEventListener("click", () => jump(i));
      li.append(b);
      return li;
    }));
    if (!S.items.length) ol.append(el("li", "msg", "Steps show up here as Claude works."));
  }
  ol.querySelectorAll("[aria-current]").forEach((x) => x.removeAttribute("aria-current"));
  const cur = ol.children[S.cursor]?.firstChild;
  if (cur?.setAttribute) {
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
