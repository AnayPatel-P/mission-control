import { S, $, el } from "./state.js";

// "Words you've seen": terms Bevo explained in this session, newest first, one per word.
let open = null; // lowercase term whose meaning is showing

export function resetTerms() {
  S.terms = [];
  open = null;
  renderWords();
}

export function addTerms(list) {
  let added = false;
  for (const t of list || []) {
    const term = typeof t?.term === "string" ? t.term.trim() : "";
    const meaning = typeof t?.meaning === "string" ? t.meaning.trim() : "";
    if (!term || !meaning || S.terms.some((x) => x.term.toLowerCase() === term.toLowerCase())) continue;
    S.terms.unshift({ term, meaning });
    added = true;
  }
  if (added) renderWords();
}

export function renderWords() {
  const box = $("words");
  box.hidden = !S.terms.length;
  const ul = $("words-list");
  ul.replaceChildren();
  for (const t of S.terms) {
    const key = t.term.toLowerCase();
    const li = el("li");
    const b = el("button", "word", t.term);
    b.type = "button";
    b.setAttribute("aria-expanded", String(open === key));
    b.addEventListener("click", () => { open = open === key ? null : key; renderWords(); $("words-list").querySelector(`[data-k="${CSS.escape(key)}"]`)?.focus(); });
    b.dataset.k = key;
    li.append(b);
    if (open === key) li.append(el("p", "word-mean", t.meaning));
    ul.append(li);
  }
}
