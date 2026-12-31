"""Live robot arm view and joint list: a TypeScript Streamlit component (source in frontend/src).

The built files in frontend/dist are committed, so the Docker image needs no Node.js.
Rebuild after editing the TypeScript: cd dashboard/robot_view/frontend && npm install && npm run build
"""
from pathlib import Path

import streamlit.components.v1 as components

_component = components.declare_component(
    "robot_view", path=str(Path(__file__).resolve().parent / "frontend" / "dist"))


def robot_view(robot, task, joints, selected, threshold, key=None):
    """Draw one robot's arm and joint list. Returns {"joint": id, "n": click time} after a joint is clicked.

    joints: list of dicts with id, name, position, temp, torque, score and status
    (normal, watch, alert, calibrating or offline).
    """
    return _component(robot=robot, task=task, joints=joints, selected=selected, threshold=threshold,
                      key=key, default=None)
