// Guided tour along the (smoothed, evenly paced) capture path from tour.json.

export function createTour(points, speed = 0.8) {
  const cum = [0];
  for (let i = 1; i < points.length; i++) {
    cum.push(cum[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].z - points[i - 1].z));
  }
  const length = cum[cum.length - 1];
  const duration = length / speed;

  function sample(t) {
    const d = Math.min(Math.max(t, 0), duration) * speed;
    if (points.length === 1 || d <= 0) return { ...points[0] };
    if (d >= length) return { ...points[points.length - 1] };
    let lo = 0;
    let hi = points.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (cum[mid] <= d) lo = mid;
      else hi = mid;
    }
    const f = (d - cum[lo]) / (cum[hi] - cum[lo] || 1);
    const a = points[lo];
    const b = points[hi];
    const lerp = (u, v) => u + (v - u) * f;
    return { x: lerp(a.x, b.x), y: lerp(a.y, b.y), z: lerp(a.z, b.z), yaw: lerp(a.yaw, b.yaw), pitch: lerp(a.pitch, b.pitch) };
  }

  // Time of the tour point closest to (x, z), so a tour started mid-walk continues from there.
  function nearestTime(x, z) {
    let best = 0;
    let bestD = Infinity;
    points.forEach((p, i) => {
      const d = Math.hypot(p.x - x, p.z - z);
      if (d < bestD) [best, bestD] = [i, d];
    });
    return cum[best] / speed;
  }

  return { duration, length, sample, nearestTime };
}

export async function loadTour(meta, baseUrl) {
  const res = await fetch(baseUrl + meta.url);
  if (!res.ok) throw new Error(`tour.json missing (${res.status})`);
  const data = await res.json();
  return createTour(data.points, data.speed);
}
