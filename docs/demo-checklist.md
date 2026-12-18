# Assignment demonstration checklist

Use this list before submitting the GitHub repository and dashboard links on Canvas.

*Written for the December 2026 submission. The dashboard has since grown (maintenance work orders, a fault classifier, more KPIs and charts); every item below still holds.*

| Criterion | Evidence | Points |
|---|---|---:|
| Data source and producer | Generator emits 24 readings every 2 seconds with 15 named fields; producer logs successful writes | 15 |
| Kafka | robot-telemetry topic, four partitions, separate storage and analytics groups, README explains robot_id key | 15 |
| Database | Typed raw table and five-minute growth evidence in integration-run.jsonl | 15 |
| Stream processing | Separate analytics consumer inserts rolling metrics and detection results into robot_analytics | 20 |
| Streamlit | Five KPIs, six charts, persisted derived results, automatic two-second refresh; verify live public URL | 20 |
| Repository and README | Setup, architecture, source, key reasoning, results, no committed secrets | 5 |
| Sequential modeling | EWMA forecast and CUSUM; reproducible evaluation and limitations | 15 |

## Demonstrate it running

1. Start the entire stack using the README.
2. Open the dashboard; allow its telemetry count to increase without reloading.
3. Show the fleet's four robots, select ROBOT-03 / J2, and inspect temperature/motion/torque/vibration.
4. Explain that raw and analytics consumers independently read the same Kafka topic and persist two tables.
5. Wait for a simulated fault (one starts every few minutes at random) and open its work order in the Maintenance section; for a vibration fault, show the divergence between predicted and measured vibration and the rising cumulative score, and for lubrication loss show that only the classifier flags it.
6. Run the verification script uninterrupted for 305 seconds and show both counts increasing and matching.
7. Show model evaluation and explain that simulation assumptions and injected fault patterns limit generalization to real equipment.
8. Open https://robotrack.annemariehorn.com in a private browser window (no login or installation needed) and check that it keeps refreshing.
9. Place the same public dashboard URL at the top of README.md.
10. Submit both URLs; don't submit a local network URL.

The rubric totals 105 listed points; the assignment itself is marked out of 100. This checklist targets all listed criteria rather than assuming how the instructor applies bonus points.
