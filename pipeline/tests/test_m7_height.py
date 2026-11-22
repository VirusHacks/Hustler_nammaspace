"""M7 2.5D: the height field from fused LiDAR, end to end on SYNTHETIC ray-cast rooms (tests/arkit_scene.py): ingest ->
TSDF -> align -> 2.5D grid + height.png -> height-aware POI reachability. Flat room, legal and illegal stairs (with
and without a stair area), descents, a gentle ramp, lecture-hall tiers, an overhead shelf, unknown space, an upper
level walked over another floor, and unrepresentable heights. Not device data."""

import json
import math

import numpy as np
import pytest
from PIL import Image

import tests.arkit_scene as A
from namma.cli import main
from namma.grid25d import GridError, encode_meta

F = A.FLOOR_Y


def room(boxes, x1=8.0, ceiling=1.3):
    return A.Room(x0=-1.0, x1=x1, z0=-1.6, z1=1.6, floor=F, ceiling=ceiling, boxes=boxes)


def floor_at(boxes, x, z):
    h = 0.0
    for lo, hi, _ in boxes.values():
        if lo[1] <= F + 1e-9 and lo[0] <= x <= hi[0] and lo[2] <= z <= hi[2] and hi[1] - F < 1.0:
            h = max(h, hi[1] - F)
    return h


def walk(boxes, xs, eye=1.4, pitch=-28.0, zs=(-0.55, 0.55)):
    yaws = [0.0, 180.0, -60.0, -120.0, 60.0, 120.0, 90.0, -90.0]
    cams = []
    for i, x in enumerate(xs):
        z = zs[i % len(zs)]
        cams.append(dict(c=(float(x), F + floor_at(boxes, x, z) + eye, z), ypr=(yaws[i % len(yaws)], pitch, 0.0)))
    return cams


def build(tmp, boxes, cams, pois=(), edits=None, x1=8.0, ceiling=1.3, name="h"):
    b = tmp / f"{name}-bundle"
    A.build_bundle(b, room=room(boxes, x1, ceiling), cams=cams, pois=pois, image_size=(320, 240))
    w = tmp / f"{name}-work"
    s = w / "scene"
    s.mkdir(parents=True)
    if edits is not None:
        (s / "edits.json").write_text(json.dumps(edits))
    assert main(["venue-ingest", str(b), "--venue", "h", "--out", str(w / "ingest.json"),
                 "--registration", str(w / "registration.json")]) == 0
    assert main(["fuse", "-", "--ingest", str(w / "ingest.json"), "--out", str(w / "fused.ply")]) == 0
    assert main(["align-arkit", "-", "--ingest", str(w / "ingest.json"), "--fused", str(w / "fused.ply"),
                 "--scene", str(s / "scene.json"), "--name", name, "--stats", str(w / "align.json")]) == 0
    if edits is not None:
        from namma.scene import update_optional
        update_optional(s / "scene.json", edits={"url": "edits.json"})
    rc = main(["grid-arkit", "-", "--ingest", str(w / "ingest.json"), "--fused", str(w / "fused.ply"),
               "--scene", str(s / "scene.json"), "--out-png", str(s / "grid.png"),
               "--edits", str(s / "edits.json") if edits is not None else "", "--stats", str(w / "grid.json")])
    return w, s, rc


def pois_rc(w, s):
    rc = main(["pois", "-", "--ingest", str(w / "ingest.json"), "--scene", str(s / "scene.json"),
               "--out", str(s / "pois.json"), "--report", str(w / "pois_report.json")])
    return rc, json.loads((w / "pois_report.json").read_text())


def heights(s):
    sc = json.loads((s / "scene.json").read_text())
    g, h = sc["grid"], sc["height"]
    v = np.asarray(Image.open(s / "height.png"), dtype=np.float64)
    walk = np.asarray(Image.open(s / "grid.png")) > 127
    return sc, h["origin"] + v * h["step"], walk, g


