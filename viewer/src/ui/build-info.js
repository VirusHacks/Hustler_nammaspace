// Footer (Architecture 6.3 build-info.js): which scene, which version and which content hash is live, with explicit
// development / synthetic / partial labels, plus a scene and version picker. Switching is a plain page load of
// ?scene=<name>&v=<N>, so every view is a shareable, refreshable URL.

/** @typedef {import("../core/scene-index.js").SceneIndex} SceneIndex */
/** @typedef {import("../core/scene-index.js").IndexScene} IndexScene */
/** @typedef {import("../core/scene-index.js").ResolvedScene} ResolvedScene */
/** @typedef {{ id: string, text: string, tone: "warn" | "info" }} Badge */

const LABEL_TEXT = /** @type {Record<string, string>} */ ({
  synthetic: "Synthetic data",
  "gate-failed": "Quality gate failed",
  "gate-overridden": "Quality gate overridden",
  "gate-unknown": "Quality gate unknown",
  partial: "Partial capture",
  "coverage-unknown": "Coverage unknown",
  "drift-gate-failed": "Drift gate failed",
  "drift-gate-incomplete": "Drift gate incomplete (ARKit poses)",
});

/**
 * What a partial capture leaves out, from the index's coverage record (M6-A, D-M6A-R M6R-13: partial releases show
 * their coverage limitations). Null when nothing is known to be missing.
 * @param {Record<string, any> | undefined} cov
 */
export function coverageSummary(cov) {
  if (!cov || cov.complete) return null;
  /** @type {string[]} */
  const parts = [];
  const zones = Array.isArray(cov.unresolvedZones) ? cov.unresolvedZones : [];
  if (zones.length) parts.push(`zone${zones.length > 1 ? "s" : ""} ${zones.join(", ")} not reconstructed (unregistered)`);
  const units = (Array.isArray(cov.unresolvedUnits) ? cov.unresolvedUnits : Array.isArray(cov.excludedSegments) ? cov.excludedSegments : [])
    .map(String).filter((/** @type {string} */ u) => !zones.includes(u.split("/s")[0]));
  if (units.length) parts.push(`segment${units.length > 1 ? "s" : ""} ${units.join(", ")} not reconstructed`);
  if (cov.excludedPois === null) parts.push("POI coverage unknown");
  else if (Array.isArray(cov.excludedPois) && cov.excludedPois.length) parts.push(`places not published: ${cov.excludedPois.join(", ")}`);
  return parts.length ? `Coverage: ${parts.join("; ")}` : null;
}

/**
 * @param {object} o
 * @param {ResolvedScene} o.resolved @param {IndexScene | null} o.entry @param {any} o.build build.json or null
 * @param {SceneIndex | null} o.index
 */
export function describeScene({ resolved, entry, build, index }) {
  /** @type {Badge[]} */
  const badges = [];
  if (index?.channel === "development") badges.push({ id: "dev-build", text: "Development build", tone: "warn" });
  const title = entry?.title ?? resolved.name;
  if (!resolved.versioned) {
    if (entry?.synthetic) badges.push({ id: "synthetic", text: LABEL_TEXT.synthetic, tone: "warn" });
    if (!entry) badges.push({ id: "local", text: "Local scene (not in the scene list)", tone: "info" });
    return { title, line: `${title} · unversioned`, badges, hash: null, older: null };
  }
  const v = entry?.versions?.find((x) => x.version === resolved.version);
  if (resolved.channel === "development") badges.push({ id: "development", text: "Development", tone: "warn" });
  for (const l of v?.labels ?? []) badges.push({ id: l, text: LABEL_TEXT[l] ?? l, tone: "warn" });
  if (v && v.labels.includes("partial") && v.partialAck) badges.push({ id: "partial-ack", text: `Published as partial: ${v.partialAck}`, tone: "info" });
  const missing = v && (v.labels.includes("partial") || v.labels.includes("coverage-unknown")) ? coverageSummary(v.coverage) : null;
  if (missing) badges.push({ id: "coverage", text: missing, tone: "warn" });
  const hash = build?.contentHash ?? resolved.contentHash ?? null;
  const older = !resolved.active && entry ? { active: /** @type {number} */ (entry.active), href: `?scene=${encodeURIComponent(resolved.name)}` } : null;
  if (older) badges.push({ id: "older", text: `Older version (active is v${older.active})`, tone: "info" });
  return { title, line: `${title} · v${resolved.version}${resolved.active ? "" : " (not active)"} · ${hash ? hash.slice(0, 12) : "?"}`, badges, hash, older };
}

/**
 * Scene and version choices for the picker. Development versions appear only in a development index (a production
 * build never contains them).
 * @param {SceneIndex} index @param {ResolvedScene} current
 */
export function sceneMenu(index, current) {
  return index.scenes.map((s) => ({
    name: s.name,
    label: s.title ?? s.name,
    href: `?scene=${encodeURIComponent(s.name)}`,
    current: s.name === current.name,
    synthetic: !!s.synthetic || !!s.versions?.find((v) => v.version === s.active)?.labels.includes("synthetic"),
    versions: (s.versions ?? []).slice().reverse().map((v) => ({
      version: v.version,
      label: `v${v.version}${v.version === s.active ? " (active)" : ""}${v.channel === "development" ? " · development" : ""}`,
      href: `?scene=${encodeURIComponent(s.name)}&v=${v.version}`,
      current: s.name === current.name && v.version === current.version,
    })),
  }));
}

/** @param {string} s */
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c);

/**
 * @param {HTMLElement} root #build-info
 * @param {ReturnType<typeof describeScene>} info
 * @param {ReturnType<typeof sceneMenu> | null} menu
 */
export function renderBuildInfo(root, info, menu) {
  root.innerHTML = `
    <button type="button" class="build-line" aria-expanded="false" aria-controls="scene-menu"
      title="${info.hash ? `Content hash ${esc(info.hash)}` : "This scene has no package hash"}">
      <span class="build-text">${esc(info.line)}</span>
      ${info.badges.map((b) => `<span class="badge ${b.tone}" data-badge="${esc(b.id)}">${esc(b.text)}</span>`).join("")}
    </button>
    <div id="scene-menu" class="hidden" role="menu" aria-label="Scenes and versions">
      ${info.badges.length ? `<div class="labels">${info.badges.map((b) => `<span class="badge ${b.tone}">${esc(b.text)}</span>`).join("")}</div>` : ""}
      ${info.older ? `<p class="older">You are viewing an older version. <a href="${esc(info.older.href)}">Open the active v${info.older.active}</a></p>` : ""}
      ${(menu ?? []).map((s) => `
        <div class="scene-item${s.current ? " current" : ""}">
          <a role="menuitem" href="${esc(s.href)}">${esc(s.label)}</a>${s.synthetic ? ' <span class="badge warn">Synthetic</span>' : ""}
          ${s.versions.length ? `<div class="versions">${s.versions.map((v) =>
            `<a role="menuitem" href="${esc(v.href)}"${v.current ? ' aria-current="true"' : ""}>${esc(v.label)}</a>`).join("")}</div>` : ""}
        </div>`).join("")}
    </div>`;
  const btn = /** @type {HTMLButtonElement} */ (root.querySelector(".build-line"));
  const menuEl = /** @type {HTMLElement} */ (root.querySelector("#scene-menu"));
  root.addEventListener("pointerdown", (e) => e.stopPropagation());
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = menuEl.classList.toggle("hidden") === false;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  });
  root.classList.remove("hidden");
  return { close: () => { menuEl.classList.add("hidden"); btn.setAttribute("aria-expanded", "false"); } };
}
