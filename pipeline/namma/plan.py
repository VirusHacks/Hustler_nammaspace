"""Measured floor plan (SVG in world metres) from the walkability grid and the structural layout."""

import json
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from namma.cli import COMMANDS
from namma.grid import Grid, load_grid_png
from namma.layout import merge_rectangles
from namma.scene import read_scene, update_scene

MARGIN = 0.6  # m around the drawing for the title and scale bar

STYLE = """
.floor { fill: #f3efe6; }
.wall { fill: #2b2f36; }
.object polygon { fill: rgba(79, 156, 249, 0.18); stroke: #2f7de1; stroke-width: 0.03; }
.object text, .scale text { font: 0.16px system-ui, sans-serif; fill: #1f4f8f; }
.object text { text-anchor: middle; dominant-baseline: middle; }
.scale line { stroke: #2b2f36; stroke-width: 0.04; }
.scale text { fill: #2b2f36; }
.title { font: 600 0.22px system-ui, sans-serif; fill: #2b2f36; }
"""


def _corners(center, size, yaw) -> np.ndarray:
    """Same convention as the viewer: three.js yaw turns local +X to (cos, −sin) in x/z."""
    u = np.array([np.cos(yaw), -np.sin(yaw)])
    v = np.array([np.sin(yaw), np.cos(yaw)])
    c, (w, d) = np.asarray(center, float), size
    return np.array([c + (a * w * u + b * d * v) / 2 for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


def _f(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".")


def plan_svg(layout: dict, grid: Grid, title: str) -> str:
    h, w = grid.free.shape
    x0, z0, width, depth = grid.origin_x, grid.origin_z, w * grid.cell, h * grid.cell
    area = float(grid.free.sum()) * grid.cell ** 2
    vb = (x0 - MARGIN, z0 - MARGIN, width + 2 * MARGIN, depth + 2 * MARGIN)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(_f(v) for v in vb)}">',
           f"<style>{STYLE}</style>"]
    for r0, c0, r1, c1 in merge_rectangles(grid.free):
        out.append(f'<rect class="floor" x="{_f(x0 + c0 * grid.cell)}" y="{_f(z0 + r0 * grid.cell)}" '
                   f'width="{_f((c1 - c0) * grid.cell)}" height="{_f((r1 - r0) * grid.cell)}"/>')
    for wall in layout["walls"]:
        a, b, c, d = wall["rect"]
        out.append(f'<rect class="wall" x="{_f(a)}" y="{_f(b)}" width="{_f(c - a)}" height="{_f(d - b)}"/>')
    for o in layout["objects"]:
        pts = " ".join(f"{_f(x)},{_f(z)}" for x, z in _corners(o["center"], o["size"], o["yaw"]))
        label = escape(o.get("label") or o["id"])
        out.append(f'<g class="object" data-id="{escape(o["id"])}"><polygon points="{pts}"/>'
                   f'<text x="{_f(o["center"][0])}" y="{_f(o["center"][1])}">{label}</text></g>')
    sx, sy = x0, z0 + depth + MARGIN * 0.55
    out.append(f'<g class="scale"><line x1="{_f(sx)}" y1="{_f(sy)}" x2="{_f(sx + 1.0)}" y2="{_f(sy)}"/>'
               f'<text x="{_f(sx + 1.1)}" y="{_f(sy + 0.06)}">1 m</text></g>')
    rows, cols = np.nonzero(grid.free)  # the floor's own extent, not the grid canvas (which has padding)
    span_x = (cols.max() - cols.min() + 1) * grid.cell if cols.size else 0.0
    span_z = (rows.max() - rows.min() + 1) * grid.cell if rows.size else 0.0
    out.append(f'<text class="title" x="{_f(x0)}" y="{_f(z0 - MARGIN * 0.4)}">{escape(title)} · walkable '
               f'{area:.1f} m² · floor spans {span_x:.1f} × {span_z:.1f} m</text>')
    out.append("</svg>")
    return "\n".join(out)


def write_plan(scene_dir: Path, scene: dict, out: Path) -> None:
    grid = load_grid_png(scene["grid"], scene_dir / scene["grid"]["url"])
    layout = json.loads((scene_dir / scene["layout"]["url"]).read_text())
    out.write_text(plan_svg(layout, grid, scene.get("name", "Floor plan")))


def _add_arguments(p):
    p.add_argument("--scene", type=Path, required=True, help="reads grid.png and layout.json via scene.json")
    p.add_argument("--out", type=Path, required=True, help="plan.svg, next to scene.json")


def _run(args) -> int:
    write_plan(args.scene.parent, read_scene(args.scene), args.out)
    update_scene(args.scene, plan={"url": args.out.name})
    print(f"plan -> {args.out}")
    return 0


COMMANDS.append(("plan", _add_arguments, _run))
