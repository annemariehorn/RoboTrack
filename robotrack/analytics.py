"""Pure rolling metrics and a causal sequential vibration model."""
from dataclasses import dataclass
from math import sqrt
from statistics import mean

WINDOW = 20
WARMUP = 25
ALPHA = 0.15
DRIFT_ALLOWANCE = 0.12  # mm/s
RESIDUAL_SCALE = 0.09  # mm/s; assumed nominal simulation noise
ALARM_THRESHOLD = 8.0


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
        15.0, max(0.0, previous.anomaly_score + (residual - DRIFT_ALLOWANCE) / RESIDUAL_SCALE)
    )
    baseline = previous.baseline
    if warm or (score < ALARM_THRESHOLD and abs(residual) < 0.25):
        baseline += ALPHA * (adjusted - baseline)
    return dict(expected_vibration=expected, residual=residual, anomaly_score=score,
                anomaly=not warm and score >= ALARM_THRESHOLD,
                baseline=baseline, model_count=count)


def derive(event, history):
    """Compute metrics from the current event and up to 19 earlier joint samples."""
    history = history[:WINDOW - 1]  # newest first
    prior = history[0] if history else None
    state = None if prior is None else ModelState(
        prior["baseline"], prior["anomaly_score"], prior["model_count"]
    )
    temp = [event["motor_temperature_c"]] + [h["temperature_c"] for h in history]
    torque = [event["torque_nm"]] + [h["torque_nm"] for h in history]
    vibration = [event["vibration_mm_s"]] + [h["vibration_mm_s"] for h in history]
    return dict(
        rolling_temperature_c=mean(temp), rolling_torque_nm=mean(torque),
        rolling_vibration_rms=sqrt(mean(v*v for v in vibration)),
        temperature_c=temp[0], torque_nm=torque[0], vibration_mm_s=vibration[0],
        window_count=len(temp), **sequential_vibration(event, state),
    )
