// Top-down minimap: the grid PNG, object footprints, and the player as a dot with a heading line.
import { objectCorners } from "../rendering/layout-view.js";

export function worldToMinimap(meta, x, z, sizePx) {
  const scale = sizePx / (Math.max(meta.width, meta.height) * meta.cellSize);
  return { px: (x - meta.originX) * scale, py: (z - meta.originZ) * scale };
}

export function createMinimap(canvas, gridImage, meta, objects = []) {
  const size = canvas.width;
  const ctx = canvas.getContext("2d");
  const scale = size / Math.max(meta.width, meta.height);
  const w = meta.width * scale;
  const h = meta.height * scale;
  const ox = (size - w) / 2;
  const oy = (size - h) / 2;
  let visible = true;
  let overlay = { route: null, dest: null }; // M1: active route polyline and destination marker

  function draw(player) {
    if (!visible) return;
    ctx.clearRect(0, 0, size, size);
    ctx.imageSmoothingEnabled = false;
    ctx.globalAlpha = 0.9;
    ctx.drawImage(gridImage, ox, oy, w, h);
    ctx.globalAlpha = 1;
    ctx.strokeStyle = "rgba(79, 156, 249, 0.9)";
    ctx.lineWidth = 1;
    for (const o of objects) {
      ctx.beginPath();
      objectCorners(o).forEach(([x, z], i) => {
        const q = worldToMinimap(meta, x, z, size);
        ctx[i ? "lineTo" : "moveTo"](ox + q.px, oy + q.py);
      });
      ctx.closePath();
      ctx.stroke();
    }
    if (overlay.route && overlay.route.length > 1) {
      ctx.strokeStyle = "rgba(255, 200, 87, 0.95)";
      ctx.lineWidth = 2.5;
      ctx.lineJoin = "round";
      ctx.beginPath();
      overlay.route.forEach((p, i) => {
        const q = worldToMinimap(meta, p.x, p.z, size);
        ctx[i ? "lineTo" : "moveTo"](ox + q.px, oy + q.py);
      });
      ctx.stroke();
    }
    if (overlay.dest) {
      const q = worldToMinimap(meta, overlay.dest.x, overlay.dest.z, size);
      ctx.fillStyle = "#ffc857";
      ctx.strokeStyle = "#1a1a1a";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(ox + q.px, oy + q.py, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    const { px, py } = worldToMinimap(meta, player.x, player.z, size);
    const hx = -Math.sin(player.yaw);
    const hz = -Math.cos(player.yaw);
    ctx.strokeStyle = "#4f9cf9";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(ox + px, oy + py);
    ctx.lineTo(ox + px + hx * 14, oy + py + hz * 14);
    ctx.stroke();
    ctx.fillStyle = "#4f9cf9";
    ctx.beginPath();
    ctx.arc(ox + px, oy + py, 4, 0, Math.PI * 2);
    ctx.fill();
  }

  function toggle() {
    visible = !visible;
    canvas.classList.toggle("hidden", !visible);
  }

  // overlay: { route: [{x, z}, ...] | null, dest: {x, z} | null } (the selected destination and active route)
  function setOverlay(next) {
    overlay = { route: next.route ?? null, dest: next.dest ?? null };
  }

  return { draw, toggle, setOverlay };
}
