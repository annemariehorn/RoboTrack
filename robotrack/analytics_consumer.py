"""Independent Kafka subscriber; persists derived metrics and model state."""
from robotrack.analytics import WINDOW, derive
from robotrack.config import ANALYTICS_GROUP

IDENTITY = ("event_id", "timestamp", "robot_id", "joint_id", "run_id", "sample_index", "simulated_fault")


def process(db, event):
    # No FK to raw table: independent consumers can finish in either order.
    if db.execute("SELECT 1 FROM robot_analytics WHERE event_id = %s", (event["event_id"],)).fetchone():
        return
    history = db.execute(
        """SELECT temperature_c, torque_nm, vibration_mm_s, baseline, anomaly_score, model_count
           FROM robot_analytics
           WHERE run_id = %s AND robot_id = %s AND joint_id = %s AND sample_index < %s
           ORDER BY sample_index DESC LIMIT %s""",
        (event["run_id"], event["robot_id"], event["joint_id"], event["sample_index"], WINDOW - 1),
    ).fetchall()
    result = {name: event[name] for name in IDENTITY}
    result.update(derive(event, history))
    columns = ", ".join(result)
    placeholders = ", ".join(["%s"] * len(result))
    db.execute(
        f"INSERT INTO robot_analytics ({columns}) VALUES ({placeholders}) ON CONFLICT (event_id) DO NOTHING",
        tuple(result.values()),
    )


if __name__ == "__main__":
    from robotrack.consumer import consume
    consume(ANALYTICS_GROUP, process)
