from dataclasses import fields
from datetime import datetime
from math import isclose, radians
from uuid import UUID

import pytest

from robotrack.generator import FAULTS, FIRST_FAULT_AFTER, Simulator, Telemetry
from robotrack.storage_consumer import COLUMNS


def test_batch_has_every_robot_joint_and_valid_schema():
    batch = list(Simulator().batch())
    assert len(batch) == 24
    assert len({(e.robot_id, e.joint_id) for e in batch}) == 24
    assert len({e.event_id for e in batch}) == 24
    assert len(fields(Telemetry)) == 15
    for e in batch:
        UUID(e.event_id)
        UUID(e.run_id)
        assert datetime.fromisoformat(e.timestamp).tzinfo is not None
        assert set(e.as_dict()) == set(COLUMNS)
        assert e.torque_nm >= 0 and e.vibration_mm_s > 0
        assert isclose(e.power_w, 8 + e.torque_nm * abs(radians(e.velocity_deg_s)) / 0.86, abs_tol=.003)


def test_stream_continuity_for_five_minutes():
    s = Simulator()
    ids = set()
    for idx in range(151):
        batch = list(s.batch())
        assert all(e.sample_index == idx for e in batch)
        assert len(batch) == 24
        ids.update(e.event_id for e in batch)
    assert len(ids) == 151 * 24


def test_random_faults_cover_every_type_and_repeat_per_seed():
    def run(seed):
        s, seen = Simulator(seed), []
        for _ in range(3 * 1800):  # three hours
            for e in s.batch():
                if e.simulated_fault != "none":
                    seen.append((e.sample_index, e.robot_id, e.joint_id, e.simulated_fault))
        return seen
    seen = run(3)
    assert {f for *_, f in seen} == set(FAULTS)
    assert min(i for i, *_ in seen) * 2 >= FIRST_FAULT_AFTER   # normal running first, for model warm-up
    assert seen == run(3)


def test_seed_reproduces_values_but_not_event_identity():
    a, b = Simulator(10), Simulator(10)
    x, y = list(a.batch())[4], list(b.batch())[4]
    assert x.vibration_mm_s == y.vibration_mm_s
    assert x.event_id != y.event_id


def test_invalid_interval():
    with pytest.raises(ValueError):
        Simulator(interval=0)
