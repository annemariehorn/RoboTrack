"""Nightly checks on the live system: model health and data quality for one UTC day.

Model health scores the alert system the way scripts/evaluate.py does offline, but on production data:
a simulated fault counts as caught if a work order opens on that joint while the fault is active or
within CLEAR_AFTER readings after it ends; any other work order is a false work order. The simulator's
fault label is used only here, never as model input.

Data quality checks completeness, gaps, impossible values, duplicates, analytics coverage and messages
set aside as dead letters for the day, plus consumer lag at the time of the run. Results go to
model_health_daily and data_quality_daily; both are upserts, so re-running a day is safe. Prefect
orchestration lives in robotrack/flows.py.
"""
import os
from datetime import date, datetime, time, timedelta, timezone
from statistics import median

from robotrack.analytics import CLASSES, CLEAR_AFTER
from robotrack.generator import JOINTS, ROBOTS

INTERVAL = float(os.getenv("EVENT_INTERVAL_SECONDS", "2"))
GRACE = timedelta(seconds=CLEAR_AFTER * INTERVAL)   # an alert just after a fault still counts toward it
MARGIN = timedelta(minutes=10)                      # look this far around the day for faults that span midnight
FAULTS = CLASSES[1:]

# Values no reading from these robots can physically have (the simulator peaks far below them).
IMPOSSIBLE = """(torque_nm > 300 OR motor_temperature_c NOT BETWEEN 0 AND 150 OR vibration_mm_s > 50
                 OR power_w > 2000 OR abs(velocity_deg_s) > 360)"""


