// Navigation HUD: destination, remaining distance and ETA from the actual route and player position, the next
// instruction, status, "Walk me there" / "Stop" and "End". Updates the DOM only when the text changes.
import { formatDistance, formatEta } from "../nav/route.js";

/** @typedef {import("../core/navigation.js").NavSnapshot} NavSnapshot */

/** @param {string} s */
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c);

/**
 * Text for the HUD (pure; unit-tested).
 * @param {NavSnapshot} s @param {boolean} walking
 */
export function hudText(s, walking) {
  const dest = s.destination?.label ?? "";
  switch (s.state) {
    case "calculating": return { dest, status: "Finding a route…", main: "", next: "", walkable: false };
    case "recalculating": return { dest, status: "Re-routing…", main: "", next: "", walkable: false };
    case "unreachable": return { dest, status: "No route", main: s.reason ?? "No walkable route.", next: "", walkable: false };
    case "arrived": return { dest, status: "Arrived", main: `You have arrived at ${dest}`, next: "", walkable: false };
    case "active": {
      const p = s.progress;
      if (!p) return { dest, status: "", main: "", next: "", walkable: true };
      const next = p.next.kind === "arrive" ? `${p.next.text} in ${formatDistance(p.toNext)}` : `${p.next.text} in ${formatDistance(p.toNext)}`;
      return { dest, status: walking ? "Walking you there" : "Route", main: `${formatDistance(p.remaining)} · ${formatEta(p.eta)}`, next, walkable: true };
    }
    default: return { dest, status: "", main: "", next: "", walkable: false };
  }
}

/**
 * @param {HTMLElement} root
 * @param {object} o
 * @param {() => void} o.onWalk
 * @param {() => void} o.onStopWalk
 * @param {() => void} o.onEnd
 */
export function createNavHud(root, { onWalk, onStopWalk, onEnd }) {
  let last = "";
  root.addEventListener("pointerdown", (e) => e.stopPropagation());
  root.addEventListener("click", (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest("button");
    if (!b) return;
    if (b.dataset.act === "walk") onWalk();
    if (b.dataset.act === "stop") onStopWalk();
    if (b.dataset.act === "end") onEnd();
  });
  return {
    /** @param {NavSnapshot} s @param {boolean} walking */
    update(s, walking) {
      if (s.state === "idle" || s.state === "cancelled") {
        if (last !== "hidden") { root.classList.add("hidden"); root.replaceChildren(); last = "hidden"; }
        return;
      }
      const t = hudText(s, walking);
      const key = JSON.stringify([t, walking, s.state]);
      if (key === last) return;
      last = key;
      root.classList.remove("hidden");
      root.classList.toggle("arrived", s.state === "arrived");
      root.classList.toggle("problem", s.state === "unreachable");
      root.innerHTML = `
        <div class="hud-row"><span class="hud-dest">${esc(t.dest)}</span><span class="hud-status" role="status">${esc(t.status)}</span></div>
        ${t.main ? `<div class="hud-main">${esc(t.main)}</div>` : ""}
        ${t.next ? `<div class="hud-next">${esc(t.next)}</div>` : ""}
        <div class="hud-actions">
          ${t.walkable ? (walking ? `<button type="button" data-act="stop">Stop walking</button>` : `<button type="button" class="primary" data-act="walk">Walk me there</button>`) : ""}
          <button type="button" data-act="end">${s.state === "arrived" ? "Done" : "End route"}</button>
        </div>`;
    },
  };
}
