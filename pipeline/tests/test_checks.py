import struct

import numpy as np
import pytest

from namma.checks import ColmapError, choose_model, count_registered, frame_matches


def test_count_registered_reads_header(tmp_path):
    (tmp_path / "images.bin").write_bytes(struct.pack("<Q", 42) + b"rest")
    assert count_registered(tmp_path / "images.bin") == 42


def test_check_colmap_picks_largest(tmp_path):
    for i, n in enumerate([40, 260]):
        d = tmp_path / str(i)
        d.mkdir()
        (d / "images.bin").write_bytes(struct.pack("<Q", n))
    path, frac = choose_model(tmp_path, n_images=300)
    assert path.name == "1" and frac == pytest.approx(260 / 300)


def test_check_colmap_fails_on_split(tmp_path):
    for i, n in enumerate([150, 150]):
        d = tmp_path / str(i)
        d.mkdir()
        (d / "images.bin").write_bytes(struct.pack("<Q", n))
    with pytest.raises(ColmapError, match=r"50%.*2 models"):
        choose_model(tmp_path, n_images=300)


def test_check_colmap_fails_on_empty(tmp_path):
    with pytest.raises(ColmapError, match=r"0 models"):
        choose_model(tmp_path, n_images=300)


def test_check_frame_accepts_same_frame():
    p = np.random.default_rng(0).normal(size=(2000, 3))
    assert frame_matches(p + 0.01, p)


@pytest.mark.parametrize("f", [lambda p: p + 5.0, lambda p: p * 0.3])
def test_check_frame_rejects_moved_or_rescaled(f):
    p = np.random.default_rng(0).normal(size=(2000, 3))
    assert not frame_matches(f(p), p)


def test_check_frame_accepts_deep_background_splats():
    """Forward-glide captures: splats reach far past COLMAP's sparse points, dragging the centroid. Still the same frame."""
    rng = np.random.default_rng(1)
    p = rng.normal(size=(2000, 3))
    far = np.c_[rng.normal(0, 0.5, 600), rng.normal(0, 0.5, 600), rng.normal(4, 0.5, 600)]
    assert frame_matches(np.vstack([p + 0.01, far]), p)


def test_check_frame_accepts_drifting_mcmc_splats():
    """MCMC training leaves many splats scattered far past the scene. They inflate the spread; still the same frame."""
    rng = np.random.default_rng(2)
    p = rng.normal(size=(2000, 3))
    drift = rng.normal(0, 10, size=(5000, 3))
    assert frame_matches(np.vstack([p + 0.01, drift]), p)


def test_check_frame_rejects_inflated():
    p = np.random.default_rng(3).normal(size=(2000, 3))
    assert not frame_matches(np.vstack([p * 2.0, p * 3.0]), p)
