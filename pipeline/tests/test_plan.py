import json
import xml.etree.ElementTree as ET

import numpy as np

from namma.cli import main
from namma.layout import build_layout
from namma.plan import plan_svg
from tests.test_layout import room_grid, room_with_ceiling

SVG = "{http://www.w3.org/2000/svg}"


def room_plan():
    xyz = room_with_ceiling()
    grid = room_grid(xyz)
    layout = build_layout(xyz, np.full(len(xyz), 0.9), grid, cam_median=1.4)
    return layout, grid, ET.fromstring(plan_svg(layout, grid, "Test room"))


def classed(root, tag, cls):
    return [e for e in root.iter(SVG + tag) if cls in (e.get("class") or "").split()]


def test_plan_draws_every_wall_and_object():
    layout, _, root = room_plan()
    assert len(classed(root, "rect", "wall")) == len(layout["walls"])
    assert len(classed(root, "g", "object")) == len(layout["objects"]) == 1


def test_plan_scale_bar_is_one_metre():
    _, _, root = room_plan()
    line = next(classed(root, "g", "scale")[0].iter(SVG + "line"))
    assert float(line.get("x2")) - float(line.get("x1")) == 1.0


def test_plan_title_reports_walkable_area():
    _, grid, root = room_plan()
    area = grid.free.sum() * grid.cell ** 2
    title = "".join(classed(root, "text", "title")[0].itertext())
    assert f"{area:.1f} m²" in title and "Test room" in title


def test_demo_scene_has_plan(tmp_path):
    assert main(["demo-scene", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "scene.json").read_text())["plan"] == {"url": "plan.svg"}
    ET.fromstring((tmp_path / "plan.svg").read_text())  # well-formed


def test_plan_title_reports_the_floor_extent_not_the_padded_canvas(tmp_path):
    import re

    from namma.cli import main
    assert main(["demo-scene", str(tmp_path)]) == 0
    title = re.search(r'class="title"[^>]*>([^<]*)<', (tmp_path / "plan.svg").read_text()).group(1)
    w, d = map(float, re.search(r"floor spans ([\d.]+) × ([\d.]+) m", title).groups())
    assert abs(w - 5.0) <= 0.1 and abs(d - 4.0) <= 0.1  # the demo room is 5 × 4 m
