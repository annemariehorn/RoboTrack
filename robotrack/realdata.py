"""Live replay of real robot data (voraus-AD) through the pipeline, next to the simulated fleet.

    python -m robotrack.realdata prep       download, verify, summarise and fit the detector (once)
    python -m robotrack.realdata produce    replay held-out cycles to Kafka at their recorded pace
    python -m robotrack.realdata consume    score each cycle and store the result

prep repeats the offline study's main setting exactly (robotrack/voraus.py): per-cycle summaries, a normal model
re-baselined on confirmed-normal cycles, a Mahalanobis distance and a 99th-percentile threshold. The replay
only shows the held-out cycles (later normal cycles and every faulty one), so no cycle on the page was used
to fit the detector. Cycles are replayed in a fresh random order on each pass; each is scored on its own, so the
order doesn't change any result.

REAL_DATA_SOURCE chooses the data: voraus (the real file, default), fixture (small synthetic data with the
same columns, for CI) or off. The dataset is CC BY-NC-SA 4.0: it lives in a Docker volume, never in the
repository or an image.
"""
import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from robotrack import voraus

REAL_TOPIC = "real-robot-cycles"
REAL_GROUP = "robotrack-real-v1"
ROBOT_ID = "REAL-01"
PREP_VERSION = 1                    # bump when the summaries or detector change, so prep runs again
DATA_DIR = Path(os.getenv("REAL_DATA_DIR", "/data/voraus"))
SOURCE = os.getenv("REAL_DATA_SOURCE", "voraus")
SESSION_NAMES = {voraus.TRAIN_VARIANT: "PRE_A", **voraus.SESSIONS}

log = logging.getLogger("realdata")


def paths(data_dir=DATA_DIR):
    return {"dataset": data_dir / "voraus-ad-dataset-100hz.parquet", "fixture": data_dir / "fixture.parquet",
            "replay": data_dir / "replay.csv", "detector": data_dir / "detector.npz", "ready": data_dir / "ready.json"}


def label(category):
    return "Normal" if category == voraus.NORMAL else voraus.FAULTS[int(category)]


