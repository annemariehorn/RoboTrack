"""Each restart simulates a new fleet unless a seed is set."""
from robotrack.producer import simulation_seed


def test_a_set_seed_is_used_exactly(monkeypatch):
    monkeypatch.setenv("SIMULATION_SEED", "706")
    assert simulation_seed() == 706


def test_unset_or_empty_picks_a_new_seed_clear_of_training_and_test_seeds(monkeypatch):
    for value in (None, "", " "):
        if value is None:
            monkeypatch.delenv("SIMULATION_SEED", raising=False)
        else:
            monkeypatch.setenv("SIMULATION_SEED", value)
        seeds = {simulation_seed() for _ in range(20)}
        assert len(seeds) > 1 and min(seeds) >= 10_000
