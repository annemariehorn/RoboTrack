"""Publish continuous telemetry to Kafka using the robot ID as message key."""
import json
import os
import random
import signal
import time
import logging
from confluent_kafka import Producer
from robotrack.config import BOOTSTRAP, TOPIC
from robotrack.generator import Simulator

logger = logging.getLogger(__name__)


def simulation_seed():
    """SIMULATION_SEED replays one simulation exactly. Unset, each start simulates a new fleet: new seeds start at
    10,000, clear of every seed used for training (1-10), tuning (901-903) and evaluation (908, 911-916)."""
    value = os.getenv("SIMULATION_SEED", "").strip()
    return int(value) if value else random.SystemRandom().randrange(10_000, 1_000_000)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    interval = float(os.getenv("EVENT_INTERVAL_SECONDS", "2"))
    robots = int(os.environ["ROBOT_COUNT"]) if os.getenv("ROBOT_COUNT") else None   # scale tests only
    seed = simulation_seed()
    logger.info("Simulation seed %d%s", seed, "" if os.getenv("SIMULATION_SEED", "").strip() else " (new for this run)")
    simulator = Simulator(seed, interval, robots)
    producer = Producer({
        "bootstrap.servers": BOOTSTRAP,
        "enable.idempotence": True,
        "acks": "all",
        "message.timeout.ms": 30000,
    })
    delivered = 0
    errors = []

    def report(error, message):
        nonlocal delivered
        if error:
            errors.append(str(error))
        else:
            delivered += 1

    try:
        while running:
            start = time.monotonic()
            for event in simulator.batch():
                producer.produce(
                    TOPIC, key=event.robot_id, value=json.dumps(event.as_dict()),
                    on_delivery=report,
                )
                producer.poll(0)
            outstanding = producer.flush(30)
            if outstanding or errors:
                raise RuntimeError(f"Kafka delivery failed: {errors}; pending={outstanding}")
            logger.info("Published %d total events to %s", delivered, TOPIC)
            time.sleep(max(0, interval - (time.monotonic() - start)))
    finally:
        producer.flush(10)


if __name__ == "__main__":
    main()
