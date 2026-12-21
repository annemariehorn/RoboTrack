"""Evaluate on held-out simulation seeds; no model ever sees the fault labels as input.

Reports three things:
- the vibration model (CUSUM) on its own, reading by reading and per fault episode,
- the fault classifier, reading by reading (confusion matrix),
- the complete alert system (vibration model + classifier) as the maintenance team sees it:
  share of faults that open a work order, time to open it, whether the work order names the
  right cause, and false work orders per day.

The standard test runs five seeds for 2 hours each. A further 24-hour run on its own held-out seed
checks for problems that only build up over time, reported separately for faults after the first 2 hours.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

from robotrack.analytics import CLASSES, CLEAR_AFTER, ML_WARMUP, WARMUP
from robotrack.maintenance import add_votes, cause
from robotrack.replay import replay

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "robotrack" / "models" / "fault_classifier.joblib"
REPORT_PATH = ROOT / "docs" / "model-evaluation.json"
LONG_RUN_SEED = 916
LONG_RUN_SECONDS = 24 * 3600
LATE_AFTER_SECONDS = 2 * 3600


def load_model(path=MODEL_PATH):
    import joblib
    return joblib.load(path) if Path(path).exists() else None


def evaluate(seeds=(911, 912, 913, 914, 915), duration=2 * 3600, interval=2, model="default", late_after=None):
    """late_after: seconds; if given, also report faults that start after this point of each run."""
    model = load_model() if model == "default" else model
    tp = fp = tn = fn = 0
    errors, normal_errors = [], []
    confusion = {t: {p: 0 for p in CLASSES} for t in CLASSES}
    episodes = []          # one dict per simulated fault
    false_orders, late_false_orders = 0, 0
    for seed in seeds:
        open_faults = {}   # key -> episode
        recent = {}        # key -> (episode, index it ended): alerts just after a fault count toward it
        alerts = {}        # key -> {"episode", "votes"}
        for index, reading, result, probabilities, transition in replay(seed, duration, interval, model):
            key = reading.robot_id, reading.joint_id
            truth = reading.simulated_fault
            if truth != "none" and key not in open_faults:
                open_faults[key] = {"type": truth, "start": index, "cusum": None, "alert": None, "cause": None}
                episodes.append(open_faults[key])
            elif truth == "none" and key in open_faults:
                recent[key] = (open_faults.pop(key), index)
            episode = open_faults.get(key)
            if episode is None and key in recent and index - recent[key][1] <= CLEAR_AFTER:
                episode = recent[key][0]

            # Vibration model alone, as before.
            if result["model_count"] > WARMUP:
                fault = truth != "none"
                if fault and result["anomaly"]:
                    tp += 1
                elif fault:
                    fn += 1
                elif result["anomaly"]:
                    fp += 1
                else:
                    tn += 1
                if result["residual"] is not None:
                    errors.append(abs(result["residual"]))
                    if not fault:
                        normal_errors.append(abs(result["residual"]))
                if fault and result["anomaly"] and episode["cusum"] is None:
                    episode["cusum"] = (index - episode["start"]) * interval

            # Classifier, reading by reading.
            if probabilities is not None:
                confusion[truth][max(probabilities, key=probabilities.get)] += 1

            # Alert system: one work order per alert, from opened to cleared.
            if transition == "opened":
                alerts[key] = {"episode": episode, "votes": {}}
                if episode is None:
                    false_orders += 1
                    late_false_orders += late_after is not None and index * interval >= late_after
                elif episode["alert"] is None:
                    episode["alert"] = (index - episode["start"]) * interval
            if key in alerts:
                alert = alerts[key]
                alert["votes"] = add_votes(alert["votes"], probabilities)
                if alert["episode"] is not None:
                    alert["episode"]["cause"] = cause(alert["votes"])[0]
                if transition == "cleared":
                    alerts.pop(key)

    def episode_stats(items):
        caught = [e for e in items if e["alert"] is not None]
        return {
            "episodes": len(items),
            "vibration_model_detected": sum(e["cusum"] is not None for e in items),
            "work_order_opened": len(caught),
            "cause_correct": sum(e["cause"] == e["type"] for e in caught),
            "median_seconds_to_work_order": median(e["alert"] for e in caught) if caught else None,
        }

    by_type = {t: episode_stats([e for e in episodes if e["type"] == t]) for t in CLASSES[1:]}
    overall = episode_stats(episodes)
    readings = sum(sum(row.values()) for row in confusion.values())
    correct = sum(confusion[c][c] for c in CLASSES)
    f1 = []
    for c in CLASSES:
        predicted = sum(confusion[t][c] for t in CLASSES)
        actual = sum(confusion[c].values())
        p = confusion[c][c] / predicted if predicted else 0
        r = confusion[c][c] / actual if actual else 0
        f1.append(2 * p * r / (p + r) if p + r else 0)
    caught = overall["work_order_opened"]
    hours = len(seeds) * duration / 3600
    late = {}
    if late_after is not None:
        late_hours = len(seeds) * (duration - late_after) / 3600
        stats = episode_stats([e for e in episodes if e["start"] * interval >= late_after])
        late = {"after_first_seconds": late_after, **stats,
                "diagnosis_accuracy": stats["cause_correct"] / stats["work_order_opened"]
                if stats["work_order_opened"] else None,
                "false_work_orders": late_false_orders,
                "false_work_orders_per_day": late_false_orders / late_hours * 24 if late_hours else None}
    result = {
        "seeds": list(seeds), "duration_per_seed_seconds": duration,
        "classifier": None if model is None else {k: model[k] for k in ("trained_on", "trained", "sklearn")},
        # Vibration model (CUSUM), reading by reading
        "evaluated_events": tp + fp + tn + fn, "true_positives": tp, "false_positives": fp,
        "true_negatives": tn, "false_negatives": fn,
        "precision": tp / (tp + fp) if tp + fp else 0,
        "recall": tp / (tp + fn) if tp + fn else 0,
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0,
        "mae_mm_s": mean(errors), "normal_mae_mm_s": mean(normal_errors),
        # Classifier, reading by reading (after its 2-minute warm-up)
        "classifier_readings": readings,
        "classifier_accuracy": correct / readings if readings else None,
        "classifier_macro_f1": mean(f1) if readings else None,
        "confusion_matrix": confusion,
        # Alert system as the maintenance team sees it
        "fault_episodes": overall["episodes"],
        "episodes_detected_by_vibration_model": overall["vibration_model_detected"],
        "episodes_with_work_order": caught,
        "work_order_recall": caught / overall["episodes"] if overall["episodes"] else 0,
        "work_orders_with_correct_cause": overall["cause_correct"],
        "diagnosis_accuracy": overall["cause_correct"] / caught if caught else None,
        "median_seconds_to_work_order": overall["median_seconds_to_work_order"],
        "false_work_orders": false_orders,
        "false_work_orders_per_day": false_orders / hours * 24,
        "by_fault_type": by_type,
    }
    if late:
        result["later_in_run"] = late
    return result


def report(model="default"):
    """The standard 10-hour test plus the 24-hour long run, as stored in docs/model-evaluation.json."""
    model = load_model() if model == "default" else model
    result = evaluate(model=model)
    result["long_run"] = evaluate(seeds=(LONG_RUN_SEED,), duration=LONG_RUN_SECONDS, model=model,
                                  late_after=LATE_AFTER_SECONDS)
    return result


def write_report(result):
    REPORT_PATH.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    # python -m scripts.evaluate          standard test and 24-hour run (about 15 minutes), saved to docs/
    # python -m scripts.evaluate --quick  standard test only, printed
    if "--quick" in sys.argv:
        print(json.dumps(evaluate(), indent=2))
    else:
        result = report()
        write_report(result)
        print(json.dumps({k: v for k, v in result.items() if not isinstance(v, (dict, list))}, indent=2))
