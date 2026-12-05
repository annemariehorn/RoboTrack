# Deploy RoboTrack

The public dashboard runs on a free Hugging Face Space, a hosted container with a public URL. The Space runs the whole pipeline (Kafka, PostgreSQL, the producer, both consumers and Streamlit), so the stream keeps running whether or not anyone has the page open.

## One-time setup (about 5 minutes)

1. Create a free account at https://huggingface.co/join. No credit card is needed.
2. Create an access token at https://huggingface.co/settings/tokens. Choose **Write** access. Copy it; it is shown once.
3. In the GitHub repository, open **Settings → Secrets and variables → Actions**.
   - **Secrets** tab → **New repository secret**: name `HF_TOKEN`, value = the token.
   - **Variables** tab → **New repository variable**: name `HF_SPACE`, value = `<your-hf-username>/robotrack`.
4. Open the **Actions** tab → **Deploy dashboard to Hugging Face** → **Run workflow**. The workflow creates the public Space if it does not exist and uploads the code.
5. Open `https://huggingface.co/spaces/<your-hf-username>/robotrack`. The first build takes about 5 minutes; the **Logs** button shows build and runtime output, with each service's lines prefixed by its name (`[producer]`, `[storage]`, `[analytics]`, `[kafka]`, `[dashboard]`).
6. When the dashboard shows **LIVE**, copy the direct app URL, `https://<your-hf-username>-robotrack.hf.space`, and put it at the top of `README.md` and in the Canvas submission.

After setup, every push to `main` that passes the tests redeploys automatically.

## How the Space runs the pipeline

- [deploy/space/Dockerfile](../deploy/space/Dockerfile) installs Java, PostgreSQL and the Python dependencies and copies Kafka 3.9.1 from the official `apache/kafka` image.
- [deploy/space/start.sh](../deploy/space/start.sh) starts PostgreSQL and creates the schema, starts Streamlit on port 7860, starts a single-node KRaft Kafka broker, creates the 4-partition `robot-telemetry` topic, and then starts the storage consumer, analytics consumer and producer. Each service restarts automatically if it exits.
- Kafka (9092/9093) and PostgreSQL (5432) listen only on `127.0.0.1` inside the container. A random database password is generated at first start.
- The `space-image` job in the test workflow builds this image, runs it, and checks that both tables grow for two minutes and that the dashboard renders.

## Limits of the free Space

- **Sleep:** a free Space sleeps after 48 hours with no visitors. Opening the URL wakes it (about 1–2 minutes), and the stream starts again from an empty database. Visit it shortly before grading or a demo to be sure it is awake.
- **Storage is temporary:** data is lost when the Space restarts. That is acceptable for a live demonstration; the README's recorded runs and `docs/` hold the evidence.
- **Resources:** the free tier (2 vCPU, 16 GB RAM) comfortably handles the default 12 events/s.

## Alternative: a VM with Docker Compose

Any Linux VM with Docker and about 4 GB RAM can run `docker compose up --build -d` from the README and expose port 8501 (preferably behind HTTPS). Keep Kafka and PostgreSQL off public ports. At the default rate the pipeline stores about 1 million rows per table per day, so plan disk space for a long-running demo.
