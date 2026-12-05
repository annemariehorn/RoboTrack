---
title: RoboTrack
emoji: 🤖
colorFrom: indigo
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: Live Kafka robot telemetry and anomaly detection
---

# RoboTrack

Real-time industrial robot monitoring: simulated joint telemetry streams through
Apache Kafka into PostgreSQL, a stream-processing consumer computes rolling
metrics and a sequential vibration anomaly score, and this Streamlit dashboard
shows it all live.

This Space runs the full pipeline in one container. It is deployed automatically
from GitHub: https://github.com/annemariehorn/RoboTrack

All readings are synthetic. After the Space wakes from sleep, the stream starts
fresh; the first events appear within about a minute.
