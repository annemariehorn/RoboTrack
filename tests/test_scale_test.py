"""The scale test's parsing of Kafka and Docker output, and the simulator's larger fleets."""
import json

from robotrack.generator import JOINTS, ROBOTS, Simulator
from scripts import scale_test


def test_default_fleet_is_the_four_named_robots():
    batch = list(Simulator(706).batch())
    assert [e.robot_id for e in batch[::len(JOINTS)]] == list(ROBOTS)


def test_larger_fleet_has_unique_robots_and_reuses_the_tasks():
    batch = list(Simulator(706, robots=50).batch())
    assert len(batch) == 300 and len({(e.robot_id, e.joint_id) for e in batch}) == 300
    assert batch[-1].robot_id == "ROBOT-50" and batch[-1].task_type in ROBOTS.values()


def test_produced_sums_partition_end_offsets(monkeypatch):
    monkeypatch.setattr(scale_test, "kafka", lambda *a: "robot-telemetry:0:100\nrobot-telemetry:1:250\n"
                                                        "robot-telemetry:2:0\nrobot-telemetry:3:50\n")
    assert scale_test.produced() == 400


def test_consumed_sums_offsets_and_lag(monkeypatch):
    out = """
GROUP                  TOPIC           PARTITION  CURRENT-OFFSET  LOG-END-OFFSET  LAG   CONSUMER-ID  HOST  CLIENT-ID
robotrack-analytics-v1 robot-telemetry 0          90              100             10    c-1          /1    rdkafka
robotrack-analytics-v1 robot-telemetry 1          200             250             50    c-1          /1    rdkafka
robotrack-analytics-v1 robot-telemetry 2          -               0               -     -            -     -
"""
    monkeypatch.setattr(scale_test, "kafka", lambda *a: out)
    assert scale_test.consumed("robotrack-analytics-v1") == (290, 60)


def test_stats_adds_up_scaled_instances(monkeypatch):
    rows = [{"Name": "robotrack-analytics-1", "CPUPerc": "40.5%", "MemUsage": "100MiB / 768MiB"},
            {"Name": "robotrack-analytics-2", "CPUPerc": "39.5%", "MemUsage": "0.1GiB / 768MiB"},
            {"Name": "robotrack-kafka-1", "CPUPerc": "12%", "MemUsage": "512MiB / 1GiB"},
            {"Name": "robotrack-dashboard-1", "CPUPerc": "1%", "MemUsage": "60MiB / 1GiB"},
            {"Name": "robotrack-producer-1", "CPUPerc": "0.00%", "MemUsage": "0B / 0B"}]
    monkeypatch.setattr(scale_test, "sh", lambda *a, **k: "\n".join(json.dumps(r) for r in rows))
    s = scale_test.stats()
    assert s["analytics"]["cpu"] == 80.0 and round(s["analytics"]["mem"], 1) == 202.4
    assert "dashboard" not in s and s["kafka"]["mem"] == 512 and s["producer"]["mem"] == 0
