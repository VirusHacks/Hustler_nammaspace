import numpy as np

from namma.demo import BOX_CENTRE, SPAWN, spawn_yaw


def test_demo_spawn_faces_the_box():
    yaw = spawn_yaw()
    forward = np.array([-np.sin(yaw), -np.cos(yaw)])  # viewer convention: yaw 0 looks down -z
    to_box = np.subtract(BOX_CENTRE, SPAWN)
    assert forward @ (to_box / np.linalg.norm(to_box)) > 0.999
