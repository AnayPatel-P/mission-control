import { S, $, MAX_NUDGE } from "./state.js";
import { getJSON, postJSON } from "./api.js";

// ---------- nudge ----------

let pollTimer = 0;
let nudgeGen = 0;
let nudgeBusy = false;
const POLL_FAILS_MAX = 5;

export function renderNudge() {
  clearTimeout(pollTimer);
  nudgeGen++; // late POST or poll results from the previous tab are dropped
  nudgeBusy = false;
  $("nudge").value = "";
  updateLeft();
  const s = S.sessions.find((x) => x.id === S.tab?.sid);
  const blocked = !s || (S.tab.agent !== "main" && !S.cfg.subagent_nudges);
  $("nudge").disabled = $("nudge-send").disabled = blocked;
  const chip = $("nudge-chip");
  chip.dataset.s = "";
  chip.textContent = s && blocked ? "Nudges are off for subagents." : "";
}

function setChip(state, text) {
  const chip = $("nudge-chip");
  chip.dataset.s = state;
  chip.textContent = text;
}

export async function sendNudge(e) {
  e.preventDefault();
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
