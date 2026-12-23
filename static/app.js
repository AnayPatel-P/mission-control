// Mission Control page.
// Vendored: highlight.js 11.12.0 (highlight.min.js + styles/github-dark.min.css from @highlightjs/cdn-assets).
import { setRobotState, say } from "./robot.js";
import { S, $ } from "./state.js";
import { getJSON } from "./api.js";
import { typingPlan, message, setMode } from "./editor.js";
import { jump, replay, goLive, tickPos } from "./timeline.js";
import { toggleLog, copyStory } from "./story.js";
import { refreshSessions, openStream, openPicker } from "./sessions.js";
import { renderNudge, sendNudge, updateLeft } from "./nudge.js";
import "./projects.js";
import "./level.js";
import "./recap.js";

window.MC = { typingPlan, setRobotState, say };

// ---------- wire up ----------

$("mode-typing").addEventListener("click", () => setMode("typing"));
$("log-btn").addEventListener("click", toggleLog);
$("log-copy").addEventListener("click", copyStory);
$("mode-diff").addEventListener("click", () => setMode("diff"));
$("first").addEventListener("click", () => jump(0));
$("play").addEventListener("click", replay);
$("live").addEventListener("click", goLive);
$("talk").addEventListener("submit", sendNudge);
$("nudge").addEventListener("input", updateLeft);

const bar = $("bar");
bar.addEventListener("click", (e) => {
  if (!S.items.length) return;
  const r = bar.getBoundingClientRect();
  const x = (e.clientX - r.left) / r.width * 100;
  let best = 0;
  S.items.forEach((_, i) => { if (Math.abs(tickPos(i) - x) < Math.abs(tickPos(best) - x)) best = i; });
  jump(best);
});
bar.addEventListener("keydown", (e) => {
  const k = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key];
  if (k) jump(S.cursor + k);
  else if (e.key === "Home") jump(0);
  else if (e.key === "End") jump(S.items.length - 1);
  else return;
  e.preventDefault();
});

// `/` (outside text fields) and Cmd-K / Ctrl-K open the session picker.
document.addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  const typing = e.target.closest?.("input, textarea, select, [contenteditable]");
  const cmdK = (e.metaKey || e.ctrlKey) && !e.altKey && (e.key === "k" || e.key === "K");
  if (cmdK || (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey)) {
    e.preventDefault();
    openPicker();
  }
});

// Tells the server a page is on screen, so it may auto-open a tab again later.
function markSeen() {
  if (document.visibilityState === "visible") fetch("/api/seen", { method: "POST", credentials: "same-origin" }).catch(() => {});
}
document.addEventListener("visibilitychange", markSeen);

async function init() {
  markSeen();
  openStream();
  try {
    S.cfg = await getJSON("/api/config");
    await refreshSessions();
  } catch (err) {
    message(err.status === 403
      ? "This page needs its key. Open the link mission-control printed in the terminal."
      : "Couldn't reach the server. Check that mission-control is running, then reload.");
    return;
  }
  if (!S.sessions.length) message("No Claude Code sessions from the last 2 days. Start one and it shows up here.");
  setInterval(() => refreshSessions().catch(() => {}), 10000);
  renderNudge();
}

init();
