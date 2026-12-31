"""Read-only queries behind the public API. Each function takes an open connection and returns plain data.

The dashboard never queries PostgreSQL itself; it asks the API, which calls these functions.
"""


def _rows(db, sql, params=()):
    return db.execute(sql, params).fetchall()


def _one(db, sql, params=()):
    return db.execute(sql, params).fetchone()


def _stored_readings(db):
    """Raw readings kept (the last 14 days): the running count kept by the storage and retention services,
    one row and instant at any table size. Before it has been seeded, count directly."""
    has_count = _one(db, """SELECT 1 FROM information_schema.columns
                           WHERE table_name = 'pipeline_totals' AND column_name = 'stored_telemetry'""")
    if has_count:
        row = _one(db, "SELECT stored_telemetry AS n FROM pipeline_totals")
        if row and row["n"] is not None:
            return int(row["n"])
    return int(_one(db, "SELECT count(*) AS n FROM robot_telemetry")["n"])


def fleet(db):
    """Latest reading and model state of every joint, plus fleet totals. Only the newest seconds are scanned."""
    latest = _one(db, """SELECT (SELECT max(timestamp) FROM robot_telemetry) AS reading,
                                (SELECT max(timestamp) FROM robot_analytics) AS result""")
    readings = _rows(db, """
        SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, timestamp,
            motor_temperature_c, torque_nm, power_w, vibration_mm_s
        FROM robot_telemetry
        WHERE timestamp >= %s::timestamptz - interval '30 seconds'
        ORDER BY robot_id, joint_id, timestamp DESC""", (latest["reading"],))
    earlier = _rows(db, """
        SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, motor_temperature_c, power_w
        FROM robot_telemetry
        WHERE timestamp BETWEEN %s::timestamptz - interval '5 minutes 30 seconds'
                            AND %s::timestamptz - interval '5 minutes'
        ORDER BY robot_id, joint_id, timestamp DESC""", (latest["reading"], latest["reading"]))
    last_minute = _one(db, "SELECT count(*) AS n FROM robot_telemetry "
                           "WHERE timestamp > %s::timestamptz - interval '1 minute'", (latest["reading"],))["n"]
    states = _rows(db, """
        SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, timestamp,
            anomaly, anomaly_score, model_count, alert_active, ml_smoothed
        FROM robot_analytics
        WHERE timestamp >= %s::timestamptz - interval '30 seconds'
        ORDER BY robot_id, joint_id, timestamp DESC""", (latest["result"],))
    open_orders = _rows(db, "SELECT robot_id, count(*) AS open FROM work_orders WHERE status = 'open' "
                            "GROUP BY robot_id ORDER BY robot_id")
    return {"latest_reading": latest["reading"], "latest_result": latest["result"],
            "stored_readings": _stored_readings(db), "readings_last_minute": last_minute,
            "readings": readings, "five_minutes_earlier": earlier, "model_states": states,
            "open_work_orders": open_orders, "history": _fleet_history(db, latest["reading"])}


def _fleet_history(db, latest):
    """The fleet minute by minute over the last 30 minutes of data: mean motor temperature, total power (each
    joint's mean power that minute, summed) and how many joints had an alert open. Oldest minute first."""
    return _rows(db, """
        WITH joint_minutes AS (
            SELECT date_trunc('minute', timestamp) AS minute, robot_id, joint_id,
                   avg(motor_temperature_c) AS temperature, avg(power_w) AS power
            FROM robot_telemetry
            WHERE timestamp > %(latest)s::timestamptz - interval '30 minutes'
            GROUP BY 1, 2, 3),
        fleet_minutes AS (
            SELECT minute, avg(temperature) AS mean_temperature_c, sum(power) AS power_w
            FROM joint_minutes GROUP BY minute),
        alerts AS (
            SELECT date_trunc('minute', timestamp) AS minute,
                   count(DISTINCT robot_id || '/' || joint_id) FILTER (WHERE alert_active) AS joints_alerting
            FROM robot_analytics
            WHERE timestamp > %(latest)s::timestamptz - interval '30 minutes'
            GROUP BY 1)
        SELECT f.minute, f.mean_temperature_c, f.power_w, coalesce(a.joints_alerting, 0) AS joints_alerting
        FROM fleet_minutes f LEFT JOIN alerts a USING (minute)
        ORDER BY f.minute""", {"latest": latest})


def robot(db, robot_id, joint_id, minutes):
    """One joint's readings and model results over the last `minutes`, plus every joint's latest state."""
    window = (robot_id, minutes)
    joints = _rows(db, """
        WITH recent AS (
            SELECT * FROM robot_telemetry
            WHERE robot_id = %s AND timestamp >= now() - (%s * interval '1 minute'))
        SELECT l.joint_id, l.timestamp, l.position_deg, l.motor_temperature_c, l.vibration_mm_s, m.mean_torque_nm
        FROM (SELECT DISTINCT ON (joint_id) * FROM recent ORDER BY joint_id, timestamp DESC) l
        JOIN (SELECT joint_id, avg(torque_nm) AS mean_torque_nm FROM recent GROUP BY joint_id) m USING (joint_id)
        ORDER BY l.joint_id""", window)
    readings = _rows(db, """
        SELECT timestamp, position_deg, velocity_deg_s, torque_nm, motor_temperature_c, vibration_mm_s, power_w,
               simulated_fault
        FROM robot_telemetry
        WHERE robot_id = %s AND joint_id = %s AND timestamp >= now() - (%s * interval '1 minute')
        ORDER BY timestamp DESC LIMIT 1000""", (robot_id, joint_id, minutes))
    results = _rows(db, """
        SELECT timestamp, rolling_temperature_c, rolling_torque_nm, rolling_vibration_rms, vibration_mm_s,
               expected_vibration, anomaly_score, anomaly, simulated_fault, model_count, ml_label, ml_confidence,
               ml_fault_probability, ml_smoothed, alert_active
        FROM robot_analytics
        WHERE robot_id = %s AND joint_id = %s AND timestamp >= now() - (%s * interval '1 minute')
        ORDER BY timestamp DESC LIMIT 1000""", (robot_id, joint_id, minutes))
    states = _rows(db, """
        SELECT DISTINCT ON (joint_id) joint_id, anomaly, anomaly_score, model_count, alert_active,
               ml_label, ml_confidence, ml_smoothed
        FROM robot_analytics
        WHERE robot_id = %s AND timestamp >= now() - interval '30 seconds'
        ORDER BY joint_id, timestamp DESC""", (robot_id,))
    return {"robot_id": robot_id, "joint_id": joint_id, "minutes": minutes, "joints": joints,
            "readings": readings[::-1], "results": results[::-1], "joint_states": states}