def at(sc_g, x, z):
    return int((z - sc_g["originZ"]) // sc_g["cellSize"]), int((x - sc_g["originX"]) // sc_g["cellSize"])


def platform_reachable(s, rect=None):
    """Is any cell above 0.4 m reachable from the spawn under the height-aware rules (namma.nav)?"""
    from namma.grid import rasterize_blockers
    from namma.nav import NavGrid
    sc, h, walk_, g = heights(s)
    vals = np.asarray(Image.open(s / "height.png"), dtype=np.int64)
    stairs = rasterize_blockers([{"rect": rect}], np.array([g["originX"], g["originZ"]]), g["cellSize"], walk_.shape) \
        if rect else None
    nav = NavGrid(walk_, g["originX"], g["originZ"], g["cellSize"], heights=vals, stairs=stairs,
                  height_origin=sc["height"]["origin"])
    reach = nav.reachable_from(*nav.start_cell(sc["spawn"]["x"], sc["spawn"]["z"]))
    return bool((reach & (h > 0.4)).any()), nav, sc


STAIRS = {  # three 0.15 m risers (0.30 m treads) up to a 0.45 m platform across the whole width
    "s1": ((3.0, F, -1.6), (3.3, F + 0.15, 1.6), (180, 160, 120)),
    "s2": ((3.3, F, -1.6), (3.6, F + 0.30, 1.6), (170, 150, 110)),
    "s3": ((3.6, F, -1.6), (3.9, F + 0.45, 1.6), (160, 140, 100)),
    "platform": ((3.9, F, -1.6), (8.0, F + 0.45, 1.6), (150, 130, 90)),
}


@pytest.fixture(scope="module")
def stairs_scene(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("stairs")
    cams = walk(STAIRS, np.arange(-0.4, 7.2, 0.35))
    k = len(cams) - 3
    w, s, rc = build(tmp, STAIRS, cams, pois=[("stage", "Stage", k)])
    return tmp, cams, w, s, rc


def test_flat_room_gets_a_flat_height_field(tmp_path):
    w, s, rc = build(tmp_path, {}, walk({}, np.arange(-0.4, 7.2, 0.4)), pois=[("far-wall", "Far wall", 15)], name="flat")
    assert rc == 0
    sc, h, walk_, g = heights(s)
    assert sc["height"]["step"] == 0.02 and walk_.sum() > 1000
    assert np.abs(h[walk_]).max() <= 0.02 + 1e-9               # every walkable floor within one step of 0
    assert pois_rc(w, s)[0] == 0


def test_platform_heights_are_measured_and_encoded(stairs_scene):
    _, _, w, s, rc = stairs_scene
    assert rc == 0
    sc, h, walk_, g = heights(s)
    st = json.loads((w / "grid.json").read_text())
    ground = h[walk_ & (np.arange(walk_.shape[1])[None, :] * g["cellSize"] + g["originX"] < 2.5)]
    assert abs(np.median(ground)) <= 0.02
    # the platform, measured in scene coordinates (align moved the ground to y = 0; x/z may be rotated: use extremes)
    assert abs(st["heightRangeM"][1] - 0.45) <= 0.03 and abs(st["heightRangeM"][0]) <= 0.03
    assert set(np.unique(np.round((h[walk_] - sc["height"]["origin"]) / 0.02))) <= set(range(0, 26))


def test_stairs_without_a_stair_area_block_the_edge_not_the_cells(stairs_scene):
    _, _, w, s, _ = stairs_scene
    # risers of 0.15 m in one 5 cm edge exceed the ordinary 0.03 m (H-3): no platform cell is reachable from the spawn
    up, _, _ = platform_reachable(s)
    assert not up
    sc, h, walk_, g = heights(s)
    assert (walk_ & (h > 0.4)).sum() > 500                    # the platform cells themselves stay walkable (H-6)
    # the approved approach rule (M4A-9) then puts the stage's approach on the ground at the foot of the stairs
    rc, rep = pois_rc(w, s)
    stage = json.loads((s / "pois.json").read_text())["pois"][0]
    assert rc == 0 and abs(stage["approach"]["y"]) <= 0.03 and rep["pois"][0]["approachDistance"] > 0.5


def test_a_stair_area_makes_legal_stairs_walkable_up_and_down(tmp_path, stairs_scene):
    tmp, cams, w0, s0, _ = stairs_scene
    sc0 = json.loads((s0 / "scene.json").read_text())
    # the stair rect in scene coordinates: the cells between ground and platform heights, padded by one tread
    sc_, h, walk_, g = heights(s0)
    mid = walk_ & (h > 0.05) & (h < 0.4)
    rr, cc = np.nonzero(mid)
    x = g["originX"] + (cc + 0.5) * g["cellSize"]
    z = g["originZ"] + (rr + 0.5) * g["cellSize"]
    rect = [float(x.min() - 0.35), float(z.min() - 0.35), float(x.max() + 0.35), float(z.max() + 0.35)]
    edits = {"version": 1, "stairs": [{"rect": rect}]}
    w, s, rc = build(tmp_path, STAIRS, cams, pois=[("stage", "Stage", len(cams) - 3)], edits=edits, name="st2")
    assert rc == 0
    rc, rep = pois_rc(w, s)
    assert rc == 0 and rep["reachable"] == 1
    stage = json.loads((s / "pois.json").read_text())["pois"][0]
    assert abs(stage["approach"]["y"] - 0.45) <= 0.03          # height-aware approach
    assert abs(stage["view"]["position"][1] - (stage["approach"]["y"] + sc0["eyeHeight"])) < 1e-3
    # descending is the same edge set: the spawn is reachable back from the stage (undirected step rule)
    from namma.nav import NavGrid
    from namma.grid import rasterize_blockers
    sc, hh, walk2, g2 = heights(s)
    vals = np.asarray(Image.open(s / "height.png"), dtype=np.int64)
    stairs = rasterize_blockers([{"rect": rect}], np.array([g2["originX"], g2["originZ"]]), g2["cellSize"], walk2.shape)
    nav = NavGrid(walk2, g2["originX"], g2["originZ"], g2["cellSize"], heights=vals, stairs=stairs,
                  height_origin=sc["height"]["origin"])
    a = stage["approach"]
    back = nav.reachable_from(*nav.cell_at(a["x"], a["z"]))
    assert back[nav.start_cell(sc["spawn"]["x"], sc["spawn"]["z"])[::-1]]


def test_too_steep_stairs_stay_blocked_even_in_a_stair_area(tmp_path):
    steep = {"s1": ((3.0, F, -1.6), (3.3, F + 0.25, 1.6), (180, 160, 120)),
             "platform": ((3.3, F, -1.6), (8.0, F + 0.50, 1.6), (150, 130, 90))}
    cams = walk(steep, np.arange(-0.4, 7.2, 0.35))
    w, s, rc = build(tmp_path, steep, cams, pois=[("top", "Top", len(cams) - 3)],
                     edits={"version": 1, "stairs": [{"rect": [2.0, -2.0, 4.5, 2.0]}]}, name="steep")
    assert rc == 0
    assert not platform_reachable(s, [2.0, -2.0, 4.5, 2.0])[0]  # 0.25 m risers > 0.18 m even in the stair area (H-4)
    pois_rc(w, s)
    top = json.loads((s / "pois.json").read_text())["pois"][0]
    assert abs(top["approach"]["y"]) <= 0.03                    # approached from below, never on the platform


def test_a_gentle_ramp_is_walkable_without_a_stair_area(tmp_path):
    ramp = {f"r{i}": ((2.0 + 0.25 * i, F, -1.6), (2.0 + 0.25 * (i + 1) if i < 15 else 8.0, F + 0.02 * (i + 1), 1.6),
                      (160 + i, 140, 100)) for i in range(16)}  # 0.02 m every 0.25 m: an 8 % slope to 0.32 m
    cams = walk(ramp, np.arange(-0.4, 7.2, 0.35))
    w, s, rc = build(tmp_path, ramp, cams, pois=[("top", "Top of ramp", len(cams) - 3)], name="ramp")
    assert rc == 0
    rc, rep = pois_rc(w, s)
    assert rc == 0, rep
    sc, h, walk_, g = heights(s)
    assert abs(json.loads((w / "grid.json").read_text())["heightRangeM"][1] - 0.32) <= 0.03


def test_lecture_hall_tiers_need_their_aisle_as_stairs(tmp_path):
    tiers = {f"t{i}": ((2.0 + 0.9 * i, F, -1.6), (8.0, F + 0.15 * (i + 1), 1.6), (150 - 10 * i, 140, 120)) for i in range(4)}
    cams = walk(tiers, np.arange(-0.4, 7.2, 0.3))
    w, s, rc = build(tmp_path, tiers, cams, pois=[("back-row", "Back row", len(cams) - 2)], name="tiers")
    assert rc == 0
    assert not platform_reachable(s)[0]                         # 0.15 m tier edges: not an ordinary step
    w2, s2, rc2 = build(tmp_path, tiers, cams, pois=[("back-row", "Back row", len(cams) - 2)],
                        edits={"version": 1, "stairs": [{"rect": [-2.0, -3.0, 10.0, 3.0]}]}, name="tiers2")
    assert rc2 == 0 and pois_rc(w2, s2)[0] == 0
    assert platform_reachable(s2, [-2.0, -3.0, 10.0, 3.0])[0]   # the aisle as a stair area: every tier reachable
    back = json.loads((s2 / "pois.json").read_text())["pois"][0]
    assert back["approach"]["y"] > 0.4
    st = json.loads((w2 / "grid.json").read_text())
    assert abs(st["heightRangeM"][1] - 0.60) <= 0.03


def test_an_overhead_shelf_is_not_an_obstacle_or_a_floor(tmp_path):
    shelf = {"shelf": ((2.5, F + 1.95, -1.0), (3.5, F + 2.05, -0.2), (90, 90, 160))}  # over the walkway, above the band
    w, s, rc = build(tmp_path, shelf, walk(shelf, np.arange(-0.4, 7.2, 0.4)), x1=8.0, ceiling=1.3, name="shelf")
    assert rc == 0
    sc, h, walk_, g = heights(s)
    st = json.loads((w / "grid.json").read_text())
    assert abs(st["heightRangeM"][1]) <= 0.03                  # the shelf top never becomes a floor
    r0, c0 = at(g, 2.7, -0.8)
    r1, c1 = at(g, 3.3, -0.4)
    assert walk_[r0:r1 + 1, c0:c1 + 1].mean() > 0.9            # the floor under it stays walkable: not an obstacle


def test_unknown_space_stays_blocked(stairs_scene):
    _, _, w, s, _ = stairs_scene
    sc, h, walk_, g = heights(s)
    st = json.loads((w / "grid.json").read_text())
    assert st["unknownBlockedM2"] > 0 and not walk_[0, :].any() and not walk_[:, 0].any()


def test_an_upper_level_walked_over_another_floor_is_refused(tmp_path):
    mezz = {"deck": ((3.0, F + 1.2, -1.6), (6.0, F + 1.3, 0.2), (120, 120, 120))}  # a deck 1.3 m up over z < 0.2
    below = [dict(c=(float(x), F + 1.4, 1.0), ypr=(y, -35.0, 0.0)) for x, y in zip(np.arange(0.0, 7.0, 0.4), [0.0, -60.0, 60.0, 180.0] * 5)]
    above = [dict(c=(float(x), F + 1.3 + 1.4, -0.8), ypr=(y, -40.0, 0.0)) for x, y in zip(np.arange(3.4, 5.8, 0.3), [90.0, -90.0, 0.0] * 4)]
    w, s, rc = build(tmp_path, mezz, below + above, x1=8.0, ceiling=4.0, name="mezz")
    assert rc == 1                                            # GridError: overlapping walkable levels
    assert not (s / "height.png").exists()


def test_unrepresentable_heights_are_refused():
    h = np.full((4, 4), np.nan)
    h[0, 0], h[3, 3] = 0.0, 5.12
    with pytest.raises(GridError, match="cannot be represented"):
        encode_meta(h, 0.02)
    h[3, 3] = 5.10
    assert encode_meta(h, 0.02)["origin"] == 0.0
