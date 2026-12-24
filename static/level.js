import { S, $ } from "./state.js";
import { postJSON } from "./api.js";

const LEVELS = ["beginner", "learner", "dev"];
const btns = [...document.querySelectorAll("#level [data-level]")];

function paint() {
  for (const b of btns) {
    const on = b.dataset.level === S.level;
    b.setAttribute("aria-checked", String(on));
    b.tabIndex = on ? 0 : -1;
  }
}

export function tellLevel() {
  postJSON("/api/level", { level: S.level }).catch(() => {});
}

function choose(lvl, focus) {
  if (!LEVELS.includes(lvl)) return;
  const changed = lvl !== S.level;
  S.level = lvl;
  try { localStorage.setItem("mc.level", lvl); } catch { /* storage blocked: the choice lasts until reload */ }
  paint();
  if (focus) btns.find((b) => b.dataset.level === lvl).focus();
  if (changed) tellLevel();
}

$("level").addEventListener("click", (e) => {
  const b = e.target.closest("[data-level]");
  if (b) choose(b.dataset.level, false);
});
$("level").addEventListener("keydown", (e) => {
  const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
  if (!d) return;
  e.preventDefault();
  choose(LEVELS[(LEVELS.indexOf(S.level) + d + LEVELS.length) % LEVELS.length], true);
});

paint();
tellLevel();
