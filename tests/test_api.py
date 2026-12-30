"""The public API: validation, read-only methods, caching, rate limits and response shapes (no database needed)."""
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from robotrack import api

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch):
    calls = []

    @contextmanager
    def fake_connect(reader=False):
        calls.append(reader)
        yield object()

    monkeypatch.setattr(api, "connect_db", fake_connect)
    monkeypatch.setattr(api, "limiter", api.Limiter(per_minute=60, burst=3))
    api._cache.clear()
    c = TestClient(api.app)
    c.calls = calls
    return c


def fleet_data(db):
    reading = {"robot_id": "ROBOT-01", "joint_id": "J1", "timestamp": NOW, "motor_temperature_c": 40.0,
               "torque_nm": 20.0, "power_w": 60.0, "vibration_mm_s": 0.8}
    state = {"robot_id": "ROBOT-01", "joint_id": "J1", "timestamp": NOW, "anomaly": False, "anomaly_score": 0.0,
             "model_count": 100, "alert_active": False}
    return {"latest_reading": NOW, "latest_result": NOW, "stored_readings": 1000, "readings_last_minute": 720,
            "readings": [reading], "five_minutes_earlier": [], "model_states": [state],
            "open_work_orders": [{"robot_id": "ROBOT-01", "open": 1}],
            "history": [{"minute": NOW, "mean_temperature_c": 40.0, "power_w": 262.0, "joints_alerting": 1}]}


def test_bad_robot_joint_or_window_is_rejected(client):
    assert client.get("/api/robots/ROBOT-09").status_code == 422
    assert client.get("/api/robots/ROBOT-01?joint=J7").status_code == 422
    assert client.get("/api/robots/ROBOT-01?minutes=31").status_code == 422
    assert client.calls == []   # rejected before touching the database


def test_only_reads_are_allowed(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/fleet").status_code == 405


def test_connects_as_the_read_only_user_and_shares_answers(client, monkeypatch):
    runs = []
    monkeypatch.setattr(api.readmodel, "fleet", lambda db: runs.append(1) or fleet_data(db))
    first, second = client.get("/api/fleet"), client.get("/api/fleet")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(runs) == 1 and client.calls == [True]


def test_response_shape(client, monkeypatch):
    monkeypatch.setattr(api.readmodel, "fleet", fleet_data)
    body = client.get("/api/fleet").json()
    assert body["readings"][0]["timestamp"] == "2026-12-21T12:00:00Z"
    assert body["open_work_orders"] == [{"robot_id": "ROBOT-01", "open": 1}]
    assert body["history"] == [{"minute": "2026-12-21T12:00:00Z", "mean_temperature_c": 40.0, "power_w": 262.0,
                                "joints_alerting": 1}]


def test_work_orders_shape(client, monkeypatch):
    per_hour = [11] * 23 + [9]
    monkeypatch.setattr(api.readmodel, "work_orders", lambda db: {
        "open": 1, "opened_last_24h": 262, "judged_7d": 1900, "correct_7d": 1860, "median_seconds_open_7d": 166.0,
        "causes_7d": [{"cause": "gear_backlash", "work_orders": 489}], "latest": [], "opened_per_hour_24h": per_hour})
    body = client.get("/api/work-orders").json()
    assert body["opened_per_hour_24h"] == per_hour and body["causes_7d"][0]["work_orders"] == 489


def test_database_down_gives_503(client, monkeypatch, caplog):
    @contextmanager
    def broken(reader=False):
        raise OSError("connection refused")
        yield

    monkeypatch.setattr(api, "connect_db", broken)
    response = client.get("/api/pipeline")
    assert response.status_code == 503
    assert any("query failed" in r.getMessage() for r in caplog.records)   # visible in the logs
    assert "connection refused" not in response.text   # no internals leak to visitors


def test_visitors_are_rate_limited_but_the_dashboard_is_not(client, monkeypatch):
    monkeypatch.setattr(api.readmodel, "health", lambda db: {"latest_reading": NOW})
    visitor = {"X-Forwarded-For": "203.0.113.7"}
    codes = [client.get("/api/health", headers=visitor).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]
    assert client.get("/api/health", headers={"X-Forwarded-For": "198.51.100.2"}).status_code == 200
    assert all(client.get("/api/health").status_code == 200 for _ in range(10))   # internal: no header


def test_docs_list_every_endpoint(client):
    paths = set(client.get("/api/openapi.json").json()["paths"])
    assert paths == {"/api/fleet", "/api/robots/{robot_id}", "/api/work-orders", "/api/nightly-checks",
                     "/api/pipeline", "/api/real-robot", "/api/health"}
    assert client.get("/api/docs").status_code == 200


def test_real_robot_shape(client, monkeypatch):
    cycle = {"seq": 3, "sample": 617, "session": "fault run", "label": "Collision: cable", "anomaly": True,
             "duration_s": 11.2, "score": 140.0, "threshold": 92.0, "flagged": True,
             "top_summary": "J3 unexplained torque", "top_deviation": 8.1, "processed_at": NOW}
    monkeypatch.setattr(api.readmodel, "real_robot",
                        lambda db: {"faults": 10, "caught": 7, "normal": 4, "false_alarms": 0, "cycles": [cycle]})
    body = client.get("/api/real-robot").json()
    assert body["caught"] == 7 and body["cycles"][0]["label"] == "Collision: cable"


@pytest.mark.parametrize("age, status", [(3, "ok"), (90, "stale"), (None, "waiting")])
def test_health_reports_stale_data(client, monkeypatch, age, status):
    from datetime import timedelta
    latest = None if age is None else datetime.now(timezone.utc) - timedelta(seconds=age)
    monkeypatch.setattr(api.readmodel, "health", lambda db: {"latest_reading": latest})
    body = client.get("/api/health").json()
    assert body["status"] == status
    assert body["seconds_since_reading"] == (None if age is None else pytest.approx(age, abs=2))


def test_health_takes_a_longer_limit_for_uptime_monitors(client, monkeypatch):
    from datetime import timedelta
    latest = datetime.now(timezone.utc) - timedelta(seconds=90)   # a little longer than a deploy pauses the data
    monkeypatch.setattr(api.readmodel, "health", lambda db: {"latest_reading": latest})
    assert client.get("/api/health").json()["status"] == "stale"
    assert client.get("/api/health?max_age=180").json()["status"] == "ok"
    assert client.get("/api/health?max_age=60").json()["status"] == "stale"
    assert client.get("/api/health?max_age=0").status_code == 422
    assert client.get("/api/health?max_age=abc").status_code == 422
