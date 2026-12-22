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

# Fault types, each with a range of durations in seconds. Each one leaves a different
# signature across the sensors, which is what the ML classifier learns to tell apart.
FAULTS = {
    "bearing_wear": (100, 220),      # vibration grows steadily, slight extra heat
    "lubrication_loss": (120, 260),  # friction: motor heats up, torque creeps up
    "gear_backlash": (80, 180),      # vibration impacts each time the joint reverses
    "overload": (30, 80),            # torque and power jump, heat follows
}
FIRST_FAULT_AFTER = 160          # seconds of normal running after a (re)start
MEAN_FAULT_INTERVAL = 300        # seconds between fault onsets across the fleet (random)
MIN_FAULT_GAP = 60


def fleet(count=None):
    """The robots to simulate: the four named ones, or `count` robots (scale tests) that reuse their tasks."""
    if count is None:
        return list(ROBOTS.items())
    tasks = list(ROBOTS.values())
    return [(f"ROBOT-{i + 1:02d}", tasks[i % len(tasks)]) for i in range(count)]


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


@dataclass
class Fault:
    kind: str
    start: int         # sample index
    length: int        # samples
    severity: float    # 0.7 (mild) to 1.3 (severe)

    def progress(self, index):
        return (index - self.start) / self.length


class Simulator:
    def __init__(self, seed: int = 706, interval: float = 2.0, robots: int | None = None):
        if interval <= 0:
            raise ValueError("interval must be positive")
        self.robots = fleet(robots)
        self.random = Random(seed)
        self.schedule = Random(seed * 7919 + 17)  # separate stream: fault timing never shifts sensor noise
        self.interval = interval
        self.run_id = str(uuid4())
        self.index = 0
        self.temperature = {}
        self.residual = {}
        self.faults = {}
        self.next_fault = round(FIRST_FAULT_AFTER / interval)

    def _start_faults(self):
        """Begin a random fault on a random healthy joint at random intervals (deterministic per seed)."""
        if self.index < self.next_fault:
            return
        healthy = [(r, j) for r, _ in self.robots for j in JOINTS if (r, j) not in self.faults]
        key = self.schedule.choice(healthy)
        kind = self.schedule.choice(list(FAULTS))
        low, high = FAULTS[kind]
        self.faults[key] = Fault(kind, self.index, round(self.schedule.uniform(low, high) / self.interval),
                                 self.schedule.uniform(0.7, 1.3))
        gap = max(MIN_FAULT_GAP, self.schedule.expovariate(1 / MEAN_FAULT_INTERVAL))
        self.next_fault = self.index + round(gap / self.interval)

    def batch(self, timestamp=None):
        """Yield one synchronized observation per joint (24 for the standard four-robot fleet)."""
        timestamp = timestamp or datetime.now(timezone.utc)
        t = self.index * self.interval
        self.faults = {k: f for k, f in self.faults.items() if f.progress(self.index) < 1}
        self._start_faults()
        for r, (robot, task) in enumerate(self.robots):
            kind = r % len(TASK_LOAD)   # extra robots in a scale test repeat the four tasks' motion and load
            for j, joint in enumerate(JOINTS):
                key = (robot, joint)
                omega = 2 * pi / (18 + 3 * kind)
                phase = omega * t + 0.55 * j + r
                position = AMPLITUDE[j] * sin(phase)
                velocity = AMPLITUDE[j] * omega * cos(phase)
                load = TASK_LOAD[kind] * (0.48 + 0.28 * abs(sin(phase + 0.4)))
                torque = RATED_TORQUE[j] * load
                torque = max(0, torque + self.random.gauss(0, RATED_TORQUE[j] * 0.012))
                power = 8 + torque * abs(radians(velocity)) / 0.86
                fault = "none"
                extra_vib = extra_heat = 0.0
                active = self.faults.get(key)
                if active:
                    fault = active.kind
                    p, s = active.progress(self.index), active.severity
                    max_speed = AMPLITUDE[j] * omega
                    if fault == "bearing_wear":
                        extra_vib = s * (0.15 + 1.9 * p)
                        extra_heat = s * 4.0 * p
                    elif fault == "lubrication_loss":
                        torque *= 1 + 0.14 * s * p
                        extra_heat = s * 17.0 * p
                        extra_vib = s * 0.3 * p
                    elif fault == "gear_backlash":
                        # Impacts when the joint changes direction (speed near zero).
                        reversing = abs(velocity) < 0.3 * max_speed
                        extra_vib = s * (1.5 * self.random.uniform(0.6, 1.0) if reversing else 0.12)
                        torque *= 1 + 0.06 * s * sin(7 * phase)
                        extra_heat = s * 2.0
                    elif fault == "overload":
                        torque *= 1 + 0.5 * s
                        extra_vib = s * 0.55
                        extra_heat = s * 12.0 * min(1.0, 3 * p)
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
