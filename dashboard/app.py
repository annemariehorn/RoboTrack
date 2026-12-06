"""RoboTrack: read-only live dashboard. No telemetry is generated here."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import base64
from datetime import datetime, timezone
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from robotrack.analytics import ALARM_THRESHOLD, WARMUP
from robotrack.config import connect_db
from robotrack.generator import ROBOTS, JOINTS

REPO_URL = "https://github.com/annemariehorn/RoboTrack"
ASSETS = Path(__file__).resolve().parent / "assets"

# Palette: near-black surfaces with one yellow accent.
BG, PANEL, CARD, LINE = "#0B0B0B", "#121212", "#161616", "#242424"
TEXT, MUTED, FAINT = "#F2F2EE", "#9A9A92", "#5F5F59"
ACCENT, ACCENT_SOFT = "#E8E145", "rgba(232, 225, 69, 0.38)"
GOOD, BAD, WARN = "#5BD67D", "#FF6B5E", "#E8B145"
GRID = "rgba(255, 255, 255, 0.07)"
FONT = "Manrope, Inter, system-ui, sans-serif"

st.set_page_config(page_title="RoboTrack | Fleet Intelligence", page_icon="⚙️", layout="wide",
                   initial_sidebar_state="collapsed")


@st.cache_resource
def font_face():
    """Manrope (SIL OFL) bundled in the repo, so visitors' browsers make no third-party requests."""
    data = base64.b64encode((ASSETS / "manrope-latin-wght-normal.woff2").read_bytes()).decode()
    return (f"@font-face {{font-family: 'Manrope'; font-style: normal; font-weight: 200 800; "
            f"font-display: swap; src: url(data:font/woff2;base64,{data}) format('woff2');}}")


