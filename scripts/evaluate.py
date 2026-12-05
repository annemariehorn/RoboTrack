"""Evaluate on separate simulation seeds; the detector never sees fault labels."""
import json
from collections import defaultdict, deque
from statistics import mean
from robotrack.analytics import WINDOW, WARMUP, derive
from robotrack.generator import Simulator


def evaluate(seeds=(901, 902, 903, 904, 905), duration=720, interval=2):
    tp = fp = tn = fn = 0
    errors = []
    normal_errors = []
    delays = []
    episodes = hits = 0
    for seed in seeds:
        sim = Simulator(seed, interval)
        histories = defaultdict(lambda: deque(maxlen=WINDOW-1))
        active = {}
        detected = set()
        for index in range(int(duration / interval)):
            for reading in sim.batch():
                event = reading.as_dict()
                key = reading.robot_id, reading.joint_id
                result = derive(event, list(histories[key]))
                histories[key].appendleft(result)
                fault = reading.simulated_fault != "none"
                if fault and key not in active:
                    active[key] = index
                    episodes += 1
                elif not fault and key in active:
                    active.pop(key)
                    detected.discard(key)
                if result["model_count"] <= WARMUP:
                    continue
                pred = result["anomaly"]
                if fault and pred:
                    tp += 1
                    if key not in detected:
                        detected.add(key)
                        hits += 1
                        delays.append((index - active[key]) * interval)
                elif fault:
                    fn += 1
                elif pred:
                    fp += 1
                else:
                    tn += 1
                errors.append(abs(result["residual"]))
                if not fault:
                    normal_errors.append(abs(result["residual"]))
    return {
        "seeds": list(seeds), "duration_per_seed_seconds": duration,
        "evaluated_events": tp + fp + tn + fn, "true_positives": tp,
        "false_positives": fp, "true_negatives": tn, "false_negatives": fn,
        "precision": tp / (tp + fp) if tp + fp else 0,
        "recall": tp / (tp + fn) if tp + fn else 0,
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0,
        "mae_mm_s": mean(errors), "normal_mae_mm_s": mean(normal_errors),
        "fault_episodes": episodes, "detected_episodes": hits,
        "mean_detection_delay_seconds": mean(delays) if delays else None,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
