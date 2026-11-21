import numpy as np

from namma.colmap_io import read_images_txt, read_points3d_txt

# images.txt: "IMAGE_ID QW QX QY QZ TX TY TZ CAMERA_ID NAME", then a points line that MAY BE EMPTY
IMAGES = """# comment
# comment
1 1 0 0 0 0 0 0 1 b.jpg

2 1 0 0 0 1 2 3 1 a.jpg
100.0 200.0 -1
"""


def test_identity_pose_vectors(tmp_path):
    p = tmp_path / "images.txt"
    p.write_text(IMAGES)
    poses = read_images_txt(p)
    assert [x.name for x in poses] == ["a.jpg", "b.jpg"]
    b = poses[1]
    np.testing.assert_allclose(b.center, [0, 0, 0])
    np.testing.assert_allclose(b.up, [0, -1, 0])  # camera +y is image-down
    np.testing.assert_allclose(b.forward, [0, 0, 1])


def test_center_is_minus_rt_t(tmp_path):
    p = tmp_path / "images.txt"
    p.write_text(IMAGES)
    np.testing.assert_allclose(read_images_txt(p)[0].center, [-1, -2, -3])


def test_points3d(tmp_path):
    p = tmp_path / "points3D.txt"
    p.write_text("# c\n1 0.5 1.5 2.5 255 0 0 0.1 1 0\n2 1 2 3 0 0 0 0.2\n")
    np.testing.assert_allclose(read_points3d_txt(p), [[0.5, 1.5, 2.5], [1, 2, 3]])
