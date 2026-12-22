"""Live replay of real robot data, run on the small synthetic fixture (no download needed)."""
import numpy as np
import pandas as pd
import pytest

from robotrack import realdata, voraus


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("voraus")
    ready = realdata.prep(source="fixture", data_dir=data_dir)
    p = realdata.paths(data_dir)
    return ready, pd.read_csv(p["replay"]), voraus.load_detector(p["detector"]), data_dir


def test_prep_writes_only_held_out_cycles(prepared):
    ready, replay, detector, _ = prepared
    cycles = voraus.summarise(realdata.paths(prepared[3])["fixture"])
    train, recheck, evaluation = voraus.split(cycles)
    assert set(replay["sample"]) == set(evaluation["sample"])
    assert not set(replay["sample"]) & (set(train["sample"]) | set(recheck["sample"]))   # never shown if fitted on
    assert ready["replay_cycles"] == len(replay) and replay["anomaly"].any() and (~replay["anomaly"]).any()
    assert len(detector["columns"]) == 45


def test_prep_is_skipped_once_done(prepared, monkeypatch):
    monkeypatch.setattr(realdata.voraus, "summarise", lambda path: pytest.fail("prepared again"))
    assert realdata.prep(source="fixture", data_dir=prepared[3])["version"] == realdata.PREP_VERSION


def test_live_scores_match_the_offline_study(prepared):
    _, replay, detector, data_dir = prepared
    cycles = voraus.summarise(realdata.paths(data_dir)["fixture"])
    train, recheck, evaluation = voraus.split(cycles)
    offline, threshold = voraus.fit_and_score(pd.concat([train, recheck]), evaluation,
                                              voraus.upfront_columns(cycles), voraus.mahalanobis)
    live = [voraus.score_cycle(detector, row)[0] for _, row in evaluation.iterrows()]
    assert np.allclose(live, offline) and detector["threshold"] == pytest.approx(threshold)


def test_message_keeps_labels_out_of_the_summaries(prepared):
    _, replay, detector, _ = prepared
    columns = [str(c) for c in detector["columns"]]
    fault = replay[replay["anomaly"]].iloc[0]
    message = realdata.cycle_message(fault, "r", 7, columns)
    assert message["robot_id"] == realdata.ROBOT_ID and message["seq"] == 7
    assert message["anomaly"] and message["label"] == voraus.FAULTS[int(fault["category"])]
    assert set(message["summaries"]) == set(columns)
    assert not {"anomaly", "category", "variant", "sample"} & set(message["summaries"])


def test_each_pass_is_a_fresh_full_order():
    a, b = realdata.replay_order(50, 0), realdata.replay_order(50, 1)
    assert sorted(a) == list(range(50)) and sorted(b) == list(range(50))
    assert list(a) != list(b) and list(a) == list(realdata.replay_order(50, 0))   # reproducible


def test_store_flags_cycles_above_the_threshold(prepared):
    _, replay, detector, _ = prepared
    columns = [str(c) for c in detector["columns"]]

    class FakeDB:
        def __init__(self):
            self.rows = []

        def execute(self, sql, params):
            self.rows.append(params)

    db = FakeDB()
    for _, row in replay.iterrows():
        realdata.store(db, realdata.cycle_message(row, "00000000-0000-0000-0000-000000000000", len(db.rows),
                                                  columns), detector, "abc")
    scores, thresholds, flagged = (np.array([r[i] for r in db.rows]) for i in (7, 8, 9))
    assert ((scores > thresholds) == flagged).all()
    caught, false_alarms = flagged[replay["anomaly"].to_numpy()].mean(), flagged[~replay["anomaly"].to_numpy()].mean()
    assert caught > 0.5 and false_alarms < 0.2          # the fixture's faults are obvious by design
    assert all(isinstance(r[10], str) and r[10] for r in db.rows)   # which summary deviated most


def test_summary_labels_are_readable():
    assert voraus.summary_label("drive_friction_3") == "J3 drive friction"
    assert voraus.summary_label("duration_s") == "cycle time"
    assert voraus.summary_label("id_current_6") == "J6 field current"
