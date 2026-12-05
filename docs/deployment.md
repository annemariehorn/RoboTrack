# Deploy RoboTrack

The project is designed for a Linux VM or a container platform that supports a continuously running multi-container stack, persistent disks, and private networking. The public URL must reach the actual Streamlit application and both Kafka consumers must continue operating even if no browser is open.

## Single-VM deployment

This is the simplest architecture for the assignment: one VM with Docker Compose, approximately 4 GB RAM or more, a persistent disk, and a public address. A public hostname with HTTPS is recommended for the portfolio. A provider's free credits may cover some or all charges; confirm limits and costs before provisioning.

1. Provision an Ubuntu Linux VM and install Docker Engine with its Compose plugin using Docker's official installation guide: https://docs.docker.com/engine/install/ubuntu/
2. Clone the repository onto the VM and create the private .env with a generated password, as in the README. Do not upload .env to GitHub.
3. Start services with `docker compose up --build -d`.
4. Verify `docker compose ps` and `docker compose exec -T analytics python -m scripts.verify_pipeline`.
5. Allow inbound access to TCP 8501 for the public dashboard (or place an HTTPS reverse proxy in front of Streamlit). Kafka and PostgreSQL are **not** mapped to public host ports. Restrict administrative access to trusted IPs or the provider's secure console. Do not expose shell/database credentials.
6. Open the public URL from an external browser and check that the event total and derived charts grow without manual reload. Add the exact verified URL at the top of README.md.
7. Keep the VM running through grading. For a portfolio, consider a stable DNS name, HTTPS, budget alerts, and automated retention before keeping it continuously online.

## Streamlit Community Cloud caveat

Deploying only the dashboard through a frontend host is insufficient. The Kafka broker, simulation producer, two consumers and PostgreSQL need always-on infrastructure reachable by Streamlit. Do not run a private simulation inside the public dashboard as a substitute for Kafka.

## Cost and disk maintenance

At the default rate, the pipeline creates about 1,036,800 rows per day in each table. Kafka retains records for 24h by default; PostgreSQL retains all written events. Check disk capacity periodically and configure retention based on deployment requirements. Do not delete data before demonstrating the assignment. For a long-running public demonstration, consider a larger sampling interval, time-partitioned tables and automated removal of old partitions. Keep sufficient history for the 20-sample processing window.

When updating the application, pull the new code, then run `docker compose up --build -d`. Do not remove the named data volumes unless intentionally resetting the demo.
