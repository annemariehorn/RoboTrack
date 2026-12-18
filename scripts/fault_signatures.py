"""Measure each fault's signature and which features the classifier relies on.

Replays three of the held-out seeds used by scripts/evaluate.py through the live analytics code and writes
docs/fault-signatures.json, which docs/engineering-notes.md quotes:

- the median of each feature during each fault versus normal running
- permutation importance: how much the classifier's macro F1 drops when one feature is shuffled

Usage: python -m scripts.fault_signatures [--hours 2]
"""
import argparse
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.inspection import permutation_importance

from robotrack.analytics import FEATURES, ML_WARMUP, WARMUP
from robotrack.replay import replay

SEEDS = (911, 912, 913)
MODEL = Path("robotrack/models/fault_classifier.joblib")
OUT = Path("docs/fault-signatures.json")


def collect(hours):
    rows, labels = [], []
    for seed in SEEDS:
        for _, reading, result, _, _ in replay(seed, hours * 3600):
            if result["model_count"] <= max(WARMUP, ML_WARMUP):
                continue
            fault = reading.simulated_fault
            # Keep 1 in 5 normal readings, as in training, so faults are not swamped.
            if fault == "none" and reading.sample_index % 5:
                continue
            rows.append([result["features"][name] for name in FEATURES])
            labels.append(fault)
    return np.array(rows, dtype=float), np.array(labels)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=2.0, help="simulated hours per seed")
    args = parser.parse_args()
    x, y = collect(args.hours)
    classes = sorted(set(y))
    medians = {c: {f: round(float(np.median(x[y == c, i])), 3) for i, f in enumerate(FEATURES)} for c in classes}
    counts = {c: int((y == c).sum()) for c in classes}

    model = joblib.load(MODEL)["model"]
    importance = permutation_importance(model, x, y, scoring="f1_macro", n_repeats=5, random_state=0)
    ranked = sorted(zip(FEATURES, importance.importances_mean, importance.importances_std),
                    key=lambda t: -t[1])
    OUT.write_text(json.dumps({
        "seeds": SEEDS, "hours_per_seed": args.hours, "readings": counts,
        "feature_medians": medians,
        "permutation_importance_f1_macro": [
            {"feature": f, "drop": round(float(m), 4), "std": round(float(s), 4)} for f, m, s in ranked],
    }, indent=2) + "\n")
    for f, m, _ in ranked:
        print(f"{f:20s} {m:.4f}")
    for c in classes:
        print(c, counts[c], medians[c])


if __name__ == "__main__":
    main()
