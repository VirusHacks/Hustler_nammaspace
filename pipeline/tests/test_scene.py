import json

from namma.cli import main
from namma.scene import update_scene


def test_set_mobile_splat_keeps_the_desktop_splat(tmp_path):
    p = tmp_path / "scene.json"
    update_scene(p, splat={"url": "splat.spz", "matrix": [1.0] * 16})
    assert main(["set-mobile-splat", "--scene", str(p), "--url", "splat-mobile.spz"]) == 0
    assert json.loads(p.read_text())["splat"] == {"url": "splat.spz", "matrix": [1.0] * 16,
                                                  "mobileUrl": "splat-mobile.spz"}
