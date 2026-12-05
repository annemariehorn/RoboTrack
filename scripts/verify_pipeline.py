"""Measure real persistence growth over at least five minutes (default)."""
import argparse
import json
import time
from datetime import datetime, timezone
from robotrack.config import connect_db


def snapshot():
    with connect_db() as db:
        row = db.execute("""
            SELECT (SELECT count(*) FROM robot_telemetry) AS raw_count,
                   (SELECT count(*) FROM robot_analytics) AS analytics_count,
                   (SELECT count(*) FROM robot_analytics WHERE anomaly) AS flagged_count,
                   (SELECT count(*) FROM robot_telemetry t JOIN robot_analytics a USING(event_id)) AS matched_count,
                   (SELECT max(timestamp) FROM robot_telemetry) AS latest_raw,
                   (SELECT max(timestamp) FROM robot_analytics) AS latest_analytics
        """).fetchone()
        return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=305)
    parser.add_argument("--poll", type=int, default=15)
    args = parser.parse_args()
    if args.seconds < 1 or args.poll < 1:
        parser.error("seconds and poll must be positive")

    deadline = time.monotonic() + 120
    while True:
        try:
            start = snapshot()
            if start["raw_count"] and start["analytics_count"]:
                break
        except Exception:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("Pipeline never became ready")
        time.sleep(2)

    begin = time.monotonic()
    prior = start
    print(json.dumps({"elapsed_s": 0, **start}, default=str), flush=True)
    while time.monotonic() - begin < args.seconds:
        time.sleep(min(args.poll, max(0, args.seconds - (time.monotonic() - begin))))
        current = snapshot()
        assert current["raw_count"] > prior["raw_count"], "Raw stream stopped growing"
        assert current["analytics_count"] > prior["analytics_count"], "Derived stream stopped growing"
        assert current["matched_count"] > prior["matched_count"], "Both consumers must process matching IDs"
        for key in ("latest_raw", "latest_analytics"):
            age = (datetime.now(timezone.utc) - current[key]).total_seconds()
            assert age < 15, f"Stale stream: {key}"
        print(json.dumps({"elapsed_s": round(time.monotonic() - begin, 2), **current}, default=str), flush=True)
        prior = current
    print(json.dumps({"status": "PASS", "elapsed_s": round(time.monotonic() - begin, 2),
                      "raw_growth": prior["raw_count"] - start["raw_count"],
                      "analytics_growth": prior["analytics_count"] - start["analytics_count"]}), flush=True)


if __name__ == "__main__":
    main()