def day_bounds(day):
    start = datetime.combine(day, time(), tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


# ---------- model health ----------

def fault_episodes(db, start, end):
    """Continuous runs of one simulated fault on one joint, from readings between start and end."""
    return db.execute("""
        WITH faulty AS (
            SELECT run_id, robot_id, joint_id, simulated_fault, timestamp,
                   sample_index - row_number() OVER (
                       PARTITION BY run_id, robot_id, joint_id, simulated_fault ORDER BY sample_index) AS island
            FROM robot_telemetry
            WHERE timestamp >= %s AND timestamp < %s AND simulated_fault <> 'none')
        SELECT run_id, robot_id, joint_id, simulated_fault AS fault,
               min(timestamp) AS started, max(timestamp) AS ended
        FROM faulty GROUP BY run_id, robot_id, joint_id, simulated_fault, island
    """, (start, end)).fetchall()


def work_orders(db, start, end):
    return db.execute("""
        SELECT id, run_id, robot_id, joint_id, opened_at, cause FROM work_orders
        WHERE opened_at >= %s AND opened_at < %s
    """, (start, end)).fetchall()


def score(episodes, orders, start, end, grace=GRACE):
    """Per-fault results for faults that started in [start, end), and false work orders opened in it."""
    by_joint = {}
    for o in orders:
        by_joint.setdefault((o["run_id"], o["robot_id"], o["joint_id"]), []).append(o)
    matched = set()
    results = {f: {"faults": 0, "caught": 0, "cause_correct": 0, "delays": []} for f in FAULTS}
    for e in sorted(episodes, key=lambda e: e["started"]):
        hits = [o for o in by_joint.get((e["run_id"], e["robot_id"], e["joint_id"]), [])
                if e["started"] <= o["opened_at"] <= e["ended"] + grace]
        matched.update(o["id"] for o in hits)
        if not start <= e["started"] < end or e["fault"] not in results:
            continue
        r = results[e["fault"]]
        r["faults"] += 1
        if hits:
            first = min(hits, key=lambda o: o["opened_at"])
            r["caught"] += 1
            r["cause_correct"] += first["cause"] == e["fault"]
            r["delays"].append((first["opened_at"] - e["started"]).total_seconds())
    false_orders = sum(1 for o in orders if start <= o["opened_at"] < end and o["id"] not in matched)
    rows = []
    for fault, r in results.items():
        rows.append({"fault": fault, "faults": r["faults"], "caught": r["caught"], "cause_correct": r["cause_correct"],
                     "median_seconds": median(r["delays"]) if r["delays"] else None, "false_work_orders": None})
    every = [d for r in results.values() for d in r["delays"]]
    rows.append({"fault": "all", "faults": sum(r["faults"] for r in rows), "caught": sum(r["caught"] for r in rows),
                 "cause_correct": sum(r["cause_correct"] for r in rows),
                 "median_seconds": median(every) if every else None, "false_work_orders": false_orders})
    return rows


def score_window(db, start, end):
    return score(fault_episodes(db, start - MARGIN, end + MARGIN), work_orders(db, start - MARGIN, end + MARGIN),
                 start, end)


def model_health(db, day):
    rows = score_window(db, *day_bounds(day))
    with db.transaction():
        for r in rows:
            db.execute("""
                INSERT INTO model_health_daily (day, fault, faults, caught, cause_correct,
                    median_seconds_to_work_order, false_work_orders, computed_at)
                VALUES (%(day)s, %(fault)s, %(faults)s, %(caught)s, %(cause_correct)s, %(median_seconds)s,
                    %(false_work_orders)s, now())
                ON CONFLICT (day, fault) DO UPDATE SET faults = EXCLUDED.faults, caught = EXCLUDED.caught,
                    cause_correct = EXCLUDED.cause_correct,
                    median_seconds_to_work_order = EXCLUDED.median_seconds_to_work_order,
                    false_work_orders = EXCLUDED.false_work_orders, computed_at = now()
            """, r | {"day": day})
    return rows


# ---------- data quality ----------

def grade(value, pass_if, warn_if):
    return "pass" if pass_if(value) else "warn" if warn_if(value) else "fail"


def gap_detail(longest):
    """Says when and where the longest pause in readings began, and whether the simulation restarted across it
    (a deploy or a crashed producer starts a new run) or simply stalled, so a warning can be traced."""
    if not longest or not longest["gap"]:
        return "longest silence on any joint: 0 s"
    gap, began = float(longest["gap"]), longest["began"]
    text = f"longest silence on any joint: {gap:,.0f} s"
    if gap <= 10:
        return text
    cause = "the simulation restarted" if longest["restarted"] else "no restart, the stream stalled"
    pauses = longest["pauses"] or 1
    return (f"{text}, from {began:%H:%M:%S} UTC on {longest['robot_id']} {longest['joint_id']} ({cause}); "
            f"{pauses} pause{'s' if pauses != 1 else ''} over 10 s that day")


def quality_checks(db, start, end):
    """Checks on the data stored between start and end. Each: (name, status, value, detail)."""
    expected = len(ROBOTS) * len(JOINTS) * (end - start).total_seconds() / INTERVAL
    t = db.execute(f"""
        SELECT count(*) AS readings,
               count(*) FILTER (WHERE {IMPOSSIBLE}) AS impossible,
               count(*) - count(DISTINCT (run_id, robot_id, joint_id, sample_index)) AS duplicates
        FROM robot_telemetry WHERE timestamp >= %s AND timestamp < %s
    """, (start, end)).fetchone()
    analysed = db.execute("SELECT count(*) AS n FROM robot_analytics WHERE timestamp >= %s AND timestamp < %s",
                          (start, end)).fetchone()["n"]
    longest = db.execute("""
        WITH gaps AS (
            SELECT robot_id, joint_id, lag(timestamp) OVER w AS began,
                   extract(epoch FROM timestamp - lag(timestamp) OVER w) AS gap,
                   run_id <> lag(run_id) OVER w AS restarted
            FROM robot_telemetry WHERE timestamp >= %s AND timestamp < %s
            WINDOW w AS (PARTITION BY robot_id, joint_id ORDER BY timestamp))
        SELECT g.gap, g.began, g.robot_id, g.joint_id, g.restarted,
               (SELECT count(DISTINCT date_trunc('minute', began)) FROM gaps WHERE gap > 10) AS pauses
        FROM gaps g WHERE g.gap IS NOT NULL ORDER BY g.gap DESC LIMIT 1
    """, (start, end)).fetchone()
    gap = float(longest["gap"]) if longest else 0.0
    dead = db.execute("""SELECT count(*) AS n, string_agg(DISTINCT consumer_group, ', ') AS groups
                         FROM dead_letters WHERE failed_at >= %s AND failed_at < %s""", (start, end)).fetchone()
    readings = t["readings"]
    coverage = readings / expected
    analysed_share = analysed / readings if readings else 0
    return [
        ("completeness", grade(coverage, lambda v: v >= 0.99, lambda v: v >= 0.9), coverage,
         f"{readings:,} of {expected:,.0f} expected readings stored"),
        ("longest_gap", grade(gap, lambda v: v <= 10, lambda v: v <= 300), gap, gap_detail(longest)),
        ("impossible_values", grade(t["impossible"], lambda v: v == 0, lambda v: False), t["impossible"],
         f"{t['impossible']:,} readings outside physical limits"),
        ("duplicates", grade(t["duplicates"], lambda v: v == 0, lambda v: False), t["duplicates"],
         f"{t['duplicates']:,} readings stored more than once"),
        ("analytics_coverage", grade(analysed_share, lambda v: v >= 0.999, lambda v: v >= 0.99), analysed_share,
         f"{analysed:,} of {readings:,} readings analysed"),
        ("dead_letters", grade(dead["n"], lambda v: v == 0, lambda v: True), dead["n"],
         f"{dead['n']:,} messages set aside" + (f" ({dead['groups'].replace('robotrack-', '')})" if dead["n"] else "")),
    ]


def consumer_lag():
    """Messages each consumer group still has to read, right now."""
    from confluent_kafka import Consumer, TopicPartition

    from robotrack.config import (ALERTS_TOPIC, ANALYTICS_GROUP, BOOTSTRAP, MAINTENANCE_GROUP, STORAGE_GROUP,
                                  TOPIC)

    lag = {}
    for group, topic in ((STORAGE_GROUP, TOPIC), (ANALYTICS_GROUP, TOPIC), (MAINTENANCE_GROUP, ALERTS_TOPIC)):
        c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group, "enable.auto.commit": False})
        try:
            parts = c.list_topics(topic, timeout=10).topics[topic].partitions
            committed = c.committed([TopicPartition(topic, p) for p in parts], timeout=10)
            total = 0
            for tp in committed:
                low, high = c.get_watermark_offsets(tp, timeout=10)
                total += high - (tp.offset if tp.offset >= 0 else low)
            lag[group] = total
        finally:
            c.close()
    return lag


