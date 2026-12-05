"""Keep the database bounded on a long-running deployment.

Deletes raw and derived rows older than RETENTION_DAYS (default 14) in small
batches, and adds the number deleted to pipeline_totals so the dashboard can
still report an all-time event count. RETENTION_DAYS=0 disables pruning.
The analytics consumer only needs the newest 19 samples per joint, so pruning
old rows never affects stream processing.
"""
import logging
import os
import signal
import time

from robotrack.config import connect_db

SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_totals (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    pruned_telemetry BIGINT NOT NULL DEFAULT 0,
    pruned_analytics BIGINT NOT NULL DEFAULT 0,
    last_pruned_at TIMESTAMPTZ
);
INSERT INTO pipeline_totals (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
"""
BATCH = 5000
TABLES = {"robot_telemetry": "pruned_telemetry", "robot_analytics": "pruned_analytics"}


def prune(db, days, batch=BATCH):
    """Delete rows older than `days` (may be fractional); return {table: rows deleted}."""
    days = float(days)
    deleted = {}
    for table, counter in TABLES.items():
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
                    db.execute(
                        f"UPDATE pipeline_totals SET {counter} = {counter} + %s, last_pruned_at = now()",
                        (n,),
                    )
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
        db.execute(SCHEMA)
        db.commit()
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
