"""Train the fault classifier on simulated runs, then evaluate it on held-out seeds.

    python -m scripts.train_classifier

Training seeds (1-10), the seeds used to tune the alert settings (901-903) and the evaluation seeds
(911-915) never overlap each other or the live demo seed (706).
Writes robotrack/models/fault_classifier.joblib and docs/model-evaluation.json.
"""
import json
import random
from collections import Counter
from datetime import date
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier

from robotrack.analytics import FEATURES, ML_WARMUP, WARMUP
from robotrack.replay import replay

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "robotrack" / "models" / "fault_classifier.joblib"
TRAIN_SEEDS = range(1, 11)
TRAIN_SECONDS = 2 * 3600
NORMAL_SAMPLE = 0.2   # keep 1 in 5 normal readings; faults are rare


def training_data():
    rng = random.Random(0)
    x, y = [], []
    for seed in TRAIN_SEEDS:
        for _, reading, result, _, _ in replay(seed, TRAIN_SECONDS):
            if result["model_count"] <= max(WARMUP, ML_WARMUP):
                continue
            label = reading.simulated_fault
            if label == "none" and rng.random() > NORMAL_SAMPLE:
                continue
            x.append([result["features"][name] for name in FEATURES])
            y.append(label)
    return np.array(x), np.array(y)


def train():
    x, y = training_data()
    print(f"training rows: {len(y):,}", dict(Counter(y)))
    model = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, max_leaf_nodes=31,
                                           l2_regularization=1.0, class_weight="balanced", random_state=0)
    model.fit(x, y)
    bundle = {"model": model, "features": FEATURES, "trained_on": f"seeds {TRAIN_SEEDS.start}-{TRAIN_SEEDS.stop - 1}, "
              f"{TRAIN_SECONDS // 3600} h each", "trained": str(date.today()), "sklearn": sklearn.__version__,
              "training_rows": int(len(y))}
    joblib.dump(bundle, MODEL_PATH, compress=3)
    print("saved", MODEL_PATH, f"{MODEL_PATH.stat().st_size / 1024:.0f} KB")
    return bundle


if __name__ == "__main__":
    train()
    from scripts.evaluate import evaluate
    result = evaluate()
    (ROOT / "docs" / "model-evaluation.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if not isinstance(v, (dict, list))}, indent=2))
