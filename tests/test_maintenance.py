from robotrack.analytics import FEATURES
from robotrack.maintenance import action, add_votes, cause, severity, work_order_id
from robotrack.maintenance_consumer import apply
from scripts.evaluate import load_model


def alert(sample, transition="update", probabilities=None, fault="bearing_wear", score=3.0):
    return {"alert_id": "a1", "transition": transition, "robot_id": "ROBOT-03", "joint_id": "J2",
            "run_id": "r1", "sample_index": sample, "timestamp": f"t{sample}", "anomaly_score": score,
            "vibration_alarm": score >= 8, "ml_smoothed": 0.9, "temperature_excess": 1.0,
            "probabilities": probabilities or {"none": 0.1, "bearing_wear": 0.8, "overload": 0.1},
            "simulated_fault": fault}


def test_work_order_follows_the_alert_and_ignores_redelivery():
    order = apply(None, alert(10, "opened"))
    assert order["status"] == "open" and order["cause"] == "bearing_wear" and order["updates"] == 1
    order = apply(order, alert(11, score=15))
    assert order["severity"] == "High" and order["peak_score"] == 15 and order["by_vibration_model"]
    assert apply(order, alert(11)) is None            # same message delivered twice
    done = apply(order, alert(12, "cleared"))
    assert done["status"] == "resolved" and done["closed_at"] == "t12" and done["simulated_fault"] == "bearing_wear"


def test_cause_is_the_fault_class_with_most_probability():
    votes = add_votes({}, {"none": 0.5, "bearing_wear": 0.3, "overload": 0.2})
    votes = add_votes(votes, {"none": 0.1, "bearing_wear": 0.1, "overload": 0.8})
    assert cause(votes)[0] == "overload" and abs(cause(votes)[1] - 1.0 / 1.4) < 1e-9
    assert cause({}) == (None, None)


def test_severity_and_action_text():
    assert severity(15, 0) == "High" and severity(9, 0) == "Medium" and severity(2, 1) == "Low"
    assert severity(0, 12) == "High"
    assert action("lubrication_loss", "Medium", "J4").startswith("At the next planned stop: check grease")
    assert action(None, "High", "J1").startswith("Stop at the next safe point. Inspect J1")


def test_work_order_ids_are_stable():
    assert work_order_id("r", "ROBOT-01", "J1", 5) == work_order_id("r", "ROBOT-01", "J1", 5)
    assert work_order_id("r", "ROBOT-01", "J1", 5) != work_order_id("r", "ROBOT-01", "J1", 6)


def test_saved_classifier_matches_the_feature_list():
    model = load_model()
    assert model is not None and tuple(model["features"]) == FEATURES
    assert set(model["model"].classes_) == {"none", "bearing_wear", "lubrication_loss", "gear_backlash", "overload"}
