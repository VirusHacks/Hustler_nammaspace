import numpy as np
import pytest

from namma.ply_io import make_splats, read_splats, write_splats


def test_roundtrip_preserves_all_properties(tmp_path):
    s = make_splats(np.random.rand(10, 3), np.random.rand(10, 3))
    write_splats(tmp_path / "a.ply", s)
    r = read_splats(tmp_path / "a.ply")
    assert r.vertex.dtype.names == s.vertex.dtype.names
    for n in s.vertex.dtype.names:
        np.testing.assert_allclose(r.vertex[n], s.vertex[n], rtol=1e-6)


def test_opacity_and_scale_are_activated():
    s = make_splats(np.zeros((1, 3)), np.full((1, 3), 0.5), opacity=0.5, scale_m=0.02)
    assert s.opacity[0] == pytest.approx(0.5)
    assert s.max_scale[0] == pytest.approx(0.02)


def test_write_with_mask_keeps_selected_rows(tmp_path):
    s = make_splats(np.arange(9.0).reshape(3, 3), np.zeros((3, 3)))
    write_splats(tmp_path / "m.ply", s, mask=np.array([True, False, True]))
    assert len(read_splats(tmp_path / "m.ply")) == 2
