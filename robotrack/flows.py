"""Nightly Prefect flow: model health and data quality for the previous UTC day.

`python -m robotrack.flows` (the `flows` service) first catches up on any day in the last week that has no
report, for example after downtime, then serves the flow on a nightly schedule. The Prefect server keeps
every run's state, retries and logs; results go to PostgreSQL for the dashboard (see robotrack/health.py).
"""
import os
from datetime import datetime, timezone

from prefect import flow, get_run_logger, task

from robotrack import health
from robotrack.config import connect_db
from robotrack.schema import ensure as ensure_schema

SCHEDULE = os.getenv("NIGHTLY_CRON", "30 0 * * *")   # 00:30 UTC, once the previous day is complete


@task(retries=2, retry_delay_seconds=60)
def model_health(day):
    with connect_db() as db:
        rows = health.model_health(db, day)
    total = rows[-1]
    get_run_logger().info("%s: %d faults, %d caught, %d with the right cause, %d false work orders",
                          day, total["faults"], total["caught"], total["cause_correct"], total["false_work_orders"])
    return total


@task(retries=2, retry_delay_seconds=60)
def data_quality(day, measure_lag):
    with connect_db() as db:
        checks = health.quality_checks(db, *health.day_bounds(day))
        if measure_lag:   # lag is a now-measurement, so only meaningful for the latest day
            checks.append(health.lag_check(health.consumer_lag()))
        health.save_quality(db, day, checks)
    log = get_run_logger()
    for name, status, _, detail in checks:
        (log.warning if status != "pass" else log.info)("%s %s: %s", name, status.upper(), detail)
    return {name: status for name, status, *_ in checks}


@flow(name="robotrack-nightly")
def nightly(day: str | None = None):
    """Score one UTC day (default: yesterday). Fails, after saving every result, if a data check fails."""
    target = health.parse_day(day) if day else health.yesterday()
    with connect_db() as db:
        ensure_schema(db)
    summary = model_health(target)
    checks = data_quality(target, measure_lag=target == health.yesterday())
    failed = [name for name, status in checks.items() if status == "fail"]
    if failed:
        raise RuntimeError(f"data checks failed for {target}: {', '.join(failed)}")
    return {"day": str(target), "model_health": summary, "data_quality": checks}


@flow(name="robotrack-catch-up")
def catch_up():
    """Report any completed day of the last week that has none yet."""
    with connect_db() as db:
        ensure_schema(db)
        days = health.days_to_report(db, datetime.now(timezone.utc).date())
    for day in days:
        try:
            nightly(day.isoformat())
        except Exception as exc:   # one bad day must not stop the schedule from starting
            get_run_logger().warning("catch-up for %s failed: %s", day, exc)
    return [str(d) for d in days]


def main():
    catch_up()
    nightly.serve(name="nightly", cron=SCHEDULE)


if __name__ == "__main__":
    main()
