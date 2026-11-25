// Full-screen floor plan (plan.svg, drawn in world metres) with a live "you are here" marker; click to go there.

const NS = "http://www.w3.org/2000/svg";

export function parseViewBox(s) {
  const [x, y, width, height] = s.trim().split(/[\s,]+/).map(Number);
  return { x, y, width, height };
}

// Client pixel → world (x, z) for an SVG laid out with preserveAspectRatio="xMidYMid meet".
export function viewBoxToWorld(vb, rect, clientX, clientY) {
  const scale = Math.min(rect.width / vb.width, rect.height / vb.height);
  const left = rect.left + (rect.width - vb.width * scale) / 2;
  const top = rect.top + (rect.height - vb.height * scale) / 2;
  return { x: vb.x + (clientX - left) / scale, z: vb.y + (clientY - top) / scale };
}

export async function createPlanView(container, url, { onPick }) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`plan.svg missing (${res.status})`);
  container.innerHTML = await res.text(); // our own pipeline output, same origin
  const svg = container.querySelector("svg");
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
  const vb = parseViewBox(svg.getAttribute("viewBox"));
  const you = document.createElementNS(NS, "g");
  you.setAttribute("class", "you");
  you.innerHTML = '<line x1="0" y1="0" x2="0" y2="-0.45"/><circle r="0.16"/>';
  svg.appendChild(you);
  svg.addEventListener("click", (e) => onPick(viewBoxToWorld(vb, svg.getBoundingClientRect(), e.clientX, e.clientY)));
  return {
    // Forward is (−sin yaw, −cos yaw) in x/z; SVG rotate() is clockwise in y-down space, hence −yaw.
    update(player) {
      you.setAttribute("transform", `translate(${player.x} ${player.z}) rotate(${(-player.yaw * 180) / Math.PI})`);
    },
  };
}
