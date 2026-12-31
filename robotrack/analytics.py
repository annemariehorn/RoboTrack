"""Pure rolling metrics, a causal sequential vibration model, ML features and alert logic.

Everything here is a pure function of the current reading and earlier persisted rows, so the
live analytics consumer, model training and evaluation all run exactly the same code.
"""
from dataclasses import dataclass
from math import sqrt
from statistics import mean, pstdev

WINDOW = 20
WARMUP = 25
ALPHA = 0.15
SCORE_CAP = 15.0  # the score stops rising here, so it falls back below the alarm soon after a fault clears
DRIFT_ALLOWANCE = 0.12  # mm/s
RESIDUAL_SCALE = 0.09  # mm/s; assumed nominal simulation noise
ALARM_THRESHOLD = 8.0

# Slow, gated baselines used to normalize ML features per joint.
TORQUE_ALPHA = 0.03
TEMP_ALPHA = 0.01
HEATING = 0.02          # degC per reading (0.6 degC/min) over the window; a warm, healthy joint stays below 0.006
THERMAL_WARMUP = 90     # readings (3 min) for a motor to reach operating temperature after a start
ML_WARMUP = 60          # readings (2 minutes) before the classifier's output is used
ML_SMOOTHING = 0.2      # weight of the newest fault probability in the smoothed value (tuned on seeds 901-903)
ALERT_ML_PROBABILITY = 0.85
CLEAR_AFTER = 20        # normal readings (40 s) before an alert clears

CLASSES = ("none", "bearing_wear", "lubrication_loss", "gear_backlash", "overload")
FEATURES = (
    "residual_mean", "residual_recent", "residual_slope", "vibration_cv", "reversal_excess",
    "torque_ratio", "temperature_excess", "temperature_slope", "cusum_score", "joint_number",
)


@dataclass(frozen=True)
class ModelState:
    baseline: float
    anomaly_score: float
    model_count: int


def sequential_vibration(event, previous=None):
    """Forecast from past state plus current load, then test positive residuals.

    The EWMA estimates the load-adjusted vibration level. A one-sided CUSUM
    detects persistent deviations; suspicious points do not update the baseline.
    Fault labels are deliberately never consulted.
    """
    vibration = event["vibration_mm_s"]
    load = 0.008 * abs(event["velocity_deg_s"]) + 0.005 * event["torque_nm"]
    adjusted = vibration - load
    if previous is None:
        return dict(expected_vibration=None, residual=None, anomaly_score=0.0,
                    anomaly=False, baseline=adjusted, model_count=1)
    expected = previous.baseline + load
    residual = vibration - expected
    count = previous.model_count + 1
    warm = count <= WARMUP
    score = 0.0 if warm else min(
        SCORE_CAP, max(0.0, previous.anomaly_score + (residual - DRIFT_ALLOWANCE) / RESIDUAL_SCALE)
    )
    baseline = previous.baseline
    # Faults only add vibration, so the baseline always follows readings below the forecast. It refuses only
    # sudden rises, which could be a fault starting; otherwise it could stay stuck high after a fault ends.
    if warm or (score < ALARM_THRESHOLD and residual < 0.25):
        baseline += ALPHA * (adjusted - baseline)
    return dict(expected_vibration=expected, residual=residual, anomaly_score=score,
                anomaly=not warm and score >= ALARM_THRESHOLD,
                baseline=baseline, model_count=count)


def _slope(newest_first):
    """Least-squares slope per reading, oldest to newest."""
    ys = newest_first[::-1]
    n = len(ys)
    if n < 3:
        return 0.0
    xm, ym = (n - 1) / 2, mean(ys)
    return sum((x - xm) * (y - ym) for x, y in enumerate(ys)) / sum((x - xm) ** 2 for x in range(n))


def features(event, history, result, torque_baseline, temperature_baseline):
    """Window features for the fault classifier. history is newest first, excluding this reading."""
    residual = [result["residual"] or 0.0] + [h["residual"] or 0.0 for h in history]
    vibration = [event["vibration_mm_s"]] + [h["vibration_mm_s"] for h in history]
    speed = [abs(event["velocity_deg_s"])] + [abs(h["velocity_deg_s"] or 0.0) for h in history]
    torque = [event["torque_nm"]] + [h["torque_nm"] for h in history]
    temperature = [event["motor_temperature_c"]] + [h["temperature_c"] for h in history]
    cutoff = 0.3 * max(speed)
    slow = [r for r, s in zip(residual, speed) if s < cutoff]
    fast = [r for r, s in zip(residual, speed) if s >= cutoff]
    return {
        "residual_mean": mean(residual),
        "residual_recent": mean(residual[:5]),
        "residual_slope": _slope(residual),
        "vibration_cv": pstdev(vibration) / max(mean(vibration), 1e-6),
        "reversal_excess": (mean(slow) - mean(fast)) if slow and fast else 0.0,
        "torque_ratio": mean(torque) / max(torque_baseline, 1e-6) - 1,
        "temperature_excess": temperature[0] - temperature_baseline,
        "temperature_slope": _slope(temperature),
        "cusum_score": result["anomaly_score"],
        "joint_number": int(event["joint_id"][1:]),
    }


