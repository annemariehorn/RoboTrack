from collections import deque
from math import sqrt

import pytest

from robotrack.analytics import derive, sequential_vibration, ModelState
from scripts.evaluate import evaluate


def event(vibration=1.0, temperature=40.0, torque=20.0, fault="none"):
    return dict(vibration_mm_s=vibration, motor_temperature_c=temperature,
                torque_nm=torque, velocity_deg_s=0.0, simulated_fault=fault)


def test_rolling_metrics():
    first = derive(event(), [])
    second = derive(event(3, 60, 10), [first])
    assert second["rolling_temperature_c"] == 50
    assert second["rolling_torque_nm"] == 15
    assert second["rolling_vibration_rms"] == pytest.approx(sqrt(5))
    assert second["window_count"] == 2


def test_window_is_bounded():
    history = deque(maxlen=50)
    for _ in range(50):
        history.appendleft(derive(event(), list(history)))
    assert history[0]["window_count"] == 20


def test_model_warms_up_and_detects_sustained_deviation():
    history = []
    for _ in range(30):
        history.insert(0, derive(event(), history))
    assert not history[0]["anomaly"]
    for _ in range(4):
        history.insert(0, derive(event(2), history))
    assert history[0]["anomaly"]
    assert history[0]["expected_vibration"] == pytest.approx(1)


def test_fault_label_not_used_as_predictor():
    previous = ModelState(0.9, 0.0, 30)
    assert sequential_vibration(event(fault="none"), previous) == sequential_vibration(
        event(fault="bearing_degradation"), previous
    )


def test_held_out_simulation():
    result = evaluate(seeds=(908,), duration=360)
    assert result["fault_episodes"] == result["detected_episodes"] == 2
    assert result["recall"] > .8
    assert result["false_positive_rate"] < .03
