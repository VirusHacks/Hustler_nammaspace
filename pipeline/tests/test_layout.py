import json

import numpy as np
import pytest
from PIL import Image

from namma.cli import main
from namma.grid import Grid, build_grid, grid_meta, load_grid_png, save_grid_png
from namma.layout import build_layout, estimate_ceiling_height, merge_rectangles, object_boxes
from tests.test_grid import room


def room_with_ceiling():
    c = np.mgrid[0:4:0.05, 0:3:0.05].reshape(2, -1).T
    ceiling = np.c_[c[:, 0], np.full(len(c), 2.6), c[:, 1]]
    return np.vstack([room(), ceiling])


def room_grid(xyz):
    return build_grid(xyz, np.full(len(xyz), 0.9), seeds_xz=np.array([[0.5, 0.5], [3.5, 2.5]]))


def test_ceiling_is_highest_dense_band():
    rng = np.random.default_rng(2)
    h = np.concatenate([rng.normal(0.0, 0.005, 4000), rng.normal(2.6, 0.005, 3000), rng.uniform(3, 4, 40)])
    assert estimate_ceiling_height(h, cam_median=1.4) == pytest.approx(2.6, abs=0.03)


def test_merge_rectangles_exact_cover():
    m = np.zeros((5, 6), bool)
    m[0:5, 0:2] = True
    m[3:5, 2:6] = True
    cover = np.zeros(m.shape, int)
    for r0, c0, r1, c1 in merge_rectangles(m):
        cover[r0:r1, c0:c1] += 1
    assert (cover == m.astype(int)).all()  # exact cover, no overlaps
    assert len(merge_rectangles(np.ones((3, 4), bool))) == 1
    assert merge_rectangles(np.zeros((2, 2), bool)) == []


def test_object_box_rotated_bar():
    cell = 0.05
    g = Grid(free=np.zeros((80, 80), bool), origin_x=0.0, origin_z=0.0, cell=cell)
    rr, cc = np.mgrid[0:80, 0:80]
    x, z = (cc + 0.5) * cell - 2.0, (rr + 0.5) * cell - 2.0
    u = (x + z) / np.sqrt(2)   # along the 45° long axis
    v = (-x + z) / np.sqrt(2)
    mask = (np.abs(u) <= 1.0) & (np.abs(v) <= 0.2)
    boxes = object_boxes(mask, np.where(mask, 0.8, np.nan), g)
    assert len(boxes) == 1
    b = boxes[0]
    assert b["size"][0] == pytest.approx(2.0, abs=0.15)
    assert b["size"][1] == pytest.approx(0.4, abs=0.15)
    assert abs(b["yaw"]) == pytest.approx(np.pi / 4, abs=0.1)
    assert b["center"] == pytest.approx([2.0, 2.0], abs=0.05)


def test_room_layout():
    xyz = room_with_ceiling()
    layout = build_layout(xyz, np.full(len(xyz), 0.9), room_grid(xyz), cam_median=1.4)
    assert layout["ceilingHeight"] == pytest.approx(2.6, abs=0.05)
    assert any(r[0] <= 0.0 <= r[2] and r[1] <= 1.5 <= r[3] for r in (w["rect"] for w in layout["walls"]))
    assert len(layout["objects"]) == 1
    o = layout["objects"][0]
    assert o["center"] == pytest.approx([2.0, 1.5], abs=0.1)
    assert o["size"] == pytest.approx([1.0, 1.0], abs=0.15)
    assert o["height"] == pytest.approx(0.75, abs=0.05)
    assert o["label"] is None and o["id"] == "o1"


def test_layout_respects_hand_edited_grid(tmp_path):
    xyz = room_with_ceiling()
    g = room_grid(xyz)
    save_grid_png(g, tmp_path / "grid.png")
    arr = np.array(Image.open(tmp_path / "grid.png"))
    r0, c0 = g.cell_of(1.45, 0.95)
    r1, c1 = g.cell_of(2.55, 2.05)
    arr[r0:r1 + 1, c0:c1 + 1] = 255  # a human paints the table as walkable
    Image.fromarray(arr).save(tmp_path / "grid.png")
    g2 = load_grid_png(grid_meta(g), tmp_path / "grid.png")
    assert build_layout(xyz, np.full(len(xyz), 0.9), g2, cam_median=1.4)["objects"] == []


def test_demo_scene_has_layout(tmp_path):
    assert main(["demo-scene", str(tmp_path)]) == 0
    s = json.loads((tmp_path / "scene.json").read_text())
    assert s["layout"] == {"url": "layout.json"}
    layout = json.loads((tmp_path / "layout.json").read_text())
    assert len(layout["objects"]) == 1  # the red box
    assert len(layout["walls"]) >= 4


def test_layout_cli_writes_and_links(tmp_path):
    main(["demo-scene", str(tmp_path)])
    out = tmp_path / "layout2.json"
    assert main(["layout", "--ply", str(tmp_path / "splat.ply"), "--scene", str(tmp_path / "scene.json"),
                 "--out", str(out)]) == 0
    assert json.loads(out.read_text())["version"] == 1
    assert json.loads((tmp_path / "scene.json").read_text())["layout"] == {"url": "layout2.json"}


def test_blockers_become_walls():
    import numpy as np
    from namma.grid import Grid
    from namma.layout import build_layout
    free = np.ones((40, 40), dtype=bool)
    free[:, 20] = False  # a blocked column with no splats in it: glass
    grid = Grid(free=free, origin_x=0.0, origin_z=0.0, cell=0.05)
    xyz = np.c_[np.full(10, 0.5), np.linspace(0.2, 2.5, 10), np.full(10, 0.5)]
    layout = build_layout(xyz, np.full(10, 0.9), grid, cam_median=1.4, blockers=[{"rect": [1.0, 0.0, 1.05, 2.0]}])
    assert any(w["rect"][0] <= 1.02 <= w["rect"][2] for w in layout["walls"])
    assert build_layout(xyz, np.full(10, 0.9), grid, cam_median=1.4)["walls"] == []
