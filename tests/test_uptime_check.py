"""The uptime check reports the site down, stalled or fine."""
import json
from datetime import datetime, timedelta, timezone
from urllib.error import URLError

from scripts.uptime_check import MAX_AGE_SECONDS, problems

NOW = datetime(2026, 12, 22, 19, 0, tzinfo=timezone.utc)


def site(health=None, dashboard=(200, "ok"), age=5):
    health = health or (200, json.dumps({"status": "ok", "latest_reading":
                                         (NOW - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")}))

    def get(url):
        answer = health if url.endswith("/api/health") else dashboard
        if isinstance(answer, Exception):
            raise answer
        return answer
    return get


def test_up_and_flowing():
    assert problems("https://x", site(), NOW) == []


def test_data_stopped():
    [problem] = problems("https://x", site(age=MAX_AGE_SECONDS + 600), NOW)
    assert problem.startswith("no new readings for 13 minutes")


def test_api_waiting_or_unreachable():
    assert problems("https://x", site(health=(200, '{"status": "waiting", "latest_reading": null}')), NOW) == [
        "API health is 'waiting' (HTTP 200)"]
    [problem] = problems("https://x", site(health=URLError("timed out")), NOW)
    assert problem.startswith("API unreachable: URLError")


def test_dashboard_down():
    [problem] = problems("https://x", site(dashboard=URLError("502 Bad Gateway")), NOW)
    assert problem.startswith("dashboard unreachable")


def test_everything_down_lists_both():
    assert len(problems("https://x", site(health=URLError("refused"), dashboard=URLError("refused")), NOW)) == 2


def test_stale_status_alone_is_not_an_outage():
    """The API says "stale" after 15 s; a deploy's short pause shouldn't page anyone."""
    latest = (NOW - timedelta(seconds=45)).isoformat()
    health = (200, json.dumps({"status": "stale", "latest_reading": latest}))
    assert problems("https://x", site(health=health), NOW) == []
