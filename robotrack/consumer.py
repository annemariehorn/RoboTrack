"""At-least-once consumption: commit Kafka offset only after DB commit."""
import json
import logging
import signal
from confluent_kafka import Consumer, KafkaException
from robotrack.config import BOOTSTRAP, TOPIC, connect_db


def consume(group_id, handler, topic=TOPIC):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logger = logging.getLogger(group_id)
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    consumer = Consumer({
        "bootstrap.servers": BOOTSTRAP, "group.id": group_id,
        "auto.offset.reset": "earliest", "enable.auto.commit": False,
        "enable.auto.offset.store": False,
    })
    consumer.subscribe([topic])
    count = 0
    try:
        with connect_db() as db:
            while running:
                msg = consumer.poll(1.0)
                if msg is None:
                    continue
                if msg.error():
                    raise KafkaException(msg.error())
                event = json.loads(msg.value())
                if msg.key().decode() != event["robot_id"]:
                    raise ValueError("Unexpected Kafka message key")
                # A transaction per event avoids losing acknowledged rows.
                with db.transaction():
                    handler(db, event)
                consumer.commit(message=msg, asynchronous=False)
                count += 1
                if count % 24 == 0:
                    logger.info("Processed %d events", count)
    finally:
        consumer.close()
