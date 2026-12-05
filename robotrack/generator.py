"""Physics-inspired, reproducible simulation; not a calibrated robot model."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from math import cos, pi, radians, sin
from random import Random
from uuid import uuid4

ROBOTS = {
    "ROBOT-01": "Pick and place",
    "ROBOT-02": "Precision assembly",
    "ROBOT-03": "Packaging",
    "ROBOT-04": "Material handling",
}
JOINTS = tuple(f"J{i}" for i in range(1, 7))
# Heavier shoulder/elbow loads, lighter wrist axes.
AMPLITUDE = (50, 36, 42, 55, 28, 65)
RATED_TORQUE = (62, 95, 75, 24, 18, 12)
TASK_LOAD = (0.72, 0.55, 0.64, 0.9)


@dataclass(frozen=True)
class Telemetry:
    event_id: str
    timestamp: str
    robot_id: str
    joint_id: str
    task_type: str
    sample_index: int
    run_id: str
    position_deg: float
    velocity_deg_s: float
    torque_nm: float
    motor_temperature_c: float
    vibration_mm_s: float
    power_w: float
    operating_status: str
    simulated_fault: str

    def as_dict(self):
        return asdict(self)


class Simulator:
    def __init__(self, seed: int = 706, interval: float = 2.0):
        if interval <= 0:
            raise ValueError("interval must be positive")
        self.random = Random(seed)
        self.interval = interval
        self.run_id = str(uuid4())
        self.index = 0
        self.temperature = {}
        self.residual = {}

    def batch(self, timestamp=None):
        """Yield one synchronized observation per each of the 24 joints."""
        timestamp = timestamp or datetime.now(timezone.utc)
        t = self.index * self.interval
        # Recurring 6-minute scenario, with an initial 72s of normal data.
        cycle = t % 360
        for r, (robot, task) in enumerate(ROBOTS.items()):
            for j, joint in enumerate(JOINTS):
                key = (robot, joint)
                omega = 2 * pi / (18 + 3 * r)
                phase = omega * t + 0.55 * j + r
                position = AMPLITUDE[j] * sin(phase)
                velocity = AMPLITUDE[j] * omega * cos(phase)
                load = TASK_LOAD[r] * (0.48 + 0.28 * abs(sin(phase + 0.4)))
                torque = RATED_TORQUE[j] * load
                torque = max(0, torque + self.random.gauss(0, RATED_TORQUE[j] * 0.012))
                power = 8 + torque * abs(radians(velocity)) / 0.86
                fault = "none"
                extra_vib = extra_heat = 0.0
                # One gradual degradation and one short overload per cycle.
                if key == ("ROBOT-03", "J2") and 72 <= cycle < 156:
                    fault = "bearing_degradation"
                    extra_vib = min(2.3, (cycle - 72) * 0.065 + 0.12)
                    extra_heat = 9.0
                if key == ("ROBOT-04", "J3") and 204 <= cycle < 244:
                    fault = "overload"
                    extra_vib = 1.25
                    extra_heat = 14.0
                    torque *= 1.45
                    power = 8 + torque * abs(radians(velocity)) / 0.86
                residual = 0.65 * self.residual.get(key, 0) + self.random.gauss(0, 0.055)
                self.residual[key] = residual
                vibration = 0.65 + 0.07*j + 0.010*abs(velocity) + 0.004*torque + residual + extra_vib
                target_temp = 35 + 0.13 * torque + 0.065 * power + extra_heat
                previous_temp = self.temperature.get(key, 32.0 + r)
                thermal_alpha = min(1.0, self.interval / 50)
                temperature = previous_temp + thermal_alpha * (target_temp - previous_temp)
                self.temperature[key] = temperature
                yield Telemetry(
                    str(uuid4()), timestamp.isoformat(), robot, joint, task,
                    self.index, self.run_id, round(position, 3), round(velocity, 3),
                    round(torque, 3), round(temperature, 3), round(max(0.05, vibration), 3),
                    round(power, 3), "active", fault,
                )
        self.index += 1