st.markdown(f"""
<style>
{font_face()}
.stApp {{background: {BG};}}
.stApp, .stApp p, .stApp span, .stApp div, .stApp label, .stApp button, .stApp h1, .stApp h2,
.stApp h3, .stApp h4 {{font-family: {FONT};}}
.stApp [data-testid="stIconMaterial"] {{font-family: 'Material Symbols Rounded';}}
[data-testid="stHeader"] {{background: transparent;}}
[data-testid="stDecoration"] {{display: none;}}
/* Visitors do not need Streamlit's running indicator, Stop button or menu (it can switch to light theme). */
[data-testid="stToolbar"], [data-testid="stStatusWidget"] {{display: none !important;}}
.block-container {{padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1480px;}}

/* Top bar */
.rt-nav {{display: flex; align-items: center; justify-content: space-between; padding: 6px 4px 22px;}}
.rt-brand {{display: flex; align-items: center; gap: 12px;}}
.rt-word {{font-weight: 800; letter-spacing: .14em; font-size: 1.02rem; color: {TEXT}; line-height: 1.05;}}
.rt-word small {{display: block; font-weight: 500; letter-spacing: .02em; font-size: .74rem; color: {MUTED};
  margin-top: 3px;}}
.rt-actions {{display: flex; gap: 10px; align-items: center;}}
.rt-chip {{border: 1px solid {LINE}; color: {MUTED}; border-radius: 999px; padding: 6px 13px;
  font-size: .8rem;}}
.rt-btn {{border: 1px solid #3A3A36; color: {TEXT} !important; border-radius: 999px; padding: 7px 15px;
  font-size: .82rem; font-weight: 600; text-decoration: none !important;}}
.rt-btn:hover {{border-color: {ACCENT}; color: {ACCENT} !important;}}

/* Panels */
.st-key-panel_kpi, .st-key-panel_fleet, .st-key-panel_viz {{background: {PANEL}; border: 1px solid {LINE};
  border-radius: 22px; padding: 22px 24px 24px; margin-bottom: 18px;}}
.rt-panel-title {{font-size: 1.18rem; font-weight: 700; color: {TEXT}; margin: 0;}}
.rt-section {{font-size: .92rem; font-weight: 600; color: #D8D8D0; margin: 4px 0 2px;}}
.rt-sub {{font-size: .8rem; color: {MUTED};}}

/* KPI cards */
[data-testid="stMetric"] {{background: linear-gradient(150deg, #2A2910 0%, #1B1A0D 100%);
  border: 1px solid #3B3919; border-radius: 16px; padding: 16px 18px 14px; min-height: 132px;}}
.st-key-kpi_condition [data-testid="stMetric"] {{background: linear-gradient(150deg, #1F1F1F 0%, #171717 100%);
  border-color: #2C2C2C;}}
[data-testid="stMetricLabel"] p {{font-size: .9rem !important; color: #E3E3DB; font-weight: 500;}}
[data-testid="stMetricLabel"] [data-testid="stIconMaterial"] {{color: {ACCENT}; font-size: 1.35rem;
  display: block; margin-bottom: 10px;}}
[data-testid="stMetricValue"] {{font-size: 2.15rem !important; font-weight: 700; color: {TEXT};
  font-variant-numeric: tabular-nums; letter-spacing: -.01em;}}
[data-testid="stMetricDelta"] {{font-size: .76rem !important;}}
[data-testid="stMetricDelta"] div {{color: inherit;}}

/* Live pill */
.rt-live {{display: inline-flex; align-items: center; gap: 8px; border-radius: 999px; padding: 6px 13px;
  font-size: .8rem; font-weight: 600; float: right;}}
.rt-live i {{width: 8px; height: 8px; border-radius: 50%; display: inline-block;}}
.rt-live.ok {{background: rgba(91, 214, 125, .10); color: {GOOD}; border: 1px solid rgba(91, 214, 125, .28);}}
.rt-live.ok i {{background: {GOOD}; box-shadow: 0 0 0 4px rgba(91, 214, 125, .15);}}
.rt-live.stale {{background: rgba(232, 177, 69, .10); color: {WARN}; border: 1px solid rgba(232, 177, 69, .3);}}
.rt-live.stale i {{background: {WARN};}}

/* Robot cards */
.rt-robot {{background: {CARD}; border: 1px solid {LINE}; border-radius: 16px; padding: 16px 18px;}}
.rt-robot.sel {{border-color: rgba(232, 225, 69, .55); box-shadow: 0 0 0 1px rgba(232, 225, 69, .18) inset;}}
.rt-robot-top {{display: flex; justify-content: space-between; align-items: center;}}
.rt-robot-id {{font-weight: 700; color: {TEXT}; letter-spacing: .02em;}}
.rt-robot-task {{color: {MUTED}; font-size: .82rem; margin: 2px 0 14px;}}
.rt-row {{display: flex; justify-content: space-between; font-size: .8rem; color: {MUTED}; padding: 3px 0;}}
.rt-row b {{color: #E3E3DB; font-weight: 600;}}
.rt-pill {{display: inline-flex; align-items: center; gap: 6px; border-radius: 999px; padding: 3px 10px;
  font-size: .74rem; font-weight: 600;}}
.rt-pill i {{width: 6px; height: 6px; border-radius: 50%; display: inline-block; background: currentColor;}}
.rt-pill.good {{color: {GOOD}; background: rgba(91, 214, 125, .10);}}
.rt-pill.bad {{color: {BAD}; background: rgba(255, 107, 94, .12);}}
.rt-pill.warn {{color: {ACCENT}; background: rgba(232, 225, 69, .10);}}
.rt-pill.idle {{color: {MUTED}; background: rgba(255, 255, 255, .06);}}

/* Chart cards */
[class*="st-key-card_"] {{background: {CARD}; border: 1px solid {LINE}; border-radius: 18px;
  padding: 14px 0 4px; overflow: hidden;}}
.rt-card-title {{display: flex; justify-content: space-between; align-items: baseline; gap: 12px;
  padding: 0 18px;}}
.rt-card-title b {{font-size: .98rem; color: {TEXT}; font-weight: 650;}}
.rt-card-title span {{font-size: .74rem; color: {MUTED};}}
.rt-banner {{display: flex; align-items: center; gap: 10px; border-radius: 12px; padding: 11px 15px;
  font-size: .86rem; font-weight: 600; margin: 4px 0 6px;}}
.rt-banner.good {{background: rgba(91, 214, 125, .08); color: {GOOD}; border: 1px solid rgba(91, 214, 125, .22);}}
.rt-banner.bad {{background: rgba(255, 107, 94, .10); color: {BAD}; border: 1px solid rgba(255, 107, 94, .3);}}
.rt-banner.idle {{background: rgba(255, 255, 255, .04); color: {MUTED}; border: 1px solid {LINE};}}

/* Filter pills */
[data-testid="stButtonGroup"] button {{border-radius: 999px !important; font-size: .8rem;}}
.st-key-filters label p {{font-size: .74rem !important; color: {MUTED};}}

[data-testid="stExpander"] details {{background: {CARD}; border: 1px solid {LINE}; border-radius: 16px;}}
@media (max-width: 720px) {{
  .rt-nav {{flex-wrap: wrap; gap: 14px; padding-bottom: 16px;}}
  .rt-chip {{display: none;}}
  .st-key-panel_kpi, .st-key-panel_fleet, .st-key-panel_viz {{padding: 16px 14px 18px; border-radius: 18px;}}
  [data-testid="stMetricValue"] {{font-size: 1.9rem !important;}}
}}
.rt-footer {{color: {FAINT}; font-size: .78rem; text-align: center; padding-top: 10px;}}
.rt-footer a {{color: {MUTED} !important;}}
</style>
""", unsafe_allow_html=True)

