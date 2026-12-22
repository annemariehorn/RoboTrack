"""Core logic of the offline real-robot study, checked on small synthetic data (no download needed)."""
import numpy as np
import pandas as pd
import pytest

from robotrack import voraus


def test_cycle_bounds_finds_each_cycle():
    starts, counts = voraus.cycle_bounds(np.array([5, 5, 5, 9, 9, 2]))
    assert starts.tolist() == [0, 3, 5]
    assert counts.tolist() == [3, 2, 1]


def test_cycle_bounds_rejects_split_cycles():
    with pytest.raises(ValueError):
        voraus.cycle_bounds(np.array([1, 1, 2, 1]))


def test_cycle_mean_and_std_match_pandas():
    rng = np.random.default_rng(1)
    ids = np.repeat([0, 1, 2], [4, 7, 5])
    x = rng.normal(size=len(ids))
    starts, counts = voraus.cycle_bounds(ids)
    grouped = pd.Series(x).groupby(ids)
    assert np.allclose(voraus.cycle_mean(x, starts, counts), grouped.mean())
    assert np.allclose(voraus.cycle_std(x, starts, counts), grouped.std(ddof=0))
    mask = x > 0
    expected = pd.Series(np.where(mask, x, np.nan)).groupby(ids).mean().fillna(0)
    assert np.allclose(voraus.cycle_mean(x, starts, counts, mask), expected)


def test_joint_summaries_measure_the_right_physics():
    n = 200
    t = np.linspace(0, 4 * np.pi, n)
    velocity = np.sin(t)
    computed = 3.0 * np.cos(t)
    signals = {
        "joint_velocity": velocity,
        "computed_torque": computed,
        "torque_sensor_a": computed + 0.5,                              # 0.5 N·m the model doesn't explain
        "motor_torque": computed + 0.5 + 0.8 * np.sign(velocity),       # 0.8 N·m of drive friction
        "power_motor_el": np.full(n, 10.0),
        "power_motor_mech": np.full(n, 7.0),
        "motor_id": np.full(n, -0.02),
        "target_position": np.zeros(n),
        "joint_position": np.full(n, 0.001),
    }
    starts, counts = np.array([0]), np.array([n])
    out = voraus.joint_summaries(signals, starts, counts)
    assert out["unexplained"][0] == pytest.approx(0.5)
    assert out["unexplained_signed"][0] == pytest.approx(0.5)
    assert out["unexplained_peak"][0] == pytest.approx(0.0, abs=1e-9)
    assert out["drive_friction"][0] == pytest.approx(0.8)
    assert out["elec_loss"][0] == pytest.approx(3.0)
    assert out["id_current"][0] == pytest.approx(0.02)
    assert out["tracking_err"][0] == pytest.approx(0.001)
    assert out["tracking_peak"][0] == pytest.approx(0.001)


def test_split_is_chronological_and_keeps_evaluation_unseen():
    rows = [(i, False, voraus.NORMAL, voraus.TRAIN_VARIANT) for i in range(10)]
    rows += [(100 + i, False, voraus.NORMAL, 73) for i in range(6)]
    rows += [(200 + i, False, voraus.NORMAL, 75) for i in range(4)]
    rows += [(300 + i, True, 0, 0) for i in range(3)]
    c = pd.DataFrame(rows, columns=["sample", "anomaly", "category", "variant"])
    train, recheck, evaluation = voraus.split(c)
    assert set(train["sample"]) == set(range(10))
    assert set(recheck["sample"]) == {100, 101, 102, 200, 201}          # earlier half of each later session
    assert set(evaluation["sample"]) == {103, 104, 105, 202, 203, 300, 301, 302}
    assert not set(recheck["sample"]) & set(evaluation["sample"])
    assert not set(train["sample"]) & set(evaluation["sample"])


def test_threshold_comes_from_training_data_only():
    rng = np.random.default_rng(2)
    base = pd.DataFrame(rng.normal(size=(300, 3)), columns=list("abc"))
    far = pd.DataFrame(rng.normal(loc=8, size=(20, 3)), columns=list("abc"))
    scores_near, thr = voraus.fit_and_score(base, base.iloc[:20], list("abc"), voraus.mahalanobis)
    scores_far, thr_again = voraus.fit_and_score(base, far, list("abc"), voraus.mahalanobis)
    assert thr == thr_again                                             # evaluation data never moves it
    assert (scores_far > thr).all()
    assert (scores_near > thr).mean() < 0.2


class FakeResponse:
    def __init__(self, status, body):
        self.status, self._body = status, body

    def read(self, n):
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


FILE = b"PAR1" + b"x" * 92 + b"PAR1"


@pytest.mark.parametrize("status, body", [(206, FILE[40:]), (200, FILE)])
def test_download_resumes_or_restarts_correctly(tmp_path, monkeypatch, status, body):
    path = tmp_path / "data.parquet"
    path.write_bytes(FILE[:40])                                   # an interrupted earlier download
    monkeypatch.setattr(voraus, "SIZE", len(FILE))
    monkeypatch.setattr(voraus.urllib.request, "urlopen", lambda req, timeout: FakeResponse(status, body))
    voraus.download(path)
    assert path.read_bytes() == FILE


def test_download_rejects_a_damaged_file(tmp_path, monkeypatch):
    path = tmp_path / "data.parquet"
    path.write_bytes(b"x" * len(FILE))                            # right size, wrong contents
    monkeypatch.setattr(voraus, "SIZE", len(FILE))
    with pytest.raises(SystemExit):
        voraus.download(path)
