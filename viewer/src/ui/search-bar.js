// Search box + result list (ARIA combobox). Results update as you type; arrows/Enter/Escape for the keyboard,
// click/tap for pointers. Selecting a result jumps to it (fly-to + card); navigation is a separate "Go here".
import { LIST } from "../controls/keys.js";

/** @typedef {import("../nav/search.js").SearchResult} SearchResult */

/** @param {string} s */
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c);

/**
 * @param {HTMLElement} root container holding #search-input and #search-results
 * @param {object} o
 * @param {(q: string) => SearchResult[]} o.search
 * @param {(id: string) => void} o.onPick
 * @param {(ms: number) => void} [o.onTiming] search processing time per keystroke
 */
export function createSearchBar(root, { search, onPick, onTiming = () => {} }) {
  const input = /** @type {HTMLInputElement} */ (root.querySelector("#search-input"));
  const list = /** @type {HTMLUListElement} */ (root.querySelector("#search-results"));
  /** @type {SearchResult[]} */
  let results = [];
  let active = -1;
  root.addEventListener("pointerdown", (e) => e.stopPropagation());

  function render() {
    const q = input.value.trim();
    if (!q) { list.classList.add("hidden"); input.setAttribute("aria-expanded", "false"); return; }
    list.classList.remove("hidden");
    input.setAttribute("aria-expanded", "true");
    if (!results.length) {
      list.innerHTML = `<li class="empty" role="option" aria-disabled="true">No places match “${esc(q)}”</li>`;
      input.removeAttribute("aria-activedescendant");
      return;
    }
    list.innerHTML = results.map((r, i) => `
      <li id="sr-${i}" role="option" data-id="${esc(r.entry.id)}" aria-selected="${i === active}" class="${i === active ? "active" : ""}">
        <span class="kind ${r.entry.kind}" aria-hidden="true"></span>
        <span class="text"><span class="label">${esc(r.entry.label)}</span>${r.entry.subtitle ? `<span class="sub">${esc(r.entry.subtitle)}</span>` : ""}</span>
      </li>`).join("");
    if (active >= 0) input.setAttribute("aria-activedescendant", `sr-${active}`);
    else input.removeAttribute("aria-activedescendant");
  }
  function run() {
    const t0 = performance.now();
    results = search(input.value);
    onTiming(performance.now() - t0);
    active = results.length ? 0 : -1;
    render();
  }
  /** @param {number} i */
  function pick(i) {
    const r = results[i];
    if (!r) return;
    onPick(r.entry.id);
    input.blur();
    list.classList.add("hidden");
    input.setAttribute("aria-expanded", "false");
  }
  input.addEventListener("input", run);
  input.addEventListener("focus", () => input.value.trim() && render());
  input.addEventListener("keydown", (e) => {
    e.stopPropagation(); // typing never reaches the movement/shortcut handlers
    if (LIST.next.includes(e.code) && results.length) { active = (active + 1) % results.length; render(); e.preventDefault(); }
    else if (LIST.prev.includes(e.code) && results.length) { active = (active - 1 + results.length) % results.length; render(); e.preventDefault(); }
    else if (LIST.pick.includes(e.code)) { pick(active); e.preventDefault(); }
    else if (LIST.close.includes(e.code)) {
      if (input.value) { input.value = ""; run(); } else input.blur();
      e.preventDefault();
    }
  });
  input.addEventListener("keyup", (e) => e.stopPropagation());
  list.addEventListener("mousedown", (e) => e.preventDefault()); // keep focus until the click lands
  list.addEventListener("click", (e) => {
    const li = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest("li[data-id]"));
    if (li) pick(results.findIndex((r) => r.entry.id === li.dataset.id));
  });
  return {
    focus() { input.focus(); input.select(); },
    get focused() { return document.activeElement === input; },
    clear() { input.value = ""; results = []; render(); },
  };
}
