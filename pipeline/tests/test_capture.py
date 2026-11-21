import copy
import json
from pathlib import Path

import pytest

from namma.capture import CaptureError, in_segments, load_capture, overhead_names, validate_capture
from namma.cli import main

TEMPLATE = Path(__file__).resolve().parents[2] / "docs" / "capture.template.json"


def good() -> dict:
    return copy.deepcopy(json.loads(TEMPLATE.read_text()))


def problems(obj) -> list[str]:
    with pytest.raises(CaptureError) as e:
        validate_capture(obj)
    return e.value.problems


def test_template_is_valid():
    cap, warnings = load_capture(TEMPLATE)
    assert cap["cameraHeight"] == 1.35 and warnings == []


def test_missing_fields_are_listed_together():
    obj = good()
    del obj["cameraHeight"], obj["device"]
    assert any("cameraHeight" in p and "device" in p for p in problems(obj))


@pytest.mark.parametrize("height", [0.5, 2.5, "1.35", None])
def test_camera_height_must_be_plausible_metres(height):
    obj = good()
    obj["cameraHeight"] = height
    assert any(p.startswith("cameraHeight") for p in problems(obj))


def test_measurements_need_two_sensible_entries():
    obj = good()
    obj["measurements"] = obj["measurements"][:1]
    assert any("at least 2" in p for p in problems(obj))
    obj = good()
    obj["measurements"][1]["metres"] = 432  # centimetres by mistake
    assert any("measurements[1].metres" in p for p in problems(obj))
    obj = good()
    obj["measurements"][1]["id"] = obj["measurements"][0]["id"]
    assert any("used twice" in p for p in problems(obj))


def test_measurement_locator_needs_point_and_axis():
    obj = good()
    obj["measurements"][0]["at"] = [1.0, 2.0]
    assert any("both" in p for p in problems(obj))
    obj["measurements"][0]["axis"] = "y"
    assert any(".axis" in p for p in problems(obj))
    obj["measurements"][0]["axis"] = "x"
    validate_capture(obj)


def test_segments_blockers_and_options():
    obj = good()
    obj["overheadSegments"] = [[30, 10]]
    obj["blockers"] = [{"rect": [0, 0, 1, 1]}, {"line": [[0, 0], [1, 0]], "width": 5}, {"rect": [1, 1, 0, 0]}]
    obj["scaleCorrection"] = "yes"
    found = problems(obj)
    assert any(p.startswith("overheadSegments[0]") for p in found)
    assert any(p.startswith("blockers[1].width") for p in found)
    assert any(p.startswith("blockers[2].rect") for p in found)
    assert any(p.startswith("scaleCorrection") for p in found)


def test_portrait_and_typos_are_warnings_not_errors():
    obj = good()
    obj["orientation"] = "portrait"
    obj["camHeight"] = 1.3
    _, warnings = validate_capture(obj)
    assert any("landscape" in w for w in warnings) and any("camHeight" in w for w in warnings)


def test_bad_json_points_at_the_line(tmp_path):
    # The error must name the file and give the parser's line/column. Which line Python's json module blames for a
    # trailing comma differs between interpreter builds (line 2 = the comma on older 3.12 patch releases, line 3 =
    # the closing brace on 3.12.16), so compare against the location the parser itself reports instead of a
    # hard-coded line, and require that location to fall on the comma line or the line after it.
    text = '{\n "version": 1,\n}'
    p = tmp_path / "capture.json"
    p.write_text(text)
    with pytest.raises(json.JSONDecodeError) as parsed:
        json.loads(text)
    where = f"line {parsed.value.lineno}, column {parsed.value.colno}"
    assert parsed.value.lineno in (2, 3)
    with pytest.raises(CaptureError) as e:
        load_capture(p)
    (message,) = e.value.problems
    assert str(p) in message and "not valid JSON" in message and message.endswith(where)


def test_overhead_lookup(tmp_path):
    assert in_segments(50, [[48, 66]]) and not in_segments(70, [[48, 66]])
    m = tmp_path / "frames.json"
    m.write_text(json.dumps({"frames": {"frame_00001.jpg": {"t": 0.2, "overhead": False},
                                        "frame_00002.jpg": {"t": 50.0, "overhead": True}}}))
    assert overhead_names(m) == {"frame_00002.jpg"}
    assert overhead_names(None) == set() and overhead_names(tmp_path / "missing.json") == set()


def test_capture_check_cli(tmp_path, capsys):
    assert main(["capture-check", str(TEMPLATE), "--name", "home"]) == 0
    bad = tmp_path / "capture.json"
    bad.write_text(json.dumps({**good(), "cameraHeight": 13.5}))
    assert main(["capture-check", str(bad)]) == 1
    assert "cameraHeight" in capsys.readouterr().err
