"""RoboTrack's public, read-only API. The dashboard reads all its data from here.

    uvicorn robotrack.api:app --host 0.0.0.0 --port 8000

It connects as a database user that can only read, keeps each answer for one second so that any number of
visitors cost the database the same, and limits each visitor (counted by the address the HTTPS proxy reports)
to a steady 2 requests a second. Interactive documentation is at /api/docs.
"""
import logging
import os
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from robotrack import readmodel
from robotrack.config import connect_db
from robotrack.generator import JOINTS, ROBOTS

CACHE_SECONDS = float(os.getenv("API_CACHE_SECONDS", "1"))
RATE_PER_MINUTE = int(os.getenv("API_RATE_PER_MINUTE", "120"))
RATE_BURST = int(os.getenv("API_RATE_BURST", "30"))

RobotId = Literal[tuple(ROBOTS)]
JointId = Literal[tuple(JOINTS)]


# Response shapes. They document the API at /api/docs and fix the field names the dashboard relies on.
class Reading(BaseModel):
    robot_id: str
    joint_id: str
    timestamp: datetime
    motor_temperature_c: float
    torque_nm: float
    power_w: float
    vibration_mm_s: float


class EarlierReading(BaseModel):
    robot_id: str
    joint_id: str
    motor_temperature_c: float
    power_w: float


class ModelState(BaseModel):
    robot_id: str
    joint_id: str
    timestamp: datetime
    anomaly: bool = Field(description="The vibration model's cumulative score is at or above its alarm level")
    anomaly_score: float
    model_count: int = Field(description="Readings the joint's models have seen in this run")
    alert_active: bool = Field(description="An alert (and so a work order) is open on this joint")
    ml_smoothed: float | None = Field(default=None, description="The fault classifier's smoothed fault probability")


class OpenOrders(BaseModel):
    robot_id: str
    open: int


class FleetMinute(BaseModel):
    minute: datetime
    mean_temperature_c: float = Field(description="Mean motor temperature across the fleet's joints")
    power_w: float = Field(description="Each joint's mean power that minute, summed over the fleet")
    joints_alerting: int = Field(description="Joints with an alert open at some point that minute")


class Fleet(BaseModel):
    latest_reading: datetime | None
    latest_result: datetime | None
    stored_readings: int = Field(description="Raw readings kept in PostgreSQL (the last 14 days)")
    readings_last_minute: int
    readings: list[Reading] = Field(description="Newest reading of each joint")
    five_minutes_earlier: list[EarlierReading]
    model_states: list[ModelState] = Field(description="Newest model results of each joint")
    open_work_orders: list[OpenOrders]
    history: list[FleetMinute] = Field(default=[], description="The fleet minute by minute over the last 30 "
                                                               "minutes of data, oldest first")


class JointSummary(BaseModel):
    joint_id: str
    timestamp: datetime
    position_deg: float
    motor_temperature_c: float
    vibration_mm_s: float
    mean_torque_nm: float = Field(description="Mean torque over the requested window")


class JointReading(BaseModel):
    timestamp: datetime
    position_deg: float
    velocity_deg_s: float
    torque_nm: float
    motor_temperature_c: float
    vibration_mm_s: float
    power_w: float
    simulated_fault: str = Field(description="The simulator's label; never an input to the models")


class JointResult(BaseModel):
    timestamp: datetime
    rolling_temperature_c: float | None
    rolling_torque_nm: float | None
    rolling_vibration_rms: float | None
    vibration_mm_s: float
    expected_vibration: float | None
    anomaly_score: float
    anomaly: bool
    simulated_fault: str
    model_count: int
    ml_label: str | None
    ml_confidence: float | None
    ml_fault_probability: float | None
    ml_smoothed: float | None
    alert_active: bool


class JointState(BaseModel):
    joint_id: str
    anomaly: bool
    anomaly_score: float
    model_count: int
    alert_active: bool
    ml_label: str | None
    ml_confidence: float | None
    ml_smoothed: float | None


