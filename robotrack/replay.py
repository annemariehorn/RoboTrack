"""Run the simulator through the same analytics, ML and alert code the live consumer uses.

Used to build training data for the fault classifier and to evaluate it on held-out seeds,
so offline numbers describe exactly what the deployed pipeline does.
"""
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from robotrack.analytics import ML_WARMUP, WARMUP, WINDOW, derive, diagnose, predict
from robotrack.generator import Simulator


def replay(seed, duration, interval=2.0, model=None):
    """Yield (index, reading, result, probabilities, transition) for every simulated reading."""
    sim = Simulator(seed, interval)
    histories = defaultdict(lambda: deque(maxlen=WINDOW - 1))
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for index in range(int(duration / interval)):
        batch = []
        for reading in sim.batch(start + timedelta(seconds=index * interval)):
            key = reading.robot_id, reading.joint_id
            batch.append((reading, key, derive(reading.as_dict(), list(histories[key]))))
        ready = [r for _, _, r in batch if r["model_count"] > max(WARMUP, ML_WARMUP)]
        probabilities = iter(predict(model, [r["features"] for r in ready]) if model and ready else [])
        for reading, key, result in batch:
            p = next(probabilities) if model and result["model_count"] > max(WARMUP, ML_WARMUP) else None
            prior = histories[key][0] if histories[key] else None
            ml, transition = diagnose(result, p, prior, reading.sample_index)
            result.update(ml)
            histories[key].appendleft(result)
            yield index, reading, result, p, transition