LOGO = f"""<svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
<path d="M18 2.5 31.5 10.25v15.5L18 33.5 4.5 25.75v-15.5Z" fill="none" stroke="{ACCENT}" stroke-width="3"
 stroke-linejoin="round"/><circle cx="18" cy="18" r="4.6" fill="{ACCENT}"/>
<path d="M18 13.4V8.6M22 20.3l4.1 2.4M14 20.3l-4.1 2.4" stroke="{ACCENT}" stroke-width="2.2"
 stroke-linecap="round"/></svg>"""

st.markdown(f"""
<div class="rt-nav">
  <div class="rt-brand">{LOGO}<div class="rt-word">ROBOTRACK<small>Fleet condition monitoring</small></div></div>
  <div class="rt-actions">
    <span class="rt-chip">Simulated fleet · Apache Kafka → PostgreSQL</span>
    <span class="rt-chip">UTC</span>
    <a class="rt-btn" href="{REPO_URL}" target="_blank" rel="noopener">View source ↗</a>
  </div>
</div>
""", unsafe_allow_html=True)


def frame(db, sql, params=()):
    return pd.DataFrame(db.execute(sql, params).fetchall())


def style(fig, y_title=None, height=270):
    fig.update_layout(
        template=None, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=height,
        margin=dict(l=52, r=18, t=12, b=30), font=dict(family=FONT, size=12, color=MUTED),
        legend=dict(orientation="h", x=0, y=-0.16, yanchor="top", font=dict(size=11, color=MUTED),
                    bgcolor="rgba(0,0,0,0)"),
        hovermode="x unified",
        hoverlabel=dict(bgcolor="#1C1C1C", bordercolor="#333333", font=dict(family=FONT, color=TEXT)),
    )
    axis = dict(showgrid=True, gridcolor=GRID, griddash="dot", zeroline=False, showline=False,
                tickfont=dict(color=MUTED, size=11))
    fig.update_xaxes(**axis, title=None, automargin=True)
    fig.update_yaxes(**axis, automargin=True, title=dict(text=y_title, font=dict(size=11, color=MUTED),
                                                         standoff=6))
    return fig


def gradient(alpha=0.38):
    return dict(type="vertical", colorscale=[[0, "rgba(232,225,69,0)"], [1, f"rgba(232,225,69,{alpha})"]])


