"""Keep the database bounded on a long-running deployment.

Deletes raw and derived rows older than RETENTION_DAYS (default 14) in small
batches and records them in pipeline_totals: the running count of stored raw
rows goes down, the all-time pruned totals go up. RETENTION_DAYS=0 disables pruning.
The analytics consumer only needs the newest 19 samples per joint, so pruning
old rows never affects stream processing.
"""
import logging
import os
import signal
import time

from robotrack.config import connect_db
from robotrack.schema import ensure as ensure_schema
from robotrack.totals import ensure

BATCH = 5000
# table: SQL that records n pruned rows in pipeline_totals
TABLES = {
    "robot_telemetry": "pruned_telemetry = pruned_telemetry + %(n)s, stored_telemetry = stored_telemetry - %(n)s",
    "robot_analytics": "pruned_analytics = pruned_analytics + %(n)s",
}


def prune(db, days, batch=BATCH):
    """Delete rows older than `days` (may be fractional); return {table: rows deleted}."""
    days = float(days)
    deleted = {}
    for table, record in TABLES.items():
        total = 0
        while True:
            with db.transaction():
                n = db.execute(
                    f"""WITH gone AS (
                            DELETE FROM {table} WHERE event_id IN (
                                SELECT event_id FROM {table}
                                WHERE timestamp < now() - %s * interval '1 day'
                                LIMIT %s)
                            RETURNING 1)
                        SELECT count(*) AS n FROM gone""",
                    (days, batch),
                ).fetchone()["n"]
                if n:
                    db.execute(f"UPDATE pipeline_totals SET {record}, last_pruned_at = now()", {"n": n})
            total += n
            if n < batch:
                break
        deleted[table] = total
    with db.transaction():
        deleted["work_orders"] = db.execute(
            "DELETE FROM work_orders WHERE opened_at < now() - %s * interval '1 day'", (days,)).rowcount
    with db.transaction():
        deleted["real_robot_cycles"] = db.execute(
            "DELETE FROM real_robot_cycles WHERE processed_at < now() - %s * interval '1 day'", (days,)).rowcount
    with db.transaction():
        deleted["dead_letters"] = db.execute(
            "DELETE FROM dead_letters WHERE failed_at < now() - %s * interval '1 day'", (days,)).rowcount
    return deleted


# An open work order is updated with every reading (every 2 seconds) while its alert lasts. One that has gone
# 3 minutes without an update lost its alert, for example to a restart mid-alert: analytics keeps alert state
# in memory, so the alert's "cleared" event never comes. The longest stall seen without a restart is 94 s.
# If updates do resume, the next one reopens the work order.
STALE_MINUTES = 3
STALE_CHECK_SECONDS = 30


def close_stale(db, minutes=STALE_MINUTES):
    """Close work orders whose alert stopped updating, e.g. because the stream restarted mid-alert."""
    with db.transaction():
        return db.execute(
            """UPDATE work_orders SET status = 'closed', closed_at = last_update_at
               WHERE status = 'open' AND last_update_at < now() - %s * interval '1 minute'""",
            (minutes,)).rowcount


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("retention")
    days = float(os.getenv("RETENTION_DAYS", "14"))
    every = float(os.getenv("RETENTION_CHECK_SECONDS", "300"))
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with connect_db() as db:
        ensure_schema(db)
        ensure(db)
        log.info("Retention %s", f"{days:g} days" if days > 0 else "disabled")
        last_prune = None
        while running:
            if days > 0 and (last_prune is None or time.monotonic() - last_prune >= every):
                deleted = prune(db, days)
                last_prune = time.monotonic()
                if any(deleted.values()):
                    log.info("Pruned %s", deleted)
            if closed := close_stale(db):
                log.info("Closed %d stale work orders", closed)
            for _ in range(STALE_CHECK_SECONDS):
                if not running:
                    break
                time.sleep(1)


if __name__ == "__main__":
    main()
