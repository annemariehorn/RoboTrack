"""Third consumer group: turns alert events from the robot-alerts topic into work orders.

Idempotent: a work order's ID comes from the alert, and each update carries the sample index it
was produced at, so a redelivered message is recognised and skipped.
"""
import json

from robotrack.analytics import ALERT_ML_PROBABILITY
from robotrack.config import ALERTS_TOPIC, MAINTENANCE_GROUP
from robotrack.maintenance import action, add_votes, cause, severity

INSERT = """
INSERT INTO work_orders (id, robot_id, joint_id, run_id, opened_at, closed_at, status, cause, confidence,
    votes, by_vibration_model, by_classifier, peak_score, peak_temperature_excess, severity,
    recommended_action, simulated_fault, truth_votes, updates, last_sample_index, last_update_at)
VALUES (%(id)s, %(robot_id)s, %(joint_id)s, %(run_id)s, %(opened_at)s, %(closed_at)s, %(status)s, %(cause)s,
    %(confidence)s, %(votes)s, %(by_vibration_model)s, %(by_classifier)s, %(peak_score)s,
    %(peak_temperature_excess)s, %(severity)s, %(recommended_action)s, %(simulated_fault)s, %(truth_votes)s,
    %(updates)s, %(last_sample_index)s, %(last_update_at)s)
"""
UPDATE = """
UPDATE work_orders SET closed_at = %(closed_at)s, status = %(status)s, cause = %(cause)s,
    confidence = %(confidence)s, votes = %(votes)s, by_vibration_model = %(by_vibration_model)s,
    by_classifier = %(by_classifier)s, peak_score = %(peak_score)s,
    peak_temperature_excess = %(peak_temperature_excess)s, severity = %(severity)s,
    recommended_action = %(recommended_action)s, simulated_fault = %(simulated_fault)s,
    truth_votes = %(truth_votes)s, updates = %(updates)s, last_sample_index = %(last_sample_index)s,
    last_update_at = %(last_update_at)s
WHERE id = %(id)s
"""


def apply(order, alert):
    """New state of a work order (a dict, or None if it does not exist yet) after one alert event."""
    order = dict(order or {})
    if order and alert["sample_index"] <= order["last_sample_index"]:
        return None  # already applied (redelivered message)
    votes = add_votes(order.get("votes"), alert["probabilities"])
    truth = dict(order.get("truth_votes") or {})
    if alert["simulated_fault"] != "none":
        truth[alert["simulated_fault"]] = truth.get(alert["simulated_fault"], 0) + 1
    fault, confidence = cause(votes)
    peak = max(order.get("peak_score", 0.0), alert["anomaly_score"])
    heat = max(order.get("peak_temperature_excess", 0.0), alert["temperature_excess"])
    level = severity(peak, heat)
    cleared = alert["transition"] == "cleared"
    return {
        "id": alert["alert_id"], "robot_id": alert["robot_id"], "joint_id": alert["joint_id"],
        "run_id": alert["run_id"], "opened_at": order.get("opened_at", alert["timestamp"]),
        "closed_at": alert["timestamp"] if cleared else None,
        "status": "resolved" if cleared else "open",
        "cause": fault, "confidence": confidence, "votes": votes,
        "by_vibration_model": order.get("by_vibration_model", False) or alert["vibration_alarm"],
        "by_classifier": order.get("by_classifier", False) or alert["ml_smoothed"] >= ALERT_ML_PROBABILITY,
        "peak_score": peak, "peak_temperature_excess": heat, "severity": level,
        "recommended_action": action(fault, level, alert["joint_id"]),
        "simulated_fault": max(truth, key=truth.get) if truth else "none", "truth_votes": truth,
        "updates": order.get("updates", 0) + 1, "last_sample_index": alert["sample_index"],
        "last_update_at": alert["timestamp"],
    }


def handle(db, alert):
    order = db.execute("SELECT * FROM work_orders WHERE id = %s FOR UPDATE", (alert["alert_id"],)).fetchone()
    new = apply(order, alert)
    if new:
        # A plain insert for new work orders only, so numbers stay consecutive (WO-1001, WO-1002, ...).
        db.execute(UPDATE if order else INSERT,
                   new | {"votes": json.dumps(new["votes"]), "truth_votes": json.dumps(new["truth_votes"])})


if __name__ == "__main__":
    from robotrack.config import connect_db
    from robotrack.consumer import consume
    from robotrack.schema import ensure
    with connect_db() as db:
        ensure(db)
    consume(MAINTENANCE_GROUP, handle, topic=ALERTS_TOPIC)
