from collections import deque
from math import sqrt

import pytest

from robotrack.analytics import (ALERT_ML_PROBABILITY, CLEAR_AFTER, FEATURES, ML_WARMUP, THERMAL_WARMUP, ModelState,
                                 derive, diagnose, sequential_vibration)
from scripts.evaluate import evaluate


def event(vibration=1.0, temperature=40.0, torque=20.0, fault="none"):
    return dict(vibration_mm_s=vibration, motor_temperature_c=temperature, joint_id="J2",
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


def test_baseline_falls_back_after_a_fault():
    history = []
    for _ in range(30):
        history.insert(0, derive(event(2), history))
    assert history[0]["expected_vibration"] == pytest.approx(2, abs=0.01)
    for _ in range(40):  # vibration drops well below the learned level, as when a fault ends
        history.insert(0, derive(event(1), history))
    assert history[0]["expected_vibration"] == pytest.approx(1, abs=0.01)
    assert not history[0]["anomaly"]


def creep(heating, start=THERMAL_WARMUP + 10, steps=120):
    """Torque creeps up 14% while vibration stays normal, as in lubrication loss; temperature rises or not."""
    history = []
    for _ in range(start):
        history.insert(0, derive(event(), history))
    for i in range(1, steps + 1):
        history.insert(0, derive(event(torque=20 * (1 + 0.14 * i / steps), temperature=40 + heating * i), history))
    return history


def test_baselines_hold_while_the_motor_heats_up():
    held, learned = creep(heating=0.1), creep(heating=0.0)
    assert not any(h["anomaly"] for h in held)          # the vibration model never notices this fault
    assert held[0]["torque_baseline"] == pytest.approx(20, abs=0.05)
    assert held[0]["features"]["torque_ratio"] > 0.11   # close to the real 14% rise
    assert learned[0]["features"]["torque_ratio"] < 0.06  # without the heat, the baseline follows the creep
    assert held[0]["temperature_baseline"] == pytest.approx(40, abs=0.05)


def test_baselines_learn_again_once_heating_stops():
    history = creep(heating=0.1)
    for _ in range(150):   # the new level persists without further heating
        history.insert(0, derive(event(torque=22.8, temperature=52), history))
    assert history[0]["torque_baseline"] == pytest.approx(22.8, abs=0.1)


def test_warm_up_after_a_start_is_learned():
    history = []
    for i in range(THERMAL_WARMUP):   # a cold motor warming up quickly right after a start
        history.insert(0, derive(event(temperature=32 + 0.1 * i), history))
    assert history[0]["temperature_baseline"] > 33


def test_fault_label_not_used_as_predictor():
    previous = ModelState(0.9, 0.0, 30)
    assert sequential_vibration(event(fault="none"), previous) == sequential_vibration(
        event(fault="bearing_wear"), previous
    )


def test_fault_label_not_used_by_classifier_features():
    history = []
    for _ in range(30):
        history.insert(0, derive(event(), history))
    a, b = derive(event(fault="none"), history), derive(event(fault="overload"), history)
    assert a["features"] == b["features"]
    assert set(a["features"]) == set(FEATURES)


def result_row(count=200, anomaly=False):
    return {"model_count": count, "anomaly": anomaly}


def test_alert_opens_updates_and_clears():
    fault = {"none": 0.02, "bearing_wear": 0.98}
    prior, transitions = None, []
    for _ in range(12):  # the smoothed probability needs a few readings to pass the threshold
        state, t = diagnose(result_row(), fault, prior, sample_index=1)
        prior, transitions = state, transitions + [t]
    assert transitions[0] is None and "opened" in transitions and transitions[-1] == "update"
    assert prior["alert_active"] and prior["ml_smoothed"] >= ALERT_ML_PROBABILITY
    normal = {"none": 1.0, "bearing_wear": 0.0}
    for _ in range(CLEAR_AFTER):
        prior, t = diagnose(result_row(), normal, prior)
    assert t == "cleared" and not prior["alert_active"]
    assert prior["alert_opened_sample"] == 1   # the cleared message still names its work order
    prior, t = diagnose(result_row(), normal, prior)
    assert t is None and prior["alert_opened_sample"] is None


def test_vibration_alarm_opens_alert_without_classifier():
    state, t = diagnose(result_row(anomaly=True), None, None, sample_index=7)
    assert t == "opened" and state["alert_opened_sample"] == 7


def test_no_alerts_while_classifier_warms_up():
    state, t = diagnose(result_row(count=ML_WARMUP), {"none": 0.0, "overload": 1.0}, None)
    assert t is None and state["ml_label"] is None


def test_held_out_simulation():
    result = evaluate(seeds=(908,), duration=1800, late_after=900)
    later = result["later_in_run"]
    assert later["episodes"] <= result["fault_episodes"] and later["false_work_orders"] <= result["false_work_orders"]
    assert result["fault_episodes"] >= 3
    assert result["work_order_recall"] >= 0.9
    assert result["diagnosis_accuracy"] >= 0.9
    assert result["false_work_orders"] <= 1
