"""Is the live site up, and is data still flowing? Run from outside the server by .github/workflows/uptime.yml.

    python -m scripts.uptime_check [--url https://robotrack.annemariehorn.com]

Checks that the API answers, that the dashboard's server answers, and that the newest reading is less than
MAX_AGE_SECONDS old. A deploy restarts services for under a minute, so a failure is retried ATTEMPTS times,
WAIT_SECONDS apart, before it counts. Prints one line per problem and exits 1 if there are any.
"""
import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone

DEFAULT_URL = "https://robotrack.annemariehorn.com"
MAX_AGE_SECONDS = 180
ATTEMPTS = 4
WAIT_SECONDS = 20


def fetch(url, timeout=15):
    request = urllib.request.Request(url, headers={"User-Agent": "robotrack-uptime-check"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read().decode(errors="replace")


def problems(base, get=fetch, now=None):
    """Everything wrong with the site right now, as short sentences (empty when all is well)."""
    found = []
    try:
        status, body = get(f"{base}/api/health")
        health = json.loads(body)
        latest = health.get("latest_reading")
        # "stale" is reported after 15 s; a deploy pauses readings for about 40 s, so judge by age here.
        if status != 200 or health.get("status") not in ("ok", "stale") or not latest:
            found.append(f"API health is {health.get('status')!r} (HTTP {status})")
        else:
            age = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(latest.replace("Z", "+00:00")))
            if age.total_seconds() > MAX_AGE_SECONDS:
                found.append(f"no new readings for {age.total_seconds() / 60:.0f} minutes (newest {latest})")
    except Exception as error:
        found.append(f"API unreachable: {type(error).__name__}: {error}"[:300])
    try:
        status, body = get(f"{base}/_stcore/health")
        if status != 200 or body.strip() != "ok":
            found.append(f"dashboard health returned HTTP {status}: {body[:80]!r}")
    except Exception as error:
        found.append(f"dashboard unreachable: {type(error).__name__}: {error}"[:300])
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=DEFAULT_URL)
    base = parser.parse_args().url.rstrip("/")
    for attempt in range(1, ATTEMPTS + 1):
        found = problems(base)
        if not found:
            print(f"{base} is up and data is flowing")
            return 0
        print(f"attempt {attempt}: " + "; ".join(found), file=sys.stderr)
        if attempt < ATTEMPTS:
            time.sleep(WAIT_SECONDS)
    print("\n".join(found))
    return 1


if __name__ == "__main__":
    sys.exit(main())
