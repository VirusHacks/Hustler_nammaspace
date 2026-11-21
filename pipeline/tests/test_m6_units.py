"""M6 unit tests: marker-based rigid estimation (known answers, reflection, scale, tilt, degeneracy), the drift-gate
thresholds at their exact boundaries, every gate decision path (including the T+90 timeout, which is never a passed
gate), the event clock and pose-set identity. Pure functions; no bundles."""

import json
import math

import numpy as np
import pytest

from namma import refine as RF
from namma import zones as Z
from namma.bundle import pose_set_digest, pose_set_id


def marker_world(x, z, yaw_deg, y=0.0):
    a = math.radians(yaw_deg)
    T = np.eye(4)
    T[:3, :3] = [[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]
    # marker +y = normal: rotate the print so its normal is horizontal (wall mounted)
    wall = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], dtype=float)
    T[:3, :3] = T[:3, :3] @ wall
    T[:3, 3] = [x, y, z]
    return T


def points_of(Ts):
    return np.vstack([Z.marker_points([float(v) for v in T.T.ravel()], [0.15, 0.15]) for T in Ts])


MARKERS = [marker_world(0, -2.5, 0), marker_world(3, 2.5, 180), marker_world(6, -2.5, 0)]


def test_yaw_fit_recovers_a_known_rigid_transform_exactly():
    G = Z.yaw_T(math.radians(37.0), [1.2, -0.3, 4.5])
    P = points_of(MARKERS)
    Q = Z.apply(G, P)
    est = Z.pair_estimate(P, Q, 3, {})
    assert est["problems"] == []
    assert np.abs(est["T"] - G).max() < 1e-12
    assert abs(est["scale"] - 1) < 1e-9 and est["tiltDeg"] < 1e-6 and est["residualMaxM"] < 1e-9


def test_a_single_marker_already_determines_the_transform():
    G = Z.yaw_T(math.radians(-120.0), [0.5, 0.0, -2.0])
    P = points_of(MARKERS[:1])
    est = Z.pair_estimate(P, Z.apply(G, P), 1, {})
    assert est["problems"] == [] and np.abs(est["T"] - G).max() < 1e-12


def test_reflected_correspondences_are_rejected():
    P = points_of(MARKERS)
    Q = P * np.array([-1.0, 1.0, 1.0])  # mirror x
    est = Z.pair_estimate(P, Q, 3, {})
    assert any(p.startswith("reflection") for p in est["problems"])


def test_sim3_scale_outside_one_percent_is_rejected_never_applied():
    P = points_of(MARKERS)
    for s, ok in ((1.009, True), (1.011, False), (0.985, False)):
        est = Z.pair_estimate(P, P * s, 3, {"maxEdgeResidualM": 1.0})
        assert any(p.startswith("scale") for p in est["problems"]) is (not ok), s
        assert abs(np.linalg.det(est["T"][:3, :3]) - 1) < 1e-12  # the transform itself is always rigid


def test_disagreement_about_gravity_is_rejected():
    P = points_of(MARKERS)
    a = math.radians(5.0)
    R = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    est = Z.pair_estimate(P, P @ R.T, 3, {"maxEdgeResidualM": 1.0})
    assert any(p.startswith("tilt") for p in est["problems"])
    assert est["tiltDeg"] == pytest.approx(5.0, abs=1e-6)


def test_degenerate_and_inconsistent_geometry_is_rejected():
    col = np.c_[np.zeros(6), np.linspace(0, 1, 6), np.zeros(6)]  # one vertical line: yaw undetermined
    assert any(p.startswith("degenerate") for p in Z.pair_estimate(col, col, 1, {})["problems"])
    assert any(p.startswith("degenerate") for p in Z.pair_estimate(col, col, 0, {})["problems"])
    P = points_of(MARKERS)
    Q = P.copy()
    Q[12:18] += [0.0, 0.0, 0.3]  # the third marker 30 cm off
    assert any(p.startswith("residual") for p in Z.pair_estimate(P, Q, 3, {})["problems"])


