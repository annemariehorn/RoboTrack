# All-in-one image for the public Hugging Face Space.
# Runs the same services as docker-compose.yml (Kafka, PostgreSQL, producer,
# storage consumer, analytics consumer, Streamlit) inside one container,
# because a Space hosts a single container. Kafka and PostgreSQL listen on
# 127.0.0.1 only; the Streamlit dashboard on port 7860 is the only public port.
FROM apache/kafka:3.9.1 AS kafka

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    KAFKA_HOME=/opt/kafka \
    KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9092 \
    POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432 \
    POSTGRES_DB=robotrack POSTGRES_USER=robotrack \
    EVENT_INTERVAL_SECONDS=2 SIMULATION_SEED=706

RUN mkdir -p /usr/share/man/man1 \
    && apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless postgresql procps \
    && rm -rf /var/lib/apt/lists/*
COPY --from=kafka /opt/kafka /opt/kafka

# Hugging Face runs Space containers as uid 1000.
RUN useradd --create-home --uid 1000 user
WORKDIR /home/user/app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=user . .
USER user
ENV HOME=/home/user DATA_DIR=/home/user/data
EXPOSE 7860
CMD ["bash", "deploy/space/start.sh"]
