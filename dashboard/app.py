"""RoboTrack: read-only live dashboard. No telemetry is generated here."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datetime import datetime, timezone

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from robotrack.analytics import ALARM_THRESHOLD, WARMUP
from robotrack.config import connect_db
from robotrack.generator import ROBOTS, JOINTS

st.set_page_config(page_title="RoboTrack | Fleet Intelligence", page_icon="⚙️", layout="wide")
st.markdown("""
<style>
.block-container {padding-top: 2rem; max-width: 1450px;}
[data-testid="stMetric"] {background: #172435; padding: 16px; border: 1px solid #2a3d50; border-radius: 12px;}
[data-testid="stMetricValue"] {font-variant-numeric: tabular-nums;}
.eyebrow {color:#50D5C1; letter-spacing:.18em; font-weight:700; font-size:.8rem;}
.subtle {color:#aab9ca; font-size:.95rem;}
</style>
<div class="eyebrow">ROBOTRACK / CONDITION MONITORING</div>
""", unsafe_allow_html=True)
st.title("Fleet intelligence", anchor=False)
st.markdown("Real-time joint telemetry and sequential vibration detection for a simulated industrial robot fleet.")
st.caption("SIMULATED EQUIPMENT · Apache Kafka → PostgreSQL → Streamlit · UTC timestamps")

with st.sidebar:
    st.header("Inspection controls", anchor=False)
    robot = st.selectbox("Robot", list(ROBOTS), format_func=lambda r: f"{r} · {ROBOTS[r]}", index=2)
    joint = st.selectbox("Joint", JOINTS, index=1)
    minutes = st.selectbox("History window", [2, 5, 10, 30], index=1, format_func=lambda m: f"{m} minutes")
    st.divider()
    st.markdown("**About the stream**")
    st.caption("24 joint readings per cycle. Separate consumers persist raw telemetry and derived metrics. Predictions use prior joint measurements and current mechanical load.")
    st.caption("Educational simulation; not a validated industrial safety or maintenance system.")


def frame(db, sql, params=()):
    return pd.DataFrame(db.execute(sql, params).fetchall())


def style(fig, y_title):
    fig.update_layout(
        template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        height=300, margin=dict(l=10, r=10, t=22, b=10),
        legend=dict(orientation="h", y=1.12, x=0),
        xaxis_title=None, yaxis_title=y_title,
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#2a3d50")
    return fig


@st.cache_data(ttl=4, show_spinner=False)
def event_counts():
    """(rows stored now, all-time events), shared by all viewers, at most every 4 s.

    All-time = stored rows + rows the retention service has pruned.
    """
    with connect_db() as db:
        stored = db.execute("SELECT count(*) AS n FROM robot_telemetry").fetchone()["n"]
        pruned = 0
        if db.execute("SELECT to_regclass('pipeline_totals') IS NOT NULL AS ok").fetchone()["ok"]:
            pruned = db.execute(
                "SELECT coalesce(sum(pruned_telemetry), 0) AS n FROM pipeline_totals"
            ).fetchone()["n"]
        return int(stored), int(stored + pruned)


@st.fragment(run_every=2)
def live():
    try:
        with connect_db() as db:
            summary = db.execute("""
                SELECT (SELECT max(timestamp) FROM robot_telemetry) AS latest,
                       (SELECT max(timestamp) FROM robot_analytics) AS latest_derived
            """).fetchone()
            summary["stored"], summary["total"] = event_counts()
            # Latest reading per joint, scanning only the newest 30 s so the
            # query stays fast after days of continuous streaming.
            fleet = frame(db, """
                SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, timestamp,
                    motor_temperature_c, torque_nm, power_w, vibration_mm_s
                FROM robot_telemetry
                WHERE timestamp >= %s::timestamptz - interval '30 seconds'
                ORDER BY robot_id, joint_id, timestamp DESC
            """, (summary["latest"],))
            states = frame(db, """
                SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, timestamp,
                    anomaly, anomaly_score, model_count
                FROM robot_analytics
                WHERE timestamp >= %s::timestamptz - interval '30 seconds'
                ORDER BY robot_id, joint_id, timestamp DESC
            """, (summary["latest_derived"],))
            telemetry = frame(db, """
                SELECT timestamp, joint_id, position_deg, velocity_deg_s, torque_nm, motor_temperature_c,
                       vibration_mm_s, power_w, simulated_fault
                FROM robot_telemetry
                WHERE robot_id = %s AND timestamp >= now() - (%s * interval '1 minute')
                ORDER BY timestamp DESC LIMIT 6000
            """, (robot, minutes))
            derived = frame(db, """
                SELECT timestamp, rolling_temperature_c, rolling_torque_nm, rolling_vibration_rms,
                       vibration_mm_s, expected_vibration, anomaly_score, anomaly, simulated_fault, model_count
                FROM robot_analytics
                WHERE robot_id = %s AND joint_id = %s AND timestamp >= now() - (%s * interval '1 minute')
                ORDER BY timestamp DESC LIMIT 1000
            """, (robot, joint, minutes))
    except Exception:
        st.error("Unable to read PostgreSQL. Check that the database and pipeline services are running.")
        return

    if fleet.empty or summary["latest"] is None:
        st.info("Waiting for the first Kafka events to reach PostgreSQL...")
        return

    age = max(0.0, (datetime.now(timezone.utc) - summary["latest"]).total_seconds())
    fresh = fleet[fleet.timestamp >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(seconds=15)]
    if age <= 15:
        st.success(f"LIVE · Last telemetry {age:.1f}s ago · Refreshing every 2s")
    else:
        st.warning(f"STALE · Last telemetry {age:.1f}s ago. The producer may be offline.")
    recent_states = states if states.empty else states[
        states.timestamp >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(seconds=15)
    ]
    alerts = 0 if recent_states.empty else int(recent_states.anomaly.sum())
    cols = st.columns(5)
    cols[0].metric("Events streamed", f"{summary['total']:,}",
                   help=f"All events since the pipeline started. {summary['stored']:,} raw rows are "
                        "currently stored in PostgreSQL; rows older than the retention window are pruned.")
    cols[1].metric("Active robots", f"{fresh.robot_id.nunique()} / {len(ROBOTS)}")
    cols[2].metric("Mean motor temp", f"{fleet.motor_temperature_c.mean():.1f} °C")
    cols[3].metric("Fleet power", f"{fleet.power_w.sum():.0f} W")
    cols[4].metric("Flagged joints", alerts)

    st.subheader("Fleet status", anchor=False)
    cards = st.columns(4)
    for c, (rid, task) in zip(cards, ROBOTS.items()):
        current = fresh[fresh.robot_id == rid]
        flags = recent_states[recent_states.robot_id == rid] if not recent_states.empty else recent_states
        with c.container(border=True):
            st.caption(task)
            st.markdown(f"**{rid}**")
            if len(current) < len(JOINTS):
                st.warning("Incomplete / stale")
            elif flags.empty or len(flags) < len(JOINTS) or flags.model_count.min() <= WARMUP:
                st.info("Calibrating")
            elif flags.anomaly.any():
                st.error("Anomaly detected")
            else:
                st.success("Normal")
            if not current.empty:
                st.caption(f"Max temp {current.motor_temperature_c.max():.1f} °C · {len(current)} joints")

    if telemetry.empty:
        st.info("No recent readings for this selection.")
        return
    telemetry = telemetry.sort_values("timestamp")
    selection = telemetry[telemetry.joint_id == joint]
    if selection.empty:
        st.info("Waiting for readings from the selected joint.")
        return

    st.subheader(f"{robot} / {joint} · Engineering telemetry", anchor=False)
    left, right = st.columns(2)
    with left:
        st.markdown("**Motor temperature**")
        fig = go.Figure(go.Scatter(x=selection.timestamp, y=selection.motor_temperature_c,
                                  name="Measured", line=dict(color="#50D5C1")))
        if not derived.empty:
            d = derived.sort_values("timestamp")
            fig.add_scatter(x=d.timestamp, y=d.rolling_temperature_c, name="20-sample mean",
                            line=dict(color="#F3B65D", dash="dash"))
        st.plotly_chart(style(fig, "°C"), use_container_width=True, key="thermal")
    with right:
        st.markdown("**Joint position over time**")
        fig = px.line(selection, x="timestamp", y="position_deg", color_discrete_sequence=["#84A9FF"])
        st.plotly_chart(style(fig, "Degrees"), use_container_width=True, key="motion")
    left, right = st.columns(2)
    with left:
        st.markdown("**Torque across joints**")
        averages = telemetry.groupby("joint_id", as_index=False).torque_nm.mean()
        fig = px.bar(averages, x="joint_id", y="torque_nm", color_discrete_sequence=["#50D5C1"])
        st.plotly_chart(style(fig, "Mean torque (N·m)"), use_container_width=True, key="torque")
    with right:
        st.markdown("**Measured vibration and rolling RMS**")
        fig = go.Figure(go.Scatter(x=selection.timestamp, y=selection.vibration_mm_s,
                                  name="Measured", line=dict(color="#84A9FF")))
        if not derived.empty:
            fig.add_scatter(x=d.timestamp, y=d.rolling_vibration_rms, name="20-sample RMS",
                            line=dict(color="#50D5C1", dash="dash"))
        st.plotly_chart(style(fig, "mm/s"), use_container_width=True, key="vibration")

    st.divider()
    st.subheader("Sequential anomaly detection", anchor=False)
    st.caption("Causal load-adjusted EWMA forecast with a one-sided cumulative residual score; the simulated fault label is used only for evaluation.")
    if derived.empty:
        st.info("Waiting for analytics consumer results.")
        return
    latest = d.iloc[-1]
    if latest.model_count <= WARMUP:
        st.info(f"Model warming up: {latest.model_count}/{WARMUP} observations.")
    elif latest.anomaly:
        st.error(f"Persistent vibration deviation detected on {robot} {joint}.")
    else:
        st.success(f"No current anomaly on {robot} {joint}.")
    left, right = st.columns(2)
    with left:
        st.markdown("**One-step vibration forecast**")
        fig = go.Figure()
        fig.add_scatter(x=d.timestamp, y=d.vibration_mm_s, name="Actual", line=dict(color="#84A9FF"))
        fig.add_scatter(x=d.timestamp, y=d.expected_vibration, name="Predicted", line=dict(color="#50D5C1", dash="dash"))
        anomaly = d[d.anomaly]
        fig.add_scatter(x=anomaly.timestamp, y=anomaly.vibration_mm_s, name="Flagged", mode="markers",
                        marker=dict(color="#FF827A", size=6))
        st.plotly_chart(style(fig, "mm/s"), use_container_width=True, key="forecast")
    with right:
        st.markdown("**Cumulative anomaly score**")
        fig = go.Figure(go.Scatter(x=d.timestamp, y=d.anomaly_score, name="Score",
                                  line=dict(color="#F3B65D")))
        fig.add_hline(y=ALARM_THRESHOLD, line_dash="dash", line_color="#FF827A",
                      annotation_text="Alert threshold")
        st.plotly_chart(style(fig, "Score"), use_container_width=True, key="score")
    st.markdown("**Latest derived results**")
    st.dataframe(d.sort_values("timestamp", ascending=False).head(15)[[
        "timestamp", "rolling_temperature_c", "rolling_torque_nm", "rolling_vibration_rms",
        "expected_vibration", "anomaly_score", "anomaly", "simulated_fault"
    ]], hide_index=True, use_container_width=True)
    st.markdown("**Latest raw readings**")
    st.dataframe(selection.sort_values("timestamp", ascending=False).head(15), hide_index=True, use_container_width=True)


live()