def test_joint_fit_closes_a_loop_and_reports_closure():
    G = {"b": Z.yaw_T(0.3, [2, 0, 1]), "c": Z.yaw_T(-0.8, [5, 0, -1])}
    units = {"a": {"markers": {}}, "b": {"markers": {}}, "c": {"markers": {}}}
    world = {m: points_of([T]) for m, T in zip("XYZ", MARKERS)}
    seen = {"a": "XZ", "b": "XY", "c": "YZ"}  # a~b via X, b~c via Y, c~a via Z: a cycle
    for u, ms in seen.items():
        Ginv = Z.invert(G[u]) if u in G else np.eye(4)
        for m in ms:
            pts = Z.apply(Ginv, world[m])
            units[u]["markers"][m] = {"points": pts, "observations": [pts], "refs": [f"{u}/{m}"], "spreadM": 0.0}
    reg = Z.register_markers(units, "a", {})
    for u, T in G.items():
        assert np.abs(reg["transforms"][u] - T).max() < 1e-9
    assert len(reg["loops"]) == 1 and reg["loops"][0]["translationM"] < 1e-9
    assert reg["conflicts"] == [] and max(r["residualM"] for r in reg["markerResiduals"]) < 1e-9


# --- drift gate: thresholds and decisions ------------------------------------------------------------------------

def test_gate_thresholds_are_strictly_greater_at_the_exact_boundaries():
    assert RF.GATE == {"markerResidualM": 0.08, "baDeltaP90M": 0.08, "seamResidualM": 0.05}  # [A 5.4]
    assert RF.gate_triggers(0.08, 0.08, 0.05)["fired"] == []
    eps = 1e-9
    assert RF.gate_triggers(0.08 + eps, 0, 0)["fired"] == ["markerResidualM"]
    assert RF.gate_triggers(0, 0.08 + eps, 0)["fired"] == ["baDeltaP90M"]
    assert RF.gate_triggers(0, 0, 0.05 + eps)["fired"] == ["seamResidualM"]
    assert RF.gate_triggers(0.15, None, 0.15)["fired"] == ["markerResidualM", "seamResidualM"]   # 15 cm drift
    assert RF.gate_triggers(None, None, None)["unmeasured"] == ["markerResidualM", "baDeltaP90M", "seamResidualM"]


def ok_refinement(p90=0.02):
    return {"status": "ok", "deltas": {"translationM": {"p90": p90}}}


def test_decision_not_fired_keeps_the_registered_poses():
    d = RF.decide({"markerResidualMedianM": 0.01, "seamResidualM": 0.01}, ok_refinement(), {"markerResidualMedianM": 0.0})
    assert d["status"] == "not-fired" and d["fired"] is False and d["final"] == "arkit-registered"


def test_ba_delta_alone_fires_and_a_better_refinement_is_used():
    before = {"markerResidualMedianM": 0.03, "seamResidualM": 0.04}
    d = RF.decide(before, ok_refinement(0.1), {"markerResidualMedianM": 0.01, "seamResidualM": 0.01})
    assert d["status"] == "fired-refined" and d["final"] == "refined" and d["gate"]["fired"] == ["baDeltaP90M"]


def test_fired_gate_rejects_a_degraded_refinement():
    before = {"markerResidualMedianM": 0.01, "seamResidualM": 0.06}
    d = RF.decide(before, ok_refinement(), {"markerResidualMedianM": 0.05, "seamResidualM": 0.02})
    assert d["status"] == "fired-rejected" and d["final"] == "arkit-registered"
    assert "markerResidualMedianM" in d["reason"]


@pytest.mark.parametrize("status", ["rejected", "failed", "unsupported", "unavailable", "timeout"])
def test_fired_gate_with_an_unusable_refinement_falls_back_to_the_registered_poses(status):
    d = RF.decide({"markerResidualMedianM": 0.01, "seamResidualM": 0.14}, {"status": status, "reason": "x"}, None)
    assert d["status"] == "fired-fallback" and d["fired"] is True and d["final"] == "arkit-registered"


