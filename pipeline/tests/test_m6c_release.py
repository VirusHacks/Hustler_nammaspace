"""M6 corrections (D-M6A-R2): production refuses unresolved quality violations of the drift gate; an incomplete gate
(BA unmeasured, T+90 timeout) ships the registered ARKit poses only with an explicit acknowledgement."""

import pytest

from namma.release import ACK_LABELS, DEV_ONLY_LABELS, _labels


def build(drift=None):
    prov = {"input": {"synthetic": False}, "qualityGate": {"status": "passed"},
            "coverage": {"complete": True}}
    if drift:
        prov["driftGate"] = {"status": drift, "fired": drift.startswith("fired"), "final": "arkit-registered"}
    return {"provenance": prov}


@pytest.mark.parametrize("status,label", [("fired-fallback", "drift-gate-failed"), ("fired-rejected", "drift-gate-failed"),
                                          ("incomplete", "drift-gate-incomplete"), ("timeout", "drift-gate-incomplete")])
def test_drift_gate_outcomes_become_release_labels(status, label):
    assert _labels(build(status)) == [label]


@pytest.mark.parametrize("status", ["not-fired", "fired-refined", None])
def test_resolved_drift_gates_add_no_label(status):
    assert _labels(build(status)) == []


def test_failed_drift_gate_is_development_only_and_incomplete_needs_an_ack():
    assert "drift-gate-failed" in DEV_ONLY_LABELS and "drift-gate-incomplete" in ACK_LABELS