def derive(event, history):
    """Compute metrics, model state and ML features from the current event and earlier joint rows."""
    history = history[:WINDOW - 1]  # newest first
    prior = history[0] if history else None
    state = None if prior is None else ModelState(
        prior["baseline"], prior["anomaly_score"], prior["model_count"]
    )
    temp = [event["motor_temperature_c"]] + [h["temperature_c"] for h in history]
    torque = [event["torque_nm"]] + [h["torque_nm"] for h in history]
    vibration = [event["vibration_mm_s"]] + [h["vibration_mm_s"] for h in history]
    result = dict(
        rolling_temperature_c=mean(temp), rolling_torque_nm=mean(torque),
        rolling_vibration_rms=sqrt(mean(v*v for v in vibration)),
        temperature_c=temp[0], torque_nm=torque[0], vibration_mm_s=vibration[0],
        velocity_deg_s=event["velocity_deg_s"],
        window_count=len(temp), **sequential_vibration(event, state),
    )
    # Per-joint "normal" torque and temperature. They stop learning while the vibration model is suspicious or
    # the motor is heating up faster than a healthy joint does, so a fault that creeps up slowly (lubrication
    # loss) isn't learned as the new normal. Both signals come from the joint's own recent readings, never from
    # the classifier, so training and live features stay identical.
    torque_base = (prior or {}).get("torque_baseline") or torque[0]
    temp_base = (prior or {}).get("temperature_baseline") or temp[0]
    result["features"] = features(event, history, result, torque_base, temp_base)
    heating = result["model_count"] > THERMAL_WARMUP and result["features"]["temperature_slope"] > HEATING
    if result["anomaly_score"] < ALARM_THRESHOLD / 2 and not heating:
        torque_base += TORQUE_ALPHA * (torque[0] - torque_base)
        temp_base += TEMP_ALPHA * (temp[0] - temp_base)
    result["torque_baseline"], result["temperature_baseline"] = torque_base, temp_base
    return result


def predict(model, rows):
    """Class probabilities for a list of feature dicts, as dicts keyed by class name."""
    import numpy as np
    x = np.array([[row[name] for name in FEATURES] for row in rows], dtype=float)
    probabilities = model["model"].predict_proba(x)
    classes = [str(c) for c in model["model"].classes_]
    return [dict(zip(classes, map(float, p))) for p in probabilities]


def diagnose(result, probabilities, prior, sample_index=None):
    """Smooth the classifier's fault probability and run the alert state machine.

    probabilities: this reading's class probabilities, or None while the classifier warms up
    or when no model is loaded. Returns the ML and alert columns plus the alert transition:
    "opened", "update", "cleared" or None. alert_opened_sample identifies the alert while it lasts.
    """
    prior = prior or {}
    warm = result["model_count"] <= max(WARMUP, ML_WARMUP)
    if probabilities is None or warm:
        label, confidence, fault_probability, smoothed = None, None, None, 0.0
    else:
        fault_probability = 1 - probabilities.get("none", 0.0)
        label = max(probabilities, key=probabilities.get)
        confidence = probabilities[label]
        smoothed = (1 - ML_SMOOTHING) * (prior.get("ml_smoothed") or 0.0) + ML_SMOOTHING * fault_probability
    was_active = bool(prior.get("alert_active"))
    streak = prior.get("normal_streak") or 0
    suspicious = not warm and (result["anomaly"] or smoothed >= ALERT_ML_PROBABILITY)
    if suspicious:
        transition, active, streak = ("update" if was_active else "opened"), True, 0
    elif was_active:
        streak += 1
        active = streak < CLEAR_AFTER
        transition = "update" if active else "cleared"
    else:
        transition, active, streak = None, False, 0
    opened_sample = sample_index if transition == "opened" else (
        prior.get("alert_opened_sample") if was_active else None)
    return dict(ml_label=label, ml_confidence=confidence, ml_fault_probability=fault_probability,
                ml_smoothed=smoothed, alert_active=active, normal_streak=streak,
                alert_opened_sample=opened_sample), transition
