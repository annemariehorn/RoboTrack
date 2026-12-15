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
    return deleted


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
        ensure(db)
        log.info("Retention %s", f"{days:g} days" if days > 0 else "disabled")
        while running:
            if days > 0:
                deleted = prune(db, days)
                if any(deleted.values()):
                    log.info("Pruned %s", deleted)
            for _ in range(int(every)):
                if not running:
                    break
                time.sleep(1)


if __name__ == "__main__":
    main()