def work_orders(db):
    """The 30 newest work orders and the last 7 days' totals."""
    latest = _rows(db, """
        SELECT number, robot_id, joint_id, opened_at, closed_at, last_update_at, status, cause, confidence,
               severity, recommended_action, simulated_fault, by_vibration_model, by_classifier
        FROM work_orders ORDER BY opened_at DESC LIMIT 30""")
    stats = _one(db, """
        SELECT count(*) FILTER (WHERE status = 'open') AS open,
               count(*) FILTER (WHERE opened_at > now() - interval '24 hours') AS opened_last_24h,
               count(*) FILTER (WHERE status <> 'open' AND simulated_fault <> 'none') AS judged_7d,
               count(*) FILTER (WHERE status <> 'open' AND simulated_fault <> 'none'
                                AND cause = simulated_fault) AS correct_7d,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM closed_at - opened_at))
                   FILTER (WHERE status = 'resolved') AS median_seconds_open_7d
        FROM work_orders WHERE opened_at > now() - interval '7 days'""")
    causes = _rows(db, """
        SELECT coalesce(cause, 'unknown') AS cause, count(*) AS work_orders FROM work_orders
        WHERE opened_at > now() - interval '7 days' GROUP BY 1 ORDER BY 2""")
    hours_ago = _rows(db, """
        SELECT floor(extract(epoch FROM now() - opened_at) / 3600)::int AS hours_ago, count(*) AS n
        FROM work_orders WHERE opened_at > now() - interval '24 hours' GROUP BY 1""")
    per_hour = [0] * 24
    for row in hours_ago:
        if 0 <= row["hours_ago"] < 24:
            per_hour[23 - row["hours_ago"]] = row["n"]
    return {**stats, "causes_7d": causes, "latest": latest, "opened_per_hour_24h": per_hour}


def nightly_checks(db):
    """The nightly flow's last 7 reports: the live system scored against the simulator's labels."""
    days = _rows(db, """
        SELECT day, faults, caught, cause_correct, median_seconds_to_work_order, false_work_orders
        FROM model_health_daily WHERE fault = 'all' ORDER BY day DESC LIMIT 7""")
    checks = _rows(db, """
        SELECT day, check_name, status, value, detail FROM data_quality_daily
        WHERE day >= current_date - 8 ORDER BY day DESC, check_name""")
    return {"days": days, "checks": checks}


def pipeline(db):
    """Throughput over the last minute of data, and how long a reading takes to reach each table."""
    latest = _one(db, "SELECT max(timestamp) AS t FROM robot_telemetry")["t"]
    dead = _one(db, "SELECT count(*) AS n FROM dead_letters WHERE failed_at > now() - interval '24 hours'")["n"]
    if latest is None:
        return {"latest_reading": None, "events_per_second": 0.0, "seconds_to_raw_table": None,
                "seconds_to_derived_table": None, "dead_letters_24h": dead}
    raw = _one(db, """SELECT count(*) AS n, avg(extract(epoch FROM ingested_at - timestamp)) AS delay
                      FROM robot_telemetry WHERE timestamp > %s::timestamptz - interval '1 minute'""", (latest,))
    derived = _one(db, """SELECT avg(extract(epoch FROM processed_at - timestamp)) AS delay
                          FROM robot_analytics WHERE timestamp > %s::timestamptz - interval '1 minute'""", (latest,))
    return {"latest_reading": latest, "events_per_second": raw["n"] / 60,
            "seconds_to_raw_table": raw["delay"], "seconds_to_derived_table": derived["delay"],
            "dead_letters_24h": dead}


def real_robot(db):
    """The real-robot replay: its newest 40 cycles and how the detector did over the last 24 hours."""
    cycles = _rows(db, """
        SELECT seq, sample, session, label, anomaly, duration_s, score, threshold, flagged, top_summary,
               top_deviation, processed_at
        FROM real_robot_cycles ORDER BY processed_at DESC, seq DESC LIMIT 40""")
    day = _one(db, """
        SELECT count(*) FILTER (WHERE anomaly) AS faults, count(*) FILTER (WHERE anomaly AND flagged) AS caught,
               count(*) FILTER (WHERE NOT anomaly) AS normal,
               count(*) FILTER (WHERE NOT anomaly AND flagged) AS false_alarms
        FROM real_robot_cycles WHERE processed_at > now() - interval '24 hours'""")
    return {**day, "cycles": cycles[::-1]}


def health(db):
    return {"latest_reading": _one(db, "SELECT max(timestamp) AS t FROM robot_telemetry")["t"]}