class RobotDetail(BaseModel):
    robot_id: str
    joint_id: str
    minutes: int
    joints: list[JointSummary] = Field(description="Every joint's newest reading in the window")
    readings: list[JointReading] = Field(description="The selected joint's readings, oldest first")
    results: list[JointResult] = Field(description="The selected joint's model results, oldest first")
    joint_states: list[JointState] = Field(description="Every joint's newest model results")


class WorkOrder(BaseModel):
    number: int
    robot_id: str
    joint_id: str
    opened_at: datetime
    closed_at: datetime | None
    last_update_at: datetime
    status: str
    cause: str | None
    confidence: float | None
    severity: str
    recommended_action: str
    simulated_fault: str | None
    by_vibration_model: bool
    by_classifier: bool


class CauseCount(BaseModel):
    cause: str
    work_orders: int


class WorkOrders(BaseModel):
    open: int
    opened_last_24h: int
    judged_7d: int = Field(description="Closed work orders in the last 7 days with a simulated fault to compare")
    correct_7d: int = Field(description="Of those, how many named the simulated fault")
    median_seconds_open_7d: float | None
    causes_7d: list[CauseCount]
    latest: list[WorkOrder] = Field(description="The 30 newest work orders")
    opened_per_hour_24h: list[int] = Field(default=[], description="Work orders opened in each of the last 24 "
                                                                   "hours, oldest first; each hour ends a whole "
                                                                   "number of hours before now")


class NightlyDay(BaseModel):
    day: date
    faults: int
    caught: int
    cause_correct: int
    median_seconds_to_work_order: float | None
    false_work_orders: int | None


class DataCheck(BaseModel):
    day: date
    check_name: str
    status: Literal["pass", "warn", "fail"]
    value: float | None
    detail: str | None


class NightlyChecks(BaseModel):
    days: list[NightlyDay]
    checks: list[DataCheck]


class Pipeline(BaseModel):
    latest_reading: datetime | None
    events_per_second: float
    seconds_to_raw_table: float | None
    seconds_to_derived_table: float | None
    dead_letters_24h: int = Field(description="Messages set aside in the last 24 hours because they could never "
                                              "be processed (normally 0)")


class RealCycle(BaseModel):
    seq: int = Field(description="Position in this replay")
    sample: int = Field(description="The cycle's id in voraus-AD")
    session: str
    label: str = Field(description="What actually happened in the recording: Normal or the fault; never a model input")
    anomaly: bool
    duration_s: float
    score: float = Field(description="Mahalanobis distance from normal behaviour")
    threshold: float
    flagged: bool = Field(description="Score above the alarm threshold")
    top_summary: str = Field(description="The summary furthest from normal, e.g. 'J3 drive friction'")
    top_deviation: float = Field(description="How far, in typical spreads of normal cycles")
    processed_at: datetime


class RealRobot(BaseModel):
    faults: int = Field(description="Faulty cycles replayed in the last 24 hours")
    caught: int
    normal: int
    false_alarms: int
    cycles: list[RealCycle] = Field(description="The 40 newest cycles, oldest first")


STALE_AFTER = 15   # seconds without a new reading; the dashboard's status chip uses the same limit


class Health(BaseModel):
    status: Literal["ok", "stale", "waiting"] = Field(
        description=f"ok: a new reading within max_age seconds (default {STALE_AFTER}); stale: none since then; "
                    "waiting: no data yet")
    latest_reading: datetime | None
    seconds_since_reading: float | None


app = FastAPI(
    title="RoboTrack API",
    version="1.0",
    description="Read-only access to RoboTrack's live robot fleet: joint readings, model results, work orders, "
                "nightly checks and pipeline health, all simulated, plus a live replay of real robot data. Answers "
                "are refreshed every second.\n\nReal robot data: voraus-AD (J. T. Brockmann, M. Rudolph, "
                "B. Rosenhahn, B. Wandt, IEEE Transactions on Robotics, 2024), licensed CC BY-NC-SA 4.0; the "
                "results derived from it here are shared under the same license.",
    docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json",
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=[])