def test_a_timeout_is_never_a_passed_gate():
    d = RF.decide({"markerResidualMedianM": 0.0, "seamResidualM": 0.0}, {"status": "timeout", "reason": "deadline"}, None)
    assert d["status"] == "timeout" and d["fired"] is None and d["final"] == "arkit-registered"
    assert "INCOMPLETE" in d["reason"] and "not passed" in d["reason"]
    d = RF.decide({"markerResidualMedianM": 0.0, "seamResidualM": 0.0}, {"status": "rejected", "reason": "scale"}, None)
    assert d["status"] == "incomplete" and d["fired"] is None


def test_refine_stops_at_a_passed_deadline_without_running_colmap(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(RF, "_load", lambda p: ({"poseSet": {"id": "arkit-registered-x"}}, None, []))
    monkeypatch.setattr(RF, "run_colmap_ba", lambda *a, **k: calls.append(1))
    rec = RF.refine(tmp_path / "ingest.json", tmp_path, tmp_path, deadline=0.0)
    assert rec["status"] == "timeout" and calls == []


def test_event_clock_is_recorded_once_and_explicit_t0_wins(tmp_path):
    a = RF.event_clock(tmp_path, now=1000.0)
    b = RF.event_clock(tmp_path, now=99999.0)              # a rerun keeps the first T
    assert a["t0"] == b["t0"] == 1000.0 and b["deadline"] == 1000.0 + 90 * 60
    c = RF.event_clock(tmp_path, explicit="2026-11-30T10:00:00Z")
    assert c["source"] == "EVENT_T0" and c["deadline"] - c["t0"] == 5400
    assert json.loads((tmp_path / "event.json").read_text())["t0"] == c["t0"]


def test_pose_set_identity_is_content_based():
    tr = {"b": [1.0] * 16, "a": [0.5] * 16}
    assert pose_set_digest("arkit-registered", tr) == pose_set_digest("arkit-registered", dict(reversed(tr.items())))
    assert pose_set_digest("arkit-registered", tr) != pose_set_digest("refined", tr)
    tr2 = {**tr, "a": [0.5] * 15 + [0.5000001]}
    assert pose_set_digest("x", tr) != pose_set_digest("x", tr2)
    assert pose_set_id({"poseSet": {"id": "refined-abc"}}) == "refined-abc"
    m4 = pose_set_id({"provenance": {"manifestSha256": "f" * 64}})
    assert m4.startswith("arkit-") and m4 == pose_set_id({"provenance": {"manifestSha256": "f" * 64}})


def test_colmap_pose_round_trip():
    from namma.arkit_io import arkit_to_colmap, rotmat_to_qvec
    T = np.eye(4)
    T[:3, :3] = Z.rot_y(0.7) @ np.array([[1, 0, 0], [0, math.cos(0.2), -math.sin(0.2)], [0, math.sin(0.2), math.cos(0.2)]])
    T[:3, 3] = [1, 2, 3]
    R, t = arkit_to_colmap(T)
    assert np.abs(RF.arkit_from_colmap(rotmat_to_qvec(R), t) - T).max() < 1e-12


def test_supplemental_localised_trigger_uses_the_seam_limit_and_is_reported_separately():
    from namma.refine import SUPPLEMENTAL
    assert SUPPLEMENTAL == {"localSeamResidualM": 0.05}
    t = RF.gate_triggers(0.01, None, 0.049, local=0.05)
    assert t["fired"] == [] and t["signals"]["localSeamResidualM"] == 0.05      # strictly greater
    t = RF.gate_triggers(0.01, None, 0.049, local=0.054)
    assert t["fired"] == ["localSeamResidualM"] and "localSeamResidualM" in t["supplemental"]
    assert "localSeamResidualM" not in RF.gate_triggers(0.01, None, 0.01)["signals"]  # unmeasured: not evaluated
    d = RF.decide({"markerResidualMedianM": 0.03, "seamResidualM": 0.049, "localSeamResidualM": 0.054},
                  {"status": "rejected", "reason": "x"}, None)
    assert d["status"] == "fired-fallback" and d["gate"]["fired"] == ["localSeamResidualM"]