def lag_check(lag):
    worst = max(lag.values()) if lag else 0
    per_minute = len(ROBOTS) * len(JOINTS) * 60 / INTERVAL
    return ("consumer_lag", grade(worst, lambda v: v <= per_minute, lambda v: v <= 10 * per_minute), worst,
            "unread messages at run time: " + ", ".join(f"{g.removeprefix('robotrack-')} {n:,}" for g, n in lag.items()))


def save_quality(db, day, checks):
    with db.transaction():
        for name, status, value, detail in checks:
            db.execute("""
                INSERT INTO data_quality_daily (day, check_name, status, value, detail, computed_at)
                VALUES (%s, %s, %s, %s, %s, now())
                ON CONFLICT (day, check_name) DO UPDATE SET status = EXCLUDED.status, value = EXCLUDED.value,
                    detail = EXCLUDED.detail, computed_at = now()
            """, (day, name, status, float(value), detail))


def days_to_report(db, today, days=7):
    """Completed days in the last `days` that have no model-health report yet (catches up after downtime)."""
    done = {r["day"] for r in db.execute(
        "SELECT DISTINCT day FROM model_health_daily WHERE day >= %s", (today - timedelta(days=days),)).fetchall()}
    # Start after the first (partial) day that has both readings and work orders: days before the
    # maintenance consumer existed would wrongly score as faults that were never caught.
    first = db.execute("""SELECT greatest((SELECT min(timestamp) FROM robot_telemetry),
                                          (SELECT min(opened_at) FROM work_orders))::date AS d""").fetchone()["d"]
    candidates = [today - timedelta(days=n) for n in range(days, 0, -1)]
    return [d for d in candidates if d not in done and first is not None and d > first]


def yesterday():
    return datetime.now(timezone.utc).date() - timedelta(days=1)


def parse_day(value):
    return value if isinstance(value, date) else date.fromisoformat(value)