class Limiter:
    """A token bucket per visitor: RATE_BURST requests at once, refilled at RATE_PER_MINUTE."""

    def __init__(self, per_minute, burst):
        self.rate, self.burst = per_minute / 60, burst
        self.buckets = defaultdict(lambda: [burst, time.monotonic()])
        self.lock = threading.Lock()

    def allow(self, key):
        with self.lock:
            if len(self.buckets) > 10_000:   # forget idle visitors rather than grow without limit
                self.buckets.clear()
            tokens, last = self.buckets[key]
            now = time.monotonic()
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            allowed = tokens >= 1
            self.buckets[key] = [tokens - allowed, now]
            return allowed


limiter = Limiter(RATE_PER_MINUTE, RATE_BURST)


@app.middleware("http")
async def limit_visitors(request: Request, call_next):
    # Caddy, the only way in from the internet, sets X-Forwarded-For to the visitor's address. Requests without it
    # come from inside the server (the dashboard) and are not limited; it shares the one-second cache anyway.
    visitor = request.headers.get("x-forwarded-for")
    if visitor and not limiter.allow(visitor.split(",")[-1].strip()):
        return JSONResponse({"detail": "Too many requests. Answers only change once a second."}, status_code=429,
                            headers={"Retry-After": "2"})
    return await call_next(request)


_cache, _cache_lock = {}, threading.Lock()
log = logging.getLogger("robotrack.api")


def cached(name, query, *args):
    """Run a read-model query as the read-only user, sharing the answer for CACHE_SECONDS."""
    key = (name, *args)
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        with connect_db(reader=True) as db:
            value = query(db, *args)
    except Exception as error:   # database restarting or not set up yet; logged so a real bug is visible too
        log.warning("%s query failed: %s: %s", name, type(error).__name__, error)
        raise HTTPException(503, "Live data is unavailable right now.") from error
    with _cache_lock:
        _cache[key] = (time.monotonic(), value)
    return value


@app.get("/api", include_in_schema=False)
def index():
    return {"name": "RoboTrack API", "docs": "/api/docs",
            "endpoints": ["/api/fleet", "/api/robots/{robot_id}", "/api/work-orders", "/api/nightly-checks",
                          "/api/pipeline", "/api/real-robot", "/api/health"]}


@app.get("/api/fleet", response_model=Fleet, summary="Every joint's latest reading and model state")
def fleet():
    return cached("fleet", readmodel.fleet)


@app.get("/api/robots/{robot_id}", response_model=RobotDetail, summary="One joint's recent history")
def robot(robot_id: RobotId = Path(description="One of ROBOT-01 to ROBOT-04"),
          joint: JointId = Query("J2", description="J1 (base) to J6 (flange)"),
          minutes: int = Query(5, ge=1, le=30, description="Window in minutes, up to 30")):
    return cached("robot", readmodel.robot, robot_id, joint, minutes)


@app.get("/api/work-orders", response_model=WorkOrders, summary="Newest work orders and 7-day totals")
def work_orders():
    return cached("work_orders", readmodel.work_orders)


@app.get("/api/nightly-checks", response_model=NightlyChecks, summary="The last 7 nightly reports")
def nightly_checks():
    return cached("nightly", readmodel.nightly_checks)


@app.get("/api/pipeline", response_model=Pipeline, summary="Throughput and latency of the pipeline")
def pipeline():
    return cached("pipeline", readmodel.pipeline)


@app.get("/api/real-robot", response_model=RealRobot,
         summary="Real robot data (voraus-AD) replayed live, and how the detector is doing")
def real_robot():
    return cached("real_robot", readmodel.real_robot)


@app.get("/api/health", response_model=Health, summary="Whether live data is flowing")
def health(max_age: int = Query(STALE_AFTER, ge=1, le=3600,
                                description="Seconds without a new reading before the answer is stale. An uptime "
                                            "monitor sets this above the minute a deploy pauses the data.")):
    latest = cached("health", readmodel.health)["latest_reading"]
    if latest is None:
        return {"status": "waiting", "latest_reading": None, "seconds_since_reading": None}
    age = max(0.0, (datetime.now(timezone.utc) - latest).total_seconds())
    return {"status": "ok" if age <= max_age else "stale", "latest_reading": latest,
            "seconds_since_reading": round(age, 1)}