def make_fixture(path, seed=0):
    """Small synthetic stand-in with the dataset's columns: 2-second cycles, normal sessions and every fault."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    rng = np.random.default_rng(seed)
    plan = [(voraus.TRAIN_VARIANT, voraus.NORMAL, 120)] + [(v, voraus.NORMAL, 30) for v in voraus.SESSIONS]
    plan += [(100 + k, k, 6) for k in voraus.FAULTS]
    columns = {name: [] for name in ("sample", "anomaly", "category", "setting", "io_current", "robot_current",
                                     "robot_voltage")}
    columns |= {f"{s}_{j}": [] for s in voraus.JOINT_SIGNALS for j in range(1, 7)}
    sample, n = 0, 200
    t = np.linspace(0, 2 * np.pi, n)
    for variant, category, cycles in plan:
        for _ in range(cycles):
            fault = category != voraus.NORMAL
            for name, value in (("sample", sample), ("anomaly", fault), ("category", category), ("setting", variant)):
                columns[name].append(np.full(n, value))
            columns["io_current"].append(rng.normal(0.2, 0.01, n))
            columns["robot_current"].append(rng.normal(3, 0.05, n))
            columns["robot_voltage"].append(np.full(n, 48.0))
            for j in range(1, 7):
                v = np.sin(t + j) + rng.normal(0, 0.02, n)
                torque = 5 * np.cos(t + j) + rng.normal(0, 0.1, n) + (3.0 if fault and j == 1 + category % 6 else 0)
                signals = {"motor_torque": torque * 1.05, "torque_sensor_a": torque, "computed_torque": torque * 0.98,
                           "joint_velocity": v, "power_motor_el": np.abs(torque * v) + 2, "power_motor_mech": np.abs(torque * v),
                           "motor_id": rng.normal(0, 0.01, n), "target_position": np.cumsum(v) * 0.01,
                           "joint_position": np.cumsum(v) * 0.01 + rng.normal(0, 1e-4, n)}
                for s, values in signals.items():
                    columns[f"{s}_{j}"].append(values)
            sample += 1
    table = pa.table({k: np.concatenate(v) for k, v in columns.items()})
    pq.write_table(table, path)
    return path


def prep(source=SOURCE, data_dir=DATA_DIR):
    """Make replay.csv (held-out cycles with their summaries) and detector.npz. Skips work already done."""
    p = paths(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    if p["ready"].exists():
        ready = json.loads(p["ready"].read_text())
        if ready.get("version") == PREP_VERSION and ready.get("source") == source:
            log.info("Real-robot data already prepared (%s cycles to replay)", ready["replay_cycles"])
            return ready
    if source == "voraus":
        log.info("Downloading and verifying voraus-AD (1.1 GB, resumes if interrupted)")
        dataset = voraus.download(p["dataset"])
    elif source == "fixture":
        dataset = make_fixture(p["fixture"])
    else:
        raise ValueError(f"unknown REAL_DATA_SOURCE {source!r}")
    log.info("Summarising each cycle")
    cycles = voraus.summarise(dataset)
    detector, evaluation = voraus.fit_detector(cycles)
    voraus.save_detector(detector, p["detector"])
    replay = evaluation[["sample", "variant", "category", "anomaly", *detector["columns"]]].copy()
    replay.to_csv(p["replay"], index=False)
    ready = {"version": PREP_VERSION, "source": source, "replay_cycles": len(replay),
             "threshold": detector["threshold"].item(),
             "detector_id": hashlib.sha256(p["detector"].read_bytes()).hexdigest()[:12],
             "prepared_at": datetime.now(timezone.utc).isoformat()}
    p["ready"].write_text(json.dumps(ready))
    log.info("Prepared %d held-out cycles; alarm threshold %.1f", len(replay), ready["threshold"])
    return ready


def cycle_message(row, replay_id, seq, columns, duration_column="duration_s"):
    """One recorded cycle as a Kafka message. The label is stored for scoring only, never used by the detector."""
    return {"robot_id": ROBOT_ID, "replay_id": replay_id, "seq": seq, "sample": int(row["sample"]),
            "session": SESSION_NAMES.get(int(row["variant"]), "fault run"), "category": int(row["category"]),
            "label": label(row["category"]), "anomaly": bool(row["anomaly"]),
            "duration_s": float(row[duration_column]),
            "summaries": {c: float(row[c]) for c in columns},
            "published_at": datetime.now(timezone.utc).isoformat()}


def replay_order(n, loop, seed=706):
    return np.random.default_rng([seed, loop]).permutation(n)


def produce(data_dir=DATA_DIR):
    from confluent_kafka import Producer
    from robotrack.config import BOOTSTRAP

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Prepare in a child process, so the memory the dataset needs is returned before the replay starts.
    while running and subprocess.run([sys.executable, "-m", "robotrack.realdata", "prep"]).returncode != 0:
        log.warning("Preparing the real-robot data failed; retrying in 10 minutes")
        for _ in range(600):
            if not running:
                return
            time.sleep(1)
    p = paths(data_dir)
    replay = pd.read_csv(p["replay"])
    columns = [str(c) for c in voraus.load_detector(p["detector"])["columns"]]
    speed = float(os.getenv("REAL_DATA_SPEED", "1"))   # >1 replays faster than recorded (CI only)
    producer = Producer({"bootstrap.servers": BOOTSTRAP, "enable.idempotence": True, "acks": "all"})
    replay_id, seq, loop = str(uuid.uuid4()), 0, 0
    log.info("Replaying %d held-out cycles to %s (replay %s)", len(replay), REAL_TOPIC, replay_id)
    while running:
        for i in replay_order(len(replay), loop):
            if not running:
                break
            row = replay.iloc[int(i)]
            started = time.monotonic()
            message = cycle_message(row, replay_id, seq, columns)
            producer.produce(REAL_TOPIC, key=ROBOT_ID, value=json.dumps(message))
            if producer.flush(30):
                raise RuntimeError("Kafka delivery failed")
            seq += 1
            time.sleep(max(0.0, message["duration_s"] / speed - (time.monotonic() - started)))
        loop += 1


def store(db, event, detector, detector_id):
    """Score one cycle and keep the result (idempotent on replay and sequence number)."""
    score, worst, deviation = voraus.score_cycle(detector, event["summaries"])
    db.execute(
        """INSERT INTO real_robot_cycles (replay_id, seq, sample, session, label, anomaly, duration_s, score,
               threshold, flagged, top_summary, top_deviation, detector_id, published_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (replay_id, seq) DO NOTHING""",
        (event["replay_id"], event["seq"], event["sample"], event["session"], event["label"], event["anomaly"],
         event["duration_s"], score, detector["threshold"], score > detector["threshold"],
         voraus.summary_label(worst), deviation, detector_id, event["published_at"]))


def consume(data_dir=DATA_DIR):
    from robotrack.config import connect_db
    from robotrack.consumer import consume as consume_topic
    from robotrack.schema import ensure

    p = paths(data_dir)
    while not p["ready"].exists():   # the producer prepares the data; wait for it
        log.info("Waiting for the real-robot data to be prepared")
        time.sleep(15)
    detector = voraus.load_detector(p["detector"])
    detector_id = json.loads(p["ready"].read_text())["detector_id"]
    with connect_db() as db:
        ensure(db)
    consume_topic(REAL_GROUP, lambda db, event: store(db, event, detector, detector_id), topic=REAL_TOPIC)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if SOURCE == "off" and command in ("produce", "consume"):
        log.info("REAL_DATA_SOURCE=off: the real-robot replay is disabled")
        signal.pause()   # idle until stopped, so the container doesn't restart in a loop
        return
    {"prep": prep, "produce": produce, "consume": consume}[command]()


if __name__ == "__main__":
    main()
