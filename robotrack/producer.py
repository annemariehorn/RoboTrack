"""Publish continuous telemetry to Kafka using the robot ID as message key."""
import json
import os
import signal
import time
import logging
from confluent_kafka import Producer
from robotrack.config import BOOTSTRAP, TOPIC
from robotrack.generator import Simulator

logger = logging.getLogger(__name__)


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
    simulator = Simulator(int(os.getenv("SIMULATION_SEED", "706")), interval, robots)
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
