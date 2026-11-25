// Contextual card for a selected POI or room: name, category/room, reachability, and the separate "Go here" action
// (search-to-jump and navigation are distinct). Bottom sheet on phones (CSS).

/**
 * @typedef {object} CardData
 * @property {string} id
 * @property {string} title
 * @property {string} subtitle e.g. "Furniture · Dining area"
 * @property {string[]} aliases
 * @property {boolean} reachable
 * @property {string} [note] e.g. approach distance
 * @property {{ href: string, note: string }} [ar] "Navigate in AR" deep link into the iOS app (phones, M5-A)
 */

/** @param {string} s */
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c);

/**
 * @param {HTMLElement} root
 * @param {object} o
 * @param {(id: string) => void} o.onGo
 * @param {() => void} o.onClose
 */
export function createInfoCard(root, { onGo, onClose }) {
  /** @type {string | null} */
  let current = null;
  root.addEventListener("pointerdown", (e) => e.stopPropagation());
  root.addEventListener("click", (e) => {
    const t = /** @type {HTMLElement} */ (e.target).closest("button");
    if (!t) return;
    if (t.dataset.act === "go" && current) onGo(current);
    if (t.dataset.act === "close") onClose();
  });
  return {
    get open() { return current !== null; },
    get id() { return current; },
    /** @param {CardData} d */
    show(d) {
      current = d.id;
      root.innerHTML = `
        <div class="card-head">
          <div><h2 id="info-card-title">${esc(d.title)}</h2>${d.subtitle ? `<p class="sub">${esc(d.subtitle)}</p>` : ""}</div>
          <button type="button" class="icon-btn" data-act="close" aria-label="Close">×</button>
        </div>
        ${d.aliases.length ? `<p class="aliases">Also: ${d.aliases.map(esc).join(", ")}</p>` : ""}
        ${d.note ? `<p class="note">${esc(d.note)}</p>` : ""}
        <div class="card-actions">
          <button type="button" class="primary" data-act="go" ${d.reachable ? "" : "disabled"}>${d.reachable ? "Go here" : "No walkable route"}</button>
          ${d.ar ? `<a class="ar-link" href="${esc(d.ar.href)}">Navigate in AR</a>` : ""}
        </div>
        ${d.ar ? `<p class="ar-note">${esc(d.ar.note)}</p>` : ""}`;
      root.classList.remove("hidden");
      root.setAttribute("aria-labelledby", "info-card-title");
    },
    hide() {
      current = null;
      root.classList.add("hidden");
      root.replaceChildren();
    },
  };
}
