import { S, $, MAX_NUDGE } from "./state.js";
import { getJSON, postJSON } from "./api.js";
import { makeCard, closeLineCard } from "./editor.js";

// ---------- nudge ----------

let pollTimer = 0;
let nudgeGen = 0;
let nudgeBusy = false;
const POLL_FAILS_MAX = 5;

export function renderNudge() {
  clearTimeout(pollTimer);
  nudgeGen++; // late POST or poll results from the previous tab are dropped
  nudgeBusy = false;
  closeLineCard(true);
  boxCard?.close(true);
  $("nudge").value = "";
  updateLeft();
  const s = S.sessions.find((x) => x.id === S.tab?.sid);
  const blocked = !s || (S.tab.agent !== "main" && !S.cfg.subagent_nudges);
  applyBlocked();
  const chip = $("nudge-chip");
  chip.dataset.s = "";
  chip.textContent = s && blocked ? "Nudges are off for subagents." : "";
}

// ---------- Ask Bevo / Nudge Claude switch ----------

const TALK = {
  ask: { label: "Ask Bevo about this session", placeholder: "Ask Bevo anything about this session", button: "Ask" },
  nudge: { label: "Nudge this session", placeholder: "Tell this session something (arrives before its next step)", button: "Nudge" },
};
let talk = "ask";

function applyBlocked() { // Ask works on any open session; nudges keep today's rules
  const s = S.sessions.find((x) => x.id === S.tab?.sid);
  const blocked = talk === "ask" ? !s : !s || (S.tab.agent !== "main" && !S.cfg.subagent_nudges);
  $("nudge").disabled = blocked;
  $("nudge-send").disabled = blocked || (talk === "nudge" && nudgeBusy);
}

export function setTalkMode(mode) {
  talk = mode === "nudge" ? "nudge" : "ask";
  try { localStorage.setItem("mc.talk", talk); } catch { /* private mode: not remembered */ }
  const c = TALK[talk];
  $("talk").dataset.mode = talk;
  $("talk-ask").setAttribute("aria-pressed", String(talk === "ask"));
  $("talk-nudge").setAttribute("aria-pressed", String(talk === "nudge"));
  $("nudge-label").textContent = c.label;
  $("nudge").placeholder = c.placeholder;
  $("nudge-send").textContent = c.button;
  if (S.tab) applyBlocked(); // before the first tab, renderNudge sets this
}

let boxCard = null;
function askFromBox() {
  const input = $("nudge");
  const q = input.value.trim();
  if (!q || !S.tab || input.disabled) return;
  const tab = S.tab;
  if (!boxCard) {
    const card = boxCard = makeCard("Bevo's answer", () => {
      const it = S.items[S.cursor]; // the step on screen, so the answer shows under it in the Story
      return { session_id: tab.sid, agent_id: tab.agent, ...(it?.tid ? { tool_use_id: it.tid } : {}) };
    }, (quiet) => {
      if (boxCard === card) boxCard = null;
      if (!quiet) $("nudge").focus();
    });
    $("talk-card").replaceChildren(card.el);
    card.el.focus();
  }
  input.value = "";
  updateLeft();
  boxCard.ask(q, true);
}

$("talk-ask").addEventListener("click", () => setTalkMode("ask"));
$("talk-nudge").addEventListener("click", () => setTalkMode("nudge"));
setTalkMode((() => { try { return localStorage.getItem("mc.talk"); } catch { return null; } })());

function setChip(state, text) {
  const chip = $("nudge-chip");
  chip.dataset.s = state;
  chip.textContent = text;
}

export async function sendNudge(e) {
  e.preventDefault();
  if (talk === "ask") return askFromBox(); // Ask Bevo never calls /api/nudge
  const input = $("nudge");
  const text = input.value.trim();
  if (!text || !S.tab || input.disabled || nudgeBusy) return;
  clearTimeout(pollTimer);
  const gen = ++nudgeGen;
  const { sid, agent } = S.tab;
  nudgeBusy = true;
  $("nudge-send").disabled = true;
  try {
    const r = await postJSON("/api/nudge", { session_id: sid, agent_id: agent, text });
    if (gen !== nudgeGen) return;
    if (r.status === "idle") {
      setChip("idle", "idle, type in the chat instead");
      return;
    }
    input.value = "";
    updateLeft();
    setChip("queued", "queued");
    let fails = 0;
    const poll = async () => {
      try {
        const st = await getJSON(`/api/nudge/${encodeURIComponent(r.id)}?session_id=${encodeURIComponent(sid)}`);
        if (gen !== nudgeGen) return;
        fails = 0;
        setChip(st.status, st.status);
        if (st.status === "queued") pollTimer = setTimeout(poll, 2000);
      } catch {
        if (gen !== nudgeGen) return;
        if (++fails >= POLL_FAILS_MAX) setChip("error", "Lost track of this nudge. Is the server still running?");
        else pollTimer = setTimeout(poll, 2000);
      }
    };
    pollTimer = setTimeout(poll, 2000);
  } catch (err) {
    if (gen === nudgeGen) {
      setChip("error", err.status === 422 ? "Couldn't send: keep it under 2,000 characters." : "Couldn't send. Is the server still running?");
    }
  } finally {
    if (gen === nudgeGen) {
      nudgeBusy = false;
      $("nudge-send").disabled = $("nudge").disabled;
    }
  }
}

export function updateLeft() {
  $("nudge-left").textContent = `${MAX_NUDGE - $("nudge").value.length} left`;
}