def chart(fig, key):
    st.plotly_chart(fig, use_container_width=True, theme=None, key=key, config={"displayModeBar": False})


def card(name, title, note=""):
    box = st.container(key=f"card_{name}")
    box.markdown(f'<div class="rt-card-title"><b>{escape(title)}</b><span>{escape(note)}</span></div>',
                 unsafe_allow_html=True)
    return box


def pct(now, before):
    return None if not before else f"{(now - before) / before * 100:+.1f}% vs 5 min ago"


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


def selected(key, default):
    value = st.session_state.get(key)
    return default if value is None else value


@st.fragment(run_every=2)
def overview():
    """KPI cards and robot status. Only the newest seconds of each table are scanned."""
    try:
        with connect_db() as db:
            summary = db.execute("""
                SELECT (SELECT max(timestamp) FROM robot_telemetry) AS latest,
                       (SELECT max(timestamp) FROM robot_analytics) AS latest_derived
            """).fetchone()
            summary["stored"], summary["total"] = event_counts()
            fleet = frame(db, """
                SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, timestamp,
                    motor_temperature_c, torque_nm, power_w, vibration_mm_s
                FROM robot_telemetry
                WHERE timestamp >= %s::timestamptz - interval '30 seconds'
                ORDER BY robot_id, joint_id, timestamp DESC
            """, (summary["latest"],))
            earlier = frame(db, """
                SELECT DISTINCT ON (robot_id, joint_id) motor_temperature_c, power_w
                FROM robot_telemetry
                WHERE timestamp BETWEEN %s::timestamptz - interval '5 minutes 30 seconds'
                                    AND %s::timestamptz - interval '5 minutes'
                ORDER BY robot_id, joint_id, timestamp DESC
            """, (summary["latest"], summary["latest"]))
            last_minute = db.execute(
                "SELECT count(*) AS n FROM robot_telemetry WHERE timestamp > %s::timestamptz - interval '1 minute'",
                (summary["latest"],),
            ).fetchone()["n"]
            states = frame(db, """
                SELECT DISTINCT ON (robot_id, joint_id) robot_id, joint_id, timestamp,
                    anomaly, anomaly_score, model_count
                FROM robot_analytics
                WHERE timestamp >= %s::timestamptz - interval '30 seconds'
                ORDER BY robot_id, joint_id, timestamp DESC
            """, (summary["latest_derived"],))
    except Exception:
        st.error("Unable to read PostgreSQL. Check that the database and pipeline services are running.")
        return

    with st.container(key="panel_kpi"):
        head, status = st.columns([3, 2], vertical_alignment="center")
        head.markdown('<p class="rt-panel-title">Fleet overview</p>', unsafe_allow_html=True)
        if fleet.empty or summary["latest"] is None:
            st.info("Waiting for the first Kafka events to reach PostgreSQL...")
            return
        age = max(0.0, (datetime.now(timezone.utc) - summary["latest"]).total_seconds())
        if age <= 15:
            status.markdown(f'<span class="rt-live ok"><i></i>LIVE · updated {age:.1f}s ago</span>',
                            unsafe_allow_html=True)
        else:
            status.markdown(f'<span class="rt-live stale"><i></i>STALE · last data {age:.0f}s ago</span>',
                            unsafe_allow_html=True)

        now_utc = pd.Timestamp.now(tz="UTC")
        fresh = fleet[fleet.timestamp >= now_utc - pd.Timedelta(seconds=15)]
        recent = states if states.empty else states[states.timestamp >= now_utc - pd.Timedelta(seconds=15)]
        alerts = 0 if recent.empty else int(recent.anomaly.sum())
        temp_now, power_now = fleet.motor_temperature_c.mean(), fleet.power_w.sum()
        temp_before = None if earlier.empty else earlier.motor_temperature_c.mean()
        power_before = None if earlier.empty else earlier.power_w.sum()

        left, right = st.columns([3, 2], gap="large")
        with left:
            st.markdown('<p class="rt-section">Fleet KPIs</p>', unsafe_allow_html=True)
            with st.container(key="kpi_fleet"):
                a, b, c = st.columns(3)
                a.metric(":material/stacked_line_chart: Events streamed", f"{summary['total']:,}",
                         delta=f"+{last_minute:,} last minute",
                         help=f"All events since the pipeline started. {summary['stored']:,} raw rows are "
                              "currently stored in PostgreSQL; rows older than the retention window are pruned.")
                b.metric(":material/precision_manufacturing: Active robots",
                         f"{fresh.robot_id.nunique()} / {len(ROBOTS)}",
                         help="Robots that reported all joints in the last 15 seconds.")
                c.metric(":material/bolt: Fleet power", f"{power_now:,.0f} W",
                         delta=pct(power_now, power_before), delta_color="off",
                         help="Estimated electrical power of all 24 joints, from the latest readings.")
        with right:
            st.markdown('<p class="rt-section">Condition KPIs</p>', unsafe_allow_html=True)
            with st.container(key="kpi_condition"):
                d, e = st.columns(2)
                d.metric(":material/device_thermostat: Mean motor temp", f"{temp_now:.1f} °C",
                         delta=None if temp_before is None else f"{temp_now - temp_before:+.1f} °C vs 5 min ago",
                         delta_color="inverse")
                e.metric(":material/vibration: Flagged joints", f"{alerts} / {len(ROBOTS) * len(JOINTS)}",
                         help="Joints whose cumulative vibration anomaly score is above the alert threshold.")

    chosen = selected("f_robot", "ROBOT-03")
    with st.container(key="panel_fleet"):
        st.markdown('<p class="rt-panel-title">Fleet status</p>', unsafe_allow_html=True)
        for column, (rid, task) in zip(st.columns(4), ROBOTS.items()):
            current = fresh[fresh.robot_id == rid]
            flags = recent[recent.robot_id == rid] if not recent.empty else recent
            if len(current) < len(JOINTS):
                pill = '<span class="rt-pill idle"><i></i>Stale</span>'
            elif flags.empty or len(flags) < len(JOINTS) or flags.model_count.min() <= WARMUP:
                pill = '<span class="rt-pill warn"><i></i>Calibrating</span>'
            elif flags.anomaly.any():
                pill = '<span class="rt-pill bad"><i></i>Anomaly</span>'
            else:
                pill = '<span class="rt-pill good"><i></i>Normal</span>'
            max_temp = f"{current.motor_temperature_c.max():.1f} °C" if not current.empty else "–"
            power = f"{current.power_w.sum():.0f} W" if not current.empty else "–"
            column.markdown(f"""
<div class="rt-robot{' sel' if rid == chosen else ''}">
  <div class="rt-robot-top"><span class="rt-robot-id">{rid}</span>{pill}</div>
  <div class="rt-robot-task">{escape(task)}</div>
  <div class="rt-row"><span>Max motor temp</span><b>{max_temp}</b></div>
  <div class="rt-row"><span>Power</span><b>{power}</b></div>
  <div class="rt-row"><span>Joints reporting</span><b>{len(current)} / {len(JOINTS)}</b></div>
</div>""", unsafe_allow_html=True)


