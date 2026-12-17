"""Independent Kafka subscriber; persists derived metrics, model state and fault diagnosis.

When a joint's alert opens, continues or clears, it also publishes an alert event to the
robot-alerts topic, which the maintenance consumer turns into work orders.
"""
import json
import logging
from pathlib import Path

from robotrack.analytics import WINDOW, derive, diagnose, predict
from robotrack.config import ALERTS_TOPIC, ANALYTICS_GROUP
from robotrack.maintenance import work_order_id

IDENTITY = ("event_id", "timestamp", "robot_id", "joint_id", "run_id", "sample_index", "simulated_fault")
STORED = (
    "rolling_temperature_c", "rolling_torque_nm", "rolling_vibration_rms", "temperature_c", "torque_nm",
    "vibration_mm_s", "velocity_deg_s", "window_count", "expected_vibration", "residual", "anomaly_score",
    "anomaly", "baseline", "model_count", "torque_baseline", "temperature_baseline", "ml_label",
    "ml_confidence", "ml_fault_probability", "ml_smoothed", "alert_active", "normal_streak",
    "alert_opened_sample",
)
HISTORY = """SELECT temperature_c, torque_nm, vibration_mm_s, velocity_deg_s, residual, baseline,
                    anomaly_score, model_count, torque_baseline, temperature_baseline, ml_smoothed,
                    alert_active, normal_streak, alert_opened_sample
             FROM robot_analytics
             WHERE run_id = %s AND robot_id = %s AND joint_id = %s AND sample_index < %s
             ORDER BY sample_index DESC LIMIT %s"""
MODEL_PATH = Path(__file__).resolve().parent / "models" / "fault_classifier.joblib"
log = logging.getLogger("analytics")


def load_model(path=MODEL_PATH):
    try:
        import joblib
        return joblib.load(path)
    except Exception:  # keep streaming with the vibration model alone
        log.exception("Fault classifier unavailable; continuing without it")
        return None


def alert_message(event, result, probabilities, transition):
    return {
        "alert_id": work_order_id(event["run_id"], event["robot_id"], event["joint_id"],
                                  result["alert_opened_sample"]),
        "transition": transition, "event_id": event["event_id"], "timestamp": event["timestamp"],
        "robot_id": event["robot_id"], "joint_id": event["joint_id"], "run_id": event["run_id"],
        "sample_index": event["sample_index"], "anomaly_score": result["anomaly_score"],
        "vibration_alarm": result["anomaly"], "ml_smoothed": result["ml_smoothed"],
        "probabilities": probabilities, "temperature_excess": result["features"]["temperature_excess"],
        # Ground truth from the simulator, kept only to show whether the diagnosis was right.
        "simulated_fault": event["simulated_fault"],
    }


def process(db, event, model=None, publish=None):
    # No FK to raw table: independent consumers can finish in either order.
    if db.execute("SELECT 1 FROM robot_analytics WHERE event_id = %s", (event["event_id"],)).fetchone():
        return
    history = db.execute(HISTORY, (event["run_id"], event["robot_id"], event["joint_id"],
                                   event["sample_index"], WINDOW - 1)).fetchall()
    result = derive(event, history)
    probabilities = predict(model, [result["features"]])[0] if model else None
    ml, transition = diagnose(result, probabilities, history[0] if history else None, event["sample_index"])
    result.update(ml)
    row = {name: event[name] for name in IDENTITY} | {name: result[name] for name in STORED}
    db.execute(
        f"INSERT INTO robot_analytics ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) "
        "ON CONFLICT (event_id) DO NOTHING",
        tuple(row.values()),
    )
    if transition and publish:
        publish(alert_message(event, result, probabilities, transition))


def main():
    from confluent_kafka import Producer
    from robotrack.config import BOOTSTRAP, connect_db
    from robotrack.consumer import consume
    from robotrack.schema import ensure

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with connect_db() as db:
        ensure(db)
    model = load_model()
    if model:
        log.info("Fault classifier loaded (%s, trained %s)", model["trained_on"], model["trained"])
    producer = Producer({"bootstrap.servers": BOOTSTRAP, "enable.idempotence": True, "acks": "all"})

    def publish(message):
        # Delivered before the telemetry offset is committed, so no alert is lost on a crash.
        producer.produce(ALERTS_TOPIC, key=message["robot_id"], value=json.dumps(message))
        if producer.flush(10):
            raise RuntimeError("Alert could not be delivered to Kafka")

    consume(ANALYTICS_GROUP, lambda db, event: process(db, event, model, publish))


if __name__ == "__main__":
    main()
