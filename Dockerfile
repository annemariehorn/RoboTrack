FROM python:3.12-slim AS base
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home --uid 10001 appuser

# Prefect server and the nightly flow: the same code plus Prefect, kept out of the pipeline image.
FROM base AS flows
COPY requirements-flows.txt .
RUN pip install --no-cache-dir -r requirements-flows.txt
RUN mkdir -p /home/appuser/.prefect && chown appuser /home/appuser/.prefect
ENV PREFECT_HOME=/home/appuser/.prefect
COPY . .
USER appuser

# Real-robot replay (voraus-AD): the same code plus pyarrow. The dataset goes in a volume at /data/voraus,
# never into the image.
FROM base AS realdata
COPY requirements-realdata.txt .
RUN pip install --no-cache-dir -r requirements-realdata.txt
RUN mkdir -p /data/voraus && chown appuser /data/voraus
COPY . .
USER appuser

# Pipeline services and the dashboard (the default target).
FROM base AS app
COPY . .
RUN python scripts/brand_streamlit.py
USER appuser
EXPOSE 8501
CMD ["streamlit", "run", "dashboard/app.py", "--server.address=0.0.0.0"]
