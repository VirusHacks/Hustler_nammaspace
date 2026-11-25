// Loading, help, toast, info and debug overlays (DOM contract in index.html).
import { createFpsMeter, createFrameStats } from "../rendering/render-loop.js";

const $ = (id) => document.getElementById(id);

export function createHud({ touch = false } = {}) {
  document.body.classList.toggle("touch", touch); // help card shows touch or keyboard instructions
  let toastTimer = 0;
  let infoTimer = 0;
  let onHelpHidden = null;
  const hideHelp = () => {
    if ($("help").classList.contains("hidden")) return;
    $("help").classList.add("hidden");
    onHelpHidden?.();
    onHelpHidden = null;
  };
  return {
    setProgress(fraction, detail = "") {
      const p = Math.round(100 * Math.max(0, Math.min(1, fraction)));
      $("loading-pct").textContent = `${p}%`;
      $("loading-bar").style.width = `${p}%`;
      if (detail) $("loading-bytes").textContent = detail;
    },
    /** Loading stage text (scene list, which scene and version, which splat). @param {string} text */
    setStage(text) {
      $("loading-detail").textContent = text;
    },
    hideLoading() {
      $("loading").classList.add("fade");
      setTimeout(() => $("loading").classList.add("hidden"), 350);
    },
    showError(msg, links = [], { retry = false, hint = "", linksTitle = "Available scenes:", code = "error" } = {}) {
      $("loading").classList.add("hidden");
      $("error-msg").textContent = msg;
      $("error").dataset.code = code;
      $("error-hint").textContent = hint;
      $("error-hint").classList.toggle("hidden", !hint);
      $("error-links-title").textContent = linksTitle;
      $("error-retry").classList.toggle("hidden", !retry);
      $("error-retry").onclick = () => location.reload();
      $("error-links").replaceChildren(...links.map(({ label, href }) => {
        const a = document.createElement("a");
        a.href = href;
        a.textContent = label;
        const li = document.createElement("li");
        li.appendChild(a);
        return li;
      }));
      $("error-links-title").classList.toggle("hidden", !links.length);
      $("error").classList.remove("hidden");
    },
    showHelp(then) {
      $("help").classList.remove("hidden");
      onHelpHidden = then ?? null;
    },
    hideHelp,
    toast(msg, ms = 2500) {
      const el = $("toast");
      el.textContent = msg;
      el.classList.remove("hidden");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.add("hidden"), ms);
    },
    showInfo(text, ms = 4000) {
      const el = $("info");
      el.textContent = text;
      el.classList.remove("hidden");
      clearTimeout(infoTimer);
      infoTimer = setTimeout(() => el.classList.add("hidden"), ms);
    },
    setReticle: (on) => $("reticle").classList.toggle("hidden", !on),
  };
}

// FPS of actually rendered frames plus a fixed info line, shown only with ?debug. `stats` accumulates frame times
// for physical-device measurement (median / p5 FPS since load or the last window.namma.frameStats.reset()).
export function createDebugOverlay(info) {
  const el = $("debug");
  el.classList.remove("hidden");
  const meter = createFpsMeter();
  const stats = createFrameStats();
  const tick = (/** @type {number} */ now, /** @type {{ x: number, z: number }} */ player) => {
    const fps = meter.tick(now);
    stats.tick(now);
    const s = stats.summary();
    el.textContent = `${fps.toFixed(0)} fps · med ${s.medianFps.toFixed(0)} · p5 ${s.lowFps.toFixed(0)} (${s.frames}) · ${info} · x ${player.x.toFixed(2)} z ${player.z.toFixed(2)}`;
  };
  return Object.assign(tick, { stats });
}