@st.fragment(run_every=2)
def visuals(robot, joint, minutes):
    try:
        with connect_db() as db:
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
        st.error("Unable to read PostgreSQL.")
        return
    if telemetry.empty:
        st.info("No recent readings for this selection.")
        return
    telemetry = telemetry.sort_values("timestamp")
    selection = telemetry[telemetry.joint_id == joint]
    if selection.empty:
        st.info("Waiting for readings from the selected joint.")
        return
    d = derived.sort_values("timestamp") if not derived.empty else derived

    st.markdown(f'<p class="rt-section">Engineering telemetry · {robot} / {joint}</p>', unsafe_allow_html=True)
    left, right = st.columns(2)
    with left:
        with card("temp", "Motor temperature", "°C"):
            temps = list(selection.motor_temperature_c) + ([] if d.empty else list(d.rolling_temperature_c))
            floor = min(temps) - 0.6
            fig = go.Figure()
            fig.add_scatter(x=selection.timestamp, y=[floor] * len(selection), mode="lines", line=dict(width=0),
                            hoverinfo="skip", showlegend=False)
            fig.add_scatter(x=selection.timestamp, y=selection.motor_temperature_c, name="Measured",
                            mode="lines", line=dict(color=ACCENT, width=2.4, shape="spline"),
                            fill="tonexty", fillgradient=gradient())
            if not d.empty:
                fig.add_scatter(x=d.timestamp, y=d.rolling_temperature_c, name="20-sample mean", mode="lines",
                                line=dict(color="rgba(255,255,255,0.75)", width=1.6, dash="dot"))
            chart(style(fig, "°C"), "thermal")
    with right:
        with card("motion", "Joint position", "degrees"):
            fig = go.Figure(go.Scatter(x=selection.timestamp, y=selection.position_deg, name="Position",
                                       mode="lines", line=dict(color="rgba(255,255,255,0.85)", width=1.8,
                                                               shape="spline"),
                                       fill="tozeroy", fillcolor="rgba(255,255,255,0.05)"))
            fig.update_layout(showlegend=False)
            chart(style(fig, "Degrees"), "motion")
    left, right = st.columns(2)
    with left:
        with card("torque", "Torque across joints", f"mean, last {minutes} min"):
            averages = telemetry.groupby("joint_id", as_index=False).torque_nm.mean()
            colors = [ACCENT if j == joint else "rgba(255,255,255,0.22)" for j in averages.joint_id]
            fig = go.Figure(go.Bar(x=averages.joint_id, y=averages.torque_nm, marker=dict(color=colors,
                                   cornerradius=6), width=0.55, texttemplate="%{y:.0f}", textposition="outside",
                                   textfont=dict(color=MUTED, size=11), name="Mean torque",
                                   hovertemplate="%{x}: %{y:.1f} N·m<extra></extra>"))
            fig.update_layout(showlegend=False, hovermode="closest")
            fig.update_yaxes(range=[0, averages.torque_nm.max() * 1.18])
            chart(style(fig, "N·m"), "torque")
    with right:
        with card("vibration", "Vibration and rolling RMS", "mm/s · 10 s bars"):
            buckets = (selection.set_index("timestamp").vibration_mm_s.resample("10s").mean()
                       .dropna().reset_index())
            fig = go.Figure()
            fig.add_bar(x=buckets.timestamp, y=buckets.vibration_mm_s, name="Measured (10 s mean)",
                        marker=dict(color="rgba(255,255,255,0.20)", cornerradius=4))
            if not d.empty:
                fig.add_scatter(x=d.timestamp, y=d.rolling_vibration_rms, name="20-sample RMS", mode="lines",
                                line=dict(color=ACCENT, width=2.4, shape="spline"),
                                fill="tozeroy", fillgradient=gradient(0.30))
            fig.update_layout(bargap=0.35)
            chart(style(fig, "mm/s"), "vibration")

    st.markdown('<p class="rt-section" style="margin-top:14px">Sequential anomaly detection</p>',
                unsafe_allow_html=True)
    st.markdown('<p class="rt-sub">Causal load-adjusted EWMA forecast with a one-sided cumulative residual '
                'score. The simulated fault label is used only for evaluation, never by the model.</p>',
                unsafe_allow_html=True)
    if d.empty:
        st.markdown('<div class="rt-banner idle">Waiting for analytics consumer results.</div>',
                    unsafe_allow_html=True)
        return
    latest = d.iloc[-1]
    if latest.model_count <= WARMUP:
        st.markdown(f'<div class="rt-banner idle">Model warming up: {latest.model_count}/{WARMUP} '
                    'observations.</div>', unsafe_allow_html=True)
    elif latest.anomaly:
        st.markdown(f'<div class="rt-banner bad">● Persistent vibration deviation detected on {robot} '
                    f'{joint}</div>', unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="rt-banner good">● No current anomaly on {robot} {joint}</div>',
                    unsafe_allow_html=True)
    left, right = st.columns(2)
    with left:
        with card("forecast", "One-step vibration forecast", "mm/s"):
            fig = go.Figure()
            fig.add_scatter(x=d.timestamp, y=d.vibration_mm_s, name="Actual", mode="lines",
                            line=dict(color="rgba(255,255,255,0.85)", width=1.7))
            fig.add_scatter(x=d.timestamp, y=d.expected_vibration, name="Predicted", mode="lines",
                            line=dict(color=ACCENT, width=2.2, dash="dash"))
            flagged = d[d.anomaly]
            fig.add_scatter(x=flagged.timestamp, y=flagged.vibration_mm_s, name="Flagged", mode="markers",
                            marker=dict(color=BAD, size=7, line=dict(color=BG, width=1)))
            chart(style(fig, "mm/s"), "forecast")
    with right:
        with card("score", "Cumulative anomaly score", f"alert at {ALARM_THRESHOLD:g}"):
            fig = go.Figure()
            fig.add_hrect(y0=0, y1=ALARM_THRESHOLD, fillcolor="rgba(91,214,125,0.06)", line_width=0)
            fig.add_hrect(y0=ALARM_THRESHOLD, y1=15.8, fillcolor="rgba(255,107,94,0.08)", line_width=0)
            fig.add_scatter(x=d.timestamp, y=d.anomaly_score, name="Score", mode="lines",
                            line=dict(color=ACCENT, width=2.4), fill="tozeroy", fillgradient=gradient(0.32))
            fig.add_hline(y=ALARM_THRESHOLD, line_dash="dash", line_color="rgba(255,255,255,0.45)",
                          annotation_text="Alert threshold", annotation_font_color=MUTED,
                          annotation_position="top left")
            fig.update_layout(showlegend=False)
            fig.update_yaxes(range=[0, 15.8])
            chart(style(fig, "Score"), "score")

    with st.expander("Data tables: latest derived results and raw readings"):
        st.markdown("**Latest derived results** (`robot_analytics`)")
        st.dataframe(d.sort_values("timestamp", ascending=False).head(15)[[
            "timestamp", "rolling_temperature_c", "rolling_torque_nm", "rolling_vibration_rms",
            "expected_vibration", "anomaly_score", "anomaly", "simulated_fault"
        ]], hide_index=True, use_container_width=True)
        st.markdown("**Latest raw readings** (`robot_telemetry`)")
        st.dataframe(selection.sort_values("timestamp", ascending=False).head(15), hide_index=True,
                     use_container_width=True)


overview()

with st.container(key="panel_viz"):
    title, filters = st.columns([1.5, 6], vertical_alignment="bottom")
    title.markdown('<p class="rt-panel-title">Visualizations</p>'
                   '<p class="rt-sub">Choose a robot, joint and time window</p>', unsafe_allow_html=True)
    with filters.container(key="filters"):
        f1, f2, f3 = st.columns([4, 5, 3.6])
        f1.segmented_control("Robot", list(ROBOTS), default="ROBOT-03", key="f_robot",
                             format_func=lambda r: r.replace("ROBOT-", "R-"))
        f2.segmented_control("Joint", list(JOINTS), default="J2", key="f_joint")
        f3.segmented_control("Window", [2, 5, 10, 30], default=5, key="f_minutes",
                             format_func=lambda m: f"{m}m")
    visuals(selected("f_robot", "ROBOT-03"), selected("f_joint", "J2"), selected("f_minutes", 5))

st.markdown(f"""<div class="rt-footer">24 joint readings every 2 seconds · separate Kafka consumer groups persist
raw telemetry and derived metrics · educational simulation, not a validated safety or maintenance system ·
<a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a></div>""", unsafe_allow_html=True)
