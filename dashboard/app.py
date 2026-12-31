"""RoboTrack: read-only live dashboard. No telemetry is generated here; every number comes from the API."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import base64
import json
import os
from html import escape

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import streamlit.components.v1 as components
from plotly.subplots import make_subplots

from brand import favicon, lockup
from robotrack.analytics import ALARM_THRESHOLD, ALERT_ML_PROBABILITY, SCORE_CAP, WARMUP
from robotrack.generator import JOINTS, ROBOTS
from robotrack.maintenance import label as cause_label
from robot_view import robot_view

REPO_URL = "https://github.com/annemariehorn/RoboTrack"
STUDY_URL = "https://github.com/annemariehorn/RoboTrack/blob/main/docs/real-robot-data.md"
VORAUS_URL = "https://github.com/vorausrobotik/voraus-ad-dataset"
API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
HERE = Path(__file__).resolve().parent
JOINT_NAMES = {"J1": "base", "J2": "shoulder", "J3": "elbow", "J4": "forearm", "J5": "wrist", "J6": "flange"}
STALE_AFTER = 15            # seconds without a new reading before the page calls the data stale
ALL_JOINTS = len(ROBOTS) * len(JOINTS)
SHOWN_ORDERS = 4

TEXT, MUTED, LINE, GRID = "#1D1D1F", "#6E6E73", "#D2D2D7", "#E8E8ED"
TEAL, RED, GREY = "#0D9488", "#D70015", "#AEAEB2"
FONT = "Manrope, Inter, system-ui, sans-serif"

st.set_page_config(page_title="RoboTrack | Robot fleet monitoring", page_icon=favicon(), layout="wide",
                   initial_sidebar_state="collapsed")


@st.cache_resource
def stylesheet():
    """Manrope (SIL OFL) bundled in the repo, so visitors' browsers make no third-party requests."""
    font = base64.b64encode((HERE / "assets" / "manrope-latin-wght-normal.woff2").read_bytes()).decode()
    face = (f"@font-face {{font-family: 'Manrope'; font-style: normal; font-weight: 200 800; font-display: swap; "
            f"src: url(data:font/woff2;base64,{font}) format('woff2');}}")
    return f"<style>{face}\n{(HERE / 'style.css').read_text()}</style>"


st.html(stylesheet())
SESSION = requests.Session()


def show(markup, where=st):
    """Render page markup. st.markdown keeps inline SVG (st.html strips it); one line inside a div keeps the
    Markdown parser from reading anything in it as Markdown."""
    where.markdown("<div>" + " ".join(markup.split("\n")) + "</div>", unsafe_allow_html=True)


# ------------------------------------------------------------------------------------------------ data
@st.cache_data(ttl=1, show_spinner=False)
def api(path, **params):
    """All data comes from the RoboTrack API (answers are shared for a second, like the API's own cache)."""
    response = SESSION.get(f"{API_URL}{path}", params=params, timeout=5)
    response.raise_for_status()
    return response.json()


def fetch(path, **params):
    try:
        return api(path, **params)
    except Exception:
        return None


def frame(rows, times=("timestamp",)):
    df = pd.DataFrame(rows)
    for column in times:
        if column in df:
            df[column] = pd.to_datetime(df[column], utc=True)
    return df


def now():
    return pd.Timestamp.now(tz="UTC")


def hms(ts):
    return pd.Timestamp(ts).strftime("%H:%M:%S")


def span(seconds):
    """A duration like 1 min 13 s, with no-break spaces so a narrow screen never splits a number from its unit."""
    seconds, nb = int(seconds), "\u00a0"
    if seconds < 60:
        return f"{seconds}{nb}s"
    if seconds < 3600:
        return f"{seconds // 60}{nb}min" + (f" {seconds % 60}{nb}s" if seconds % 60 else "")
    return f"{seconds // 3600}{nb}h" + (f" {seconds % 3600 // 60}{nb}min" if seconds % 3600 // 60 else "")


def ago(seconds):
    seconds = max(0.0, seconds)
    if seconds < 10:
        return f"{seconds:.1f} s ago"
    if seconds < 90:
        return f"{seconds:.0f} s ago"
    return f"{seconds // 60:.0f} min ago" if seconds < 5400 else f"{seconds // 3600:.0f} h ago"


def share(n, d):
    """A share to one decimal (99.3%), so a row of them reads alike. Only all of them is 100%; 99.96% shows as 99.9%."""
    if not d:
        return "–"
    if n == d:
        return "100%"
    value = round(n / d * 100, 1)
    return f"{value if value < 100 else int(n / d * 1000) / 10:.1f}%"


def confidence(value):
    """A model is never certain: anything that would round to 100% shows as over 99%."""
    return "over 99%" if value >= 0.995 else f"{value:.0%}"


def plural(n, word, many=None):
    return f"{n:,} {word if n == 1 else (many or word + 's')}"


def joint_label(robot, joint):
    return f"{robot} · {joint} {JOINT_NAMES[joint]}"


def joint_status(state, fresh=True):
    """normal, watch, alert, calibrating or offline, from one joint's newest model results.

    Watch: either detector is past half its alert level (anomaly score 4 of 8, or fault probability 42.5%).
    """
    if not fresh:
        return "offline"
    if state is None or int(state["model_count"]) <= WARMUP:
        return "calibrating"
    if state["alert_active"]:
        return "alert"
    smoothed = state.get("ml_smoothed")
    smoothed = 0.0 if smoothed is None or pd.isna(smoothed) else float(smoothed)
    if float(state["anomaly_score"]) >= ALARM_THRESHOLD / 2 or smoothed >= ALERT_ML_PROBABILITY / 2:
        return "watch"
    return "normal"


DOT = {"normal": "ok", "watch": "watch", "alert": "alert", "calibrating": "idle", "offline": "idle"}


# ------------------------------------------------------------------------------------------------ navigation
def pick(robot=None, joint=None):
    """Select a robot and joint from a click, scroll to Robot detail, and rerun the whole page.

    Widget values cannot change after the widget is drawn, so the choice is applied at the top of the next run.
    """
    if robot:
        st.session_state["pending_robot"] = robot
    if joint:
        st.session_state["pending_joint"] = joint
    st.session_state["scroll_to"] = "robot"
    st.rerun(scope="app")


def overlay(key, label, robot, joint=None):
    """An invisible button covering its card or row, so the whole of it is clickable (and keyboard reachable)."""
    if st.button(label, key=key):
        pick(robot, joint)


def default_joint(robot):
    """The joint to show when a robot is chosen: its open alert if there is one, otherwise J1."""
    data = fetch("/api/fleet")
    if data:
        for s in data["model_states"]:
            if s["robot_id"] == robot and s["alert_active"]:
                return s["joint_id"]
    return "J1"


# ------------------------------------------------------------------------------------------------ header
@st.fragment(run_every=3)
def header():
    health, fleet = fetch("/api/health"), fetch("/api/fleet")
    if health is None:
        live = '<span class="chip off"><i></i>Offline · API not responding</span>'
    elif health["latest_reading"] is None:
        live = '<span class="chip stale"><i></i>Starting · no data yet</span>'
    else:
        age = (now() - pd.Timestamp(health["latest_reading"])).total_seconds()
        live = (f'<span class="chip live"><i></i>Live · {ago(age)}</span>' if age <= STALE_AFTER else
                f'<span class="chip stale"><i></i>Stale · last data {ago(age)}</span>')
    alert = ""
    if fleet:
        open_joints = [f'{s["robot_id"]} {s["joint_id"]}' for s in fleet["model_states"] if s["alert_active"]]
        if open_joints:
            n = len(open_joints)
            text = f"{plural(n, 'open work order')}" + (f" · {open_joints[0]}" if n == 1 else "")
            alert = (f'<a href="#fleet" class="chip alert m-hide"><i></i>{text}</a>'
                     f'<a href="#fleet" class="chip alert m-only" aria-label="{text}"><i></i>{n}</a>')
    robot, joint = st.session_state.get("f_robot", "ROBOT-01"), st.session_state.get("f_joint", "J1")
    show(f"""<header class="rt-header"><div class="in">
<a class="brand" href="#top" aria-label="RoboTrack, back to top">{lockup(22)}</a>
<nav aria-label="Sections"><a href="#fleet">Fleet</a><a href="#maintenance">Maintenance</a>
<a href="#robot">Robot detail <span>{robot} · {joint}</span></a><a href="#real">Real robot</a>
<a href="#pipeline">Pipeline</a></nav>
<div class="status num">{alert}{live}</div></div></header>""")


# ------------------------------------------------------------------------------------------------ overview
def hero_stats():
    """Headline numbers from the 24-hour held-out run (long_run in docs/model-evaluation.json)."""
    try:
        r = json.loads((HERE.parent / "docs" / "model-evaluation.json").read_text())["long_run"]
        return [(f"{r['episodes_with_work_order']} / {r['fault_episodes']}", "faults caught"),
                (f"{r['median_seconds_to_work_order']:.0f} s", "median time to detect"),
                (f"{r['false_work_orders']}", "false alarms")]
    except (OSError, KeyError, TypeError, ValueError):
        return []


HERO_STATS = hero_stats()


def hero():
    stats = "".join(f"<div><b>{v}</b><span>{t}</span></div>" for v, t in HERO_STATS)
    test = ('<div class="test">24-hour held-out test<sup>1</sup></div>'
            f'<div class="stats num">{stats}</div>') if stats else ""
    return f"""<div class="hero"><div class="hero-copy">
<div class="kicker">Predictive maintenance · simulated four-robot cell</div>
<h1>Condition monitoring for a robot fleet.</h1>
<p>RoboTrack reads all 24 joints every two seconds. When a joint starts to develop a fault, it opens a work order naming the
robot, the joint and the likely cause.</p>{test}</div>
<div class="hero-robot"><div class="glow"></div><div class="shadow"></div>
<img src="app/static/robot.webp" alt="Six-axis industrial robot arm"></div></div>"""


def sparkline(values, color, step=False, times=None):
    """A small trend line. With times, it breaks wherever more than 90 s of readings are missing."""
    points = [(i, float(v)) for i, v in enumerate(values) if v is not None and not pd.isna(v)]
    if len(points) < 2:
        return '<svg viewBox="0 0 200 36" aria-hidden="true"></svg>'
    ys_all = [v for _, v in points]
    low, high = min(ys_all), max(ys_all)
    pad = (high - low) * 0.1 or 1.0
    low, high = low - pad, high + pad
    n = len(values)
    times = list(times) if times is not None else None
    segments, current = [], []
    for k, (i, v) in enumerate(points):
        if current and times is not None and i < len(times) and points[k - 1][0] < len(times) and \
                (times[i] - times[points[k - 1][0]]).total_seconds() > 90:
            segments.append(current)
            current = []
        x, y = 200 * i / (n - 1), 33 - (v - low) / (high - low) * 30
        if step and current:
            current.append(f"{x:.1f},{current[-1].split(',')[1]}")
        current.append(f"{x:.1f},{y:.1f}")
    segments.append(current)
    lines = "".join(f'<polyline points="{" ".join(s)}" fill="none" stroke="{color}" stroke-width="2" '
                    f'vector-effect="non-scaling-stroke" stroke-linejoin="round"/>' for s in segments if len(s) > 1)
    return f'<svg viewBox="0 0 200 36" preserveAspectRatio="none" aria-hidden="true">{lines}</svg>'


def resumed_at(history):
    """When readings came back after a pause in the last 6 minutes (a restart), or None."""
    if len(history) < 2:
        return None
    gaps = history.minute.diff().dt.total_seconds() > 90
    recent = history.minute >= history.minute.iloc[-1] - pd.Timedelta(6, unit="min")
    hits = history.minute[gaps & recent]
    return hits.iloc[-1] if not hits.empty else None


def hour_bars(counts):
    if not counts:
        return '<svg viewBox="0 0 200 36" aria-hidden="true"></svg>'
    top = max(counts) or 1
    w = 200 / len(counts)
    bars = "".join(f'<rect x="{i * w + 1:.1f}" y="{36 - 34 * c / top:.1f}" width="{w - 2:.1f}" height="{34 * c / top:.1f}" '
                   f'rx="1" fill="{"#1D1D1F" if i == len(counts) - 1 else GREY}"/>' for i, c in enumerate(counts))
    label = f"Work orders opened per hour over the last 24 hours, between {min(counts)} and {max(counts)}"
    return f'<svg viewBox="0 0 200 36" preserveAspectRatio="none" role="img" aria-label="{label}">{bars}</svg>'


def kpi(label, value, notes, chart):
    lines = "".join(f'<div class="note {cls}">{text}</div>' for text, cls in notes)
    return f'<div class="tile kpi"><div class="label">{label}</div><div class="value num">{value}</div>{lines}{chart}</div>'


def tiles(fleet, orders):
    readings, states = frame(fleet["readings"]), frame(fleet["model_states"])
    earlier, history = frame(fleet["five_minutes_earlier"], times=()), frame(fleet["history"], times=("minute",))
    latest = pd.Timestamp(fleet["latest_result"]) if fleet["latest_result"] else None
    recent = states[states.timestamp >= latest - pd.Timedelta(STALE_AFTER, unit="s")] if latest is not None else states
    alerts = int(recent.alert_active.sum()) if not recent.empty else 0
    watch = sum(joint_status(s) == "watch" for s in recent.to_dict("records")) if not recent.empty else 0

    restart = resumed_at(history)
    resumed = (f"Readings resumed at {restart:%H:%M} UTC", "") if restart is not None else None
    minutes = history.minute if not history.empty else None
    notes = []
    if resumed:
        notes.append(resumed)
    elif len(history) < 6:
        notes.append(("Comparison after 5 minutes of data", ""))
    else:
        change = alerts - int(history.joints_alerting.iloc[-6])
        notes.append((f"{change} more than 5 min ago", "bad") if change > 0 else
                     (f"{-change} fewer than 5 min ago", "good") if change < 0 else ("Same as 5 min ago", ""))
    notes.append((f"{plural(watch, 'more joint')} on watch" if watch else "No joints on watch", ""))
    a = kpi("Joints on alert", f"{alerts}<span> / {ALL_JOINTS}</span>", notes,
            sparkline(list(history.joints_alerting) + [alerts] if not history.empty else [], RED if alerts else GREY, True,
                      list(minutes) + [minutes.iloc[-1]] if minutes is not None else None))

    if orders:
        per_hour = round(orders["opened_last_24h"] / 24)
        b = kpi("Work orders, last 24 h", f"{orders['opened_last_24h']:,}",
                [(f"{orders['open'] or 'none'} open now · about {per_hour} an hour", "")], hour_bars(orders["opened_per_hour_24h"]))
    else:
        b = kpi("Work orders, last 24 h", "–", [("Not available right now", "")], "")

    # 5 minutes ago: the readings from that moment, or, if a short pause left none, that minute of the history
    then_temp = (earlier.motor_temperature_c.mean() if not earlier.empty else
                 float(history.mean_temperature_c.iloc[-6]) if len(history) >= 6 else None)
    then_power = (earlier.power_w.sum() if not earlier.empty else
                  float(history.power_w.iloc[-6]) if len(history) >= 6 else None)
    temp = readings.motor_temperature_c.mean()
    notes = [resumed] if resumed else [] if then_temp is not None else [("Comparison after 5 minutes of data", "")]
    if then_temp is not None and not resumed:
        change = round(temp - then_temp, 1) + 0.0
        notes.append((f"{abs(change):.1f} °C cooler than 5 min ago", "") if change < 0 else
                     (f"{change:.1f} °C warmer than 5 min ago", "warm" if change >= 1 else "") if change > 0 else
                     ("Same as 5 min ago", ""))
    c = kpi("Mean motor temperature", f"{temp:.1f}<span> °C</span>", notes,
            sparkline(history.mean_temperature_c if not history.empty else [], "#86868B", times=minutes))

    power = readings.power_w.sum()
    notes = [resumed] if resumed else [] if then_power is not None else [("Comparison after 5 minutes of data", "")]
    if then_power and not resumed:
        change = round((power - then_power) / then_power * 100, 1) + 0.0
        notes.append((f"{abs(change):.1f}% {'lower' if change < 0 else 'higher'} than 5 min ago", "") if change else
                     ("Same as 5 min ago", ""))
    d = kpi("Fleet power", f"{power:,.0f}<span> W</span>", notes,
            sparkline(history.power_w if not history.empty else [], "#86868B", times=minutes))
    return f'<div class="tiles"><div class="now-label">Right now</div>{a}{b}{c}{d}</div>'


def placeholder_tiles():
    tile = ('<div class="tile kpi"><div class="label">{}</div><div class="value">–</div>'
            '<div class="skeleton" style="height: 28px; margin-top: auto"></div></div>')
    names = ("Joints on alert", "Work orders, last 24 h", "Mean motor temperature", "Fleet power")
    return f'<div class="tiles"><div class="now-label">Right now</div>{"".join(tile.format(n) for n in names)}</div>'


def banner(tone, eyebrow, text=None, title=None, detail=None):
    icons = {"alert": '<path d="M12 3 2 20h20Z"/><path d="M12 10v4M12 17h.01"/>',
             "ok": '<path d="m5 12 5 5 9-10"/>', "info": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'}
    stroke = {"alert": RED, "ok": "#1E7A35", "info": MUTED}[tone]
    body = (f'<div class="title">{title}</div>' if title else "") + (f'<div class="detail num">{detail}</div>' if detail else "") \
        + (f'<div class="text">{text}</div>' if text else "")
    return (f'<div class="banner {tone}" role="status"><span class="ic"><svg width="18" height="18" viewBox="0 0 24 24" '
            f'fill="none" stroke="{stroke}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{icons[tone]}</svg></span><div style="min-width: 0"><div class="eyebrow">{eyebrow}</div>'
            f'{body}</div></div>')


def att_icon(kind):
    paths = {"bad": ('#FFEBEC', RED, '<path d="M12 3 2 20h20Z"/><path d="M12 10v4M12 17h.01"/>'),
             "warn": ('#FFF1E5', "#B64400", '<circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5h.01"/>'),
             "ok": ('#E8F5EC', "#1E7A35", '<path d="m5 12 5 5 9-10"/>'),
             "idle": ('#F0F0F2', "#6E6E73", '<path d="M6 12h12"/>')}
    bg, stroke, d = paths[kind]
    return (f'<span class="ic" style="background: {bg}"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" '
            f'stroke="{stroke}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{d}</svg></span>')


def check_headline(check):
    """One short line for a nightly check that did not pass. The full detail sits under the nightly table."""
    if check["check_name"] == "longest_gap" and check["value"] is not None:
        return f"a joint went quiet for {check['value']:,.0f} s"   # in seconds, like the detail under the table
    return check["detail"] or check["check_name"].replace("_", " ")


def attention_rows(fleet, orders, nightly):
    """What needs a person's attention (open work orders, the latest nightly warnings), and, apart from those,
    work orders resolved in the last 10 minutes."""
    states = {(s["robot_id"], s["joint_id"]): s for s in fleet["model_states"]}
    rows = []
    wo = frame(orders["latest"], times=("opened_at", "closed_at")) if orders and orders["latest"] else pd.DataFrame()
    t = now()
    for o in (wo[wo.status == "open"].itertuples() if not wo.empty else []):
        cause = f"{cause_label(o.cause)} suspected" if isinstance(o.cause, str) and o.cause != "none" else "Fault detected"
        rows.append(dict(kind="bad", small=f"{joint_label(o.robot_id, o.joint_id)} · WO-{o.number}",
                         text=f"{cause}, open {span((t - o.opened_at).total_seconds())}", pill=("bad", "Open"),
                         go="View joint ›", robot=o.robot_id, joint=o.joint_id))
    if nightly and nightly["days"]:
        day = max(d["day"] for d in nightly["days"])
        issues = [c for c in nightly["checks"] if c["day"] == day and c["status"] != "pass"]
        if issues:
            failed = any(c["status"] == "fail" for c in issues)
            kind = "failed check" if failed else "warning"
            rows.append(dict(kind="warn", small=f"Nightly checks · {pd.Timestamp(day):%b %-d}",
                             text=f"{plural(len(issues), kind)} · {check_headline(issues[0])}", pill=("bad" if failed else "warn",
                             "Failed" if failed else "Warning"), go="View checks ›", href="#nightly"))
    resolved = []
    recent = wo[(wo.status != "open") & (wo.closed_at > t - pd.Timedelta(10, unit="min"))] if not wo.empty else wo
    for o in list(recent.itertuples())[:2]:
        state = states.get((o.robot_id, o.joint_id))
        watching = state is not None and joint_status(state) == "watch"
        cause = cause_label(o.cause) if isinstance(o.cause, str) and o.cause != "none" else "Alert"
        done = o.status == "resolved"
        resolved.append(dict(kind="ok" if done else "idle", small=f"{joint_label(o.robot_id, o.joint_id)} · WO-{o.number}",
                             text=(f"{cause} resolved at {hms(o.closed_at)} UTC" if done else
                                   f"{cause} alert interrupted by a restart at {hms(o.closed_at)} UTC")
                             + (", joint still on watch" if watching else ""),
                             pill=("ok", "Resolved") if done else ("idle", "Interrupted"), go="View joint ›",
                             robot=o.robot_id, joint=o.joint_id))
    last = wo[wo.status != "open"].closed_at.max() if not wo.empty and (wo.status != "open").any() else None
    return rows, resolved, last


def robot_card(rid, task, readings, states, open_orders):
    joints = []
    fresh_cut = now() - pd.Timedelta(30, unit="s")
    for j in JOINTS:
        r = readings.get((rid, j))
        s = states.get((rid, j))
        joints.append(joint_status(s, fresh=r is not None and pd.Timestamp(r["timestamp"]) >= fresh_cut))
    dots = "".join(f'<span class="dot {DOT[s]}" title="{j} {JOINT_NAMES[j]}: {s}"></span>' for j, s in zip(JOINTS, joints))
    temps = [r["motor_temperature_c"] for (rr, _), r in readings.items() if rr == rid]
    power = sum(r["power_w"] for (rr, _), r in readings.items() if rr == rid)
    nb = "\u00a0"   # keep each number with its unit on narrow cards
    meta = (f"Max motor temp {max(temps):.1f}{nb}°C · power{nb}{power:.0f}{nb}W" if temps else "No recent readings")
    if "alert" in joints:
        n = open_orders.get(rid) or joints.count("alert")
        status = f'<b style="color: {RED}">{plural(n, "work order")} open</b>'
    elif "watch" in joints:
        watched = [j for j, s in zip(JOINTS, joints) if s == "watch"]
        status = f'<b style="color: #B64400">{" and ".join(watched)} on watch</b>'
    elif "offline" in joints:
        status = f'<b style="color: {MUTED}">No recent data</b>'
    elif "calibrating" in joints:
        status = f'<b style="color: {MUTED}">Warming up</b>'
    else:
        status = '<b style="color: #1E7A35">All joints normal</b>'
    label = "Joints J1 to J6: " + ", ".join(f"{j} {s}" for j, s in zip(JOINTS, joints))
    return (f'<div class="robot-card"><div class="dots" role="img" aria-label="{label}">{dots}</div>'
            f'<div class="name">{rid}</div><div class="task">{escape(task)}</div><div class="meta num">{meta}</div>'
            f'<div class="foot">{status}<span class="go">View robot ›</span></div></div>')


@st.fragment(run_every=3)
def overview():
    fleet, orders, nightly = fetch("/api/fleet"), fetch("/api/work-orders"), fetch("/api/nightly-checks")
    if fleet is None:
        show(f'<div class="hero-row">{hero()}{placeholder_tiles()}</div>')
        show(banner("alert", "Live data is unavailable",
                       "Check that the API, database and pipeline services are running. Trying again every 3 seconds."))
        return
    if not fleet["readings"]:
        show(f'<div class="hero-row">{hero()}{placeholder_tiles()}</div>')
        show(banner("info", "Starting up", "Waiting for the first readings to arrive…"))
        return
    show(f'<div class="hero-row">{hero()}{tiles(fleet, orders)}</div>')

    show('<span id="fleet" class="rt-anchor"></span><div class="head-row"><div><h2 class="h2">Fleet</h2>'
            '<p class="sub">What needs attention, and how each robot is doing.</p></div></div>')
    rows, resolved, last_closed = attention_rows(fleet, orders, nightly)
    with st.container(key="att_card"):
        show('<div class="att-title">Needs attention</div>')
        if not rows:
            closed = f" The last work order closed at {hms(last_closed)} UTC." if last_closed is not None and not resolved else ""
            show(f'<div class="att-row">{att_icon("ok")}<div class="what"><b>Nothing needs attention</b>'
                    f'<small>All {ALL_JOINTS} joints are reading normally.{closed}</small></div></div>')
        if resolved:
            rows = rows + [dict(group="Closed in the last 10 minutes")] + resolved
        for i, r in enumerate(rows):
            if "group" in r:
                show(f'<div class="att-group">{r["group"]}</div>')
                continue
            pill = f'<span class="pill {r["pill"][0]}">{r["pill"][1]}</span>'
            go_link = (f'<a class="go" href="{r["href"]}">{r["go"]}</a>' if "href" in r else f'<span class="go">{r["go"]}</span>')
            body = (f'<div class="att-row">{att_icon(r["kind"])}<div class="what"><small>{r["small"]}</small>'
                    f'<b>{r["text"]}</b></div>{pill}{go_link}</div>')
            if "robot" in r:
                with st.container(key=f"att_row_{i}"):
                    show(body)
                    overlay(f"abtn_{i}", f'View {r["robot"]} {r["joint"]}', r["robot"], r["joint"])
            else:
                show(body)

    readings = {(r["robot_id"], r["joint_id"]): r for r in fleet["readings"]}
    states = {(s["robot_id"], s["joint_id"]): s for s in fleet["model_states"]}
    open_orders = {o["robot_id"]: o["open"] for o in fleet["open_work_orders"]}
    for column, (rid, task) in zip(st.columns(len(ROBOTS)), ROBOTS.items()):
        with column.container(key=f"rcard_{rid}"):
            show(robot_card(rid, task, readings, states, open_orders))
            if st.button(f"View {rid}", key=f"rbtn_{rid}"):
                pick(rid, default_joint(rid))
    show('<div class="legend"><span>One dot per joint, J1 to J6:</span><span><i class="dot sm ok"></i>Normal</span>'
            '<span><i class="dot sm watch"></i>Watch</span><span><i class="dot sm alert"></i>Alert, work order open</span></div>')


# ------------------------------------------------------------------------------------------------ maintenance
def wo_row(o, t):
    if isinstance(o.cause, str) and o.cause != "none":
        cause = f"<b>{cause_label(o.cause)}</b><small>{confidence(o.confidence)} confidence</small>"
    else:
        cause = "<b>Assessing…</b><small>classifier warming up</small>"
    if o.status == "open":
        status, outcome = '<span class="pill bad">Open</span>', f'<span style="color: {MUTED}">Pending</span>'
        lasted = (t - o.opened_at).total_seconds()
    else:
        status = ("Resolved" if o.status == "resolved" else
                  '<span title="Its alert stopped updating, usually because the system restarted mid-alert">Interrupted</span>')
        lasted = (o.closed_at - o.opened_at).total_seconds()
        if o.simulated_fault in (None, "none"):
            outcome = '<span class="miss">False alarm</span>'
        elif o.simulated_fault == o.cause:
            outcome = '<span class="ok">Right cause</span>'
        else:
            outcome = f'<span class="miss" title="The fault was {cause_label(o.simulated_fault).lower()}">Other cause</span>'
    return (f'<div class="wo-row num"><div><b>WO-{o.number}</b></div><div>{o.robot_id} · {o.joint_id} {JOINT_NAMES[o.joint_id]}</div>'
            f'<div>{cause}</div><div>{hms(o.opened_at)}</div><div>{span(lasted)}</div><div>{status}</div><div>{outcome}</div>'
            f'<div><span class="go"><span class="go-text">View joint </span>›</span></div></div>')


def causes_card(orders):
    causes = sorted(orders["causes_7d"], key=lambda c: -c["work_orders"])
    total = sum(c["work_orders"] for c in causes)
    top = max((c["work_orders"] for c in causes), default=1) or 1
    bars = "".join(f'<div class="c"><div><span>{cause_label(c["cause"]) if c["cause"] != "unknown" else "Not yet assessed"}</span>'
                   f'<b>{c["work_orders"]:,}</b></div><span class="bar"><i style="width: {c["work_orders"] / top:.1%}; '
                   f'background: {"#1D1D1F" if i == 0 else MUTED}"></i></span></div>' for i, c in enumerate(causes))
    right = share(orders["correct_7d"], orders["judged_7d"])
    median = span(orders["median_seconds_open_7d"]) if orders["median_seconds_open_7d"] else "–"
    lead = f"{total:,} work orders across {plural(len(causes), 'cause')}." if total else "No work orders in the last 7 days."
    return (f'<div class="tile causes num"><div><h3>Last 7 days</h3><div class="lead">{lead}</div></div>{bars}'
            f'<div class="totals"><div><b>{right}</b><span title="{orders["correct_7d"]:,} of {orders["judged_7d"]:,} judged">right cause</span></div>'
            f'<div><b>{median}</b><span>median time open</span></div></div></div>')


@st.fragment(run_every=5)
def maintenance():
    orders = fetch("/api/work-orders")
    if orders is None:
        show('<div class="tile empty">Maintenance records will appear once the API is reachable.</div>')
        return
    wo = frame(orders["latest"], times=("opened_at", "closed_at"))
    left, right = st.columns([2.7, 1])
    with left:
        with st.container(key="wo_card"):
            if wo.empty:
                show('<div class="empty">No work orders yet. The fleet is running normally; the first one opens when a '
                        'joint shows a fault pattern.</div>')
            else:
                show('<div class="wo-row head"><div>Order</div><div>Robot · joint</div><div>Cause</div><div>Opened (UTC)</div>'
                        '<div>Duration</div><div>Status</div><div>Outcome</div><div></div></div>')
                expanded = st.session_state.get("orders_expanded", False)
                shown = wo if expanded else wo.head(SHOWN_ORDERS)
                t = now()
                with st.container(key="wo_list", height=460 if expanded else "content", border=False):
                    for o in shown.itertuples():
                        with st.container(key=f"wo_row_{o.number}"):
                            show(wo_row(o, t))
                            overlay(f"wbtn_{o.number}", f"View {o.robot_id} {o.joint_id} for WO-{o.number}",
                                    o.robot_id, o.joint_id)
                if len(wo) > SHOWN_ORDERS:
                    with st.container(key="more_orders"):
                        st.button("Show fewer" if expanded else f"Show {len(wo) - SHOWN_ORDERS} more ›", key="more_btn",
                                  on_click=lambda: st.session_state.update(orders_expanded=not expanded))
    with right:
        show(causes_card(orders))


# ------------------------------------------------------------------------------------------------ robot detail
def style(fig, height):
    fig.update_layout(template=None, paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", height=height,
                      margin=dict(l=48, r=12, t=40, b=28), font=dict(family=FONT, size=12, color=MUTED),
                      showlegend=False, hovermode="x unified",
                      hoverlabel=dict(bgcolor="#1D1D1F", bordercolor="#1D1D1F", font=dict(family=FONT, color="#FFFFFF", size=12)))
    fig.update_xaxes(showgrid=False, zeroline=False, showline=True, linecolor=LINE, tickfont=dict(size=12, color=MUTED),
                     tickformat="%H:%M", tickformatstops=[dict(dtickrange=[None, 59_999], value="%H:%M:%S"),
                                                          dict(dtickrange=[60_000, None], value="%H:%M")], showspikes=True, spikemode="across", spikecolor="rgba(29,29,31,.3)",
                     spikethickness=1, spikedash="solid")
    fig.update_yaxes(showgrid=True, gridcolor=GRID, zeroline=False, tickfont=dict(size=12, color=MUTED), nticks=4)
    return fig


def heading(fig, y, title, note):
    """A chart's title with its note on the line below, left-aligned so it fits any width."""
    text = f"<b>{title}</b>" + (f"<br><span style='color:{MUTED}; font-size:13px'>{note}</span>" if note else "")
    fig.add_annotation(text=text, x=0, xref="paper", y=y, yref="paper", xanchor="left", yanchor="bottom", align="left",
                       showarrow=False, font=dict(size=16, color=TEXT), xshift=-40)


def chart(fig, key):
    st.plotly_chart(fig, width="stretch", theme=None, key=key, config={"displayModeBar": False, "displaylogo": False})


def gapped(df, limit=10):
    """Insert an empty row wherever readings stop for more than `limit` seconds (a restart, say), so the charts
    show the gap instead of drawing a straight line across it."""
    if len(df) < 2:
        return df
    gaps = df.timestamp.diff().dt.total_seconds() > limit
    if not gaps.any():
        return df
    blanks = pd.DataFrame({"timestamp": df.timestamp[gaps] - pd.Timedelta(1, unit="s")})
    return pd.concat([df, blanks]).sort_values("timestamp", kind="stable").reset_index(drop=True)


def runs(mask):
    """Start index of the run of True values that ends at the last row, or None."""
    values = list(mask)
    if not values or not values[-1]:
        return None
    i = len(values) - 1
    while i > 0 and values[i - 1]:
        i -= 1
    return i


TICKS = {2: (30_000, "%H:%M:%S"), 5: (60_000, "%H:%M"), 10: (120_000, "%H:%M"), 30: (300_000, "%H:%M")}


def window_ticks(fig, minutes):
    """The same time ticks on every Robot detail chart: every 30 s for 2 min, 1 min for 5, 2 for 10, 5 for 30."""
    dtick, fmt = TICKS.get(minutes, (None, "%H:%M"))
    if dtick:
        fig.update_xaxes(dtick=dtick, tick0="2000-01-01", tickformat=fmt, tickformatstops=[])
    return fig


def signals_figure(readings, results, alert_at):
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.2)
    shown, results = gapped(readings), gapped(results) if not results.empty else results
    t = shown.timestamp
    temp = readings.motor_temperature_c
    change = temp.iloc[-1] - temp.iloc[0]
    temp_note = (f"Up {change:.1f} °C in this window" if change >= 0.3 else
                 f"Down {-change:.1f} °C in this window" if change <= -0.3 else f"Steady near {temp.iloc[-1]:.1f} °C")
    fig.add_scatter(x=t, y=shown.motor_temperature_c, mode="lines", line=dict(color=TEAL, width=2),
                    name="Motor temperature", hovertemplate="%{y:.1f} °C", row=1, col=1)
    vib_note = "No readings analyzed yet"
    if not results.empty:
        r = results
        fig.add_scatter(x=r.timestamp, y=r.expected_vibration, mode="lines", line=dict(color=MUTED, width=1.5, dash="dash"),
                        name="Expected", hovertemplate="%{y:.2f} mm/s", row=2, col=1)
        flagging = r.anomaly.fillna(False).astype(bool)
        flagged = r.vibration_mm_s.where(flagging | flagging.shift(-1, fill_value=False))   # red over the teal
        fig.add_scatter(x=r.timestamp, y=r.vibration_mm_s, mode="lines", line=dict(color=TEAL, width=2), name="Actual",
                        hovertemplate="%{y:.2f} mm/s", row=2, col=1)
        fig.add_scatter(x=r.timestamp, y=flagged, mode="lines", line=dict(color=RED, width=2), name="Flagged",
                        hoverinfo="skip", connectgaps=False, row=2, col=1)
        start = runs(flagging)
        vib_note = (f"Flagged since {hms(r.timestamp.iloc[start])}" if start is not None else
                    f"Last flagged at {hms(r.timestamp[flagging].iloc[-1])}" if flagging.any() else
                    "Within the expected range")
    # Torque swings with the arm's motion from one reading to the next, so the line is its 20-second average;
    # overload and lost lubrication both push that average up.
    window = readings.set_index("timestamp").torque_nm.abs().rolling("20s")
    torque, count = window.mean(), window.count()
    full = count >= 8   # skip partial windows, at the start and after a gap (10 readings fill one)
    torque = torque[full] if full.sum() >= 2 else torque
    avg = gapped(pd.DataFrame({"timestamp": torque.index, "torque": torque.values}))
    fig.add_scatter(x=avg.timestamp, y=avg.torque, mode="lines", line=dict(color=TEAL, width=2), name="Torque",
                    hovertemplate="%{y:.1f} N·m", row=3, col=1)
    first, last = float(torque.iloc[0]), float(torque.iloc[-1])
    rise = (last - first) / first if first else 0.0
    # healthy joints drift up to ~8% in a few minutes, so only a 10% change is called out
    torque_note = (f"Up {rise:.0%} in this window" if rise >= 0.10 else f"Down {-rise:.0%} in this window" if rise <= -0.10
                   else f"Steady near {last:.1f} N·m") + " · 20-second average"
    style(fig, 640)
    fig.update_layout(margin=dict(l=48, r=12, t=58, b=28))
    mid, half = (temp.max() + temp.min()) / 2, max(1.0, (temp.max() - temp.min()) * 0.6)
    fig.update_yaxes(ticksuffix=" °C", range=[mid - half, mid + half], row=1, col=1)
    fig.update_yaxes(rangemode="tozero", row=2, col=1)
    fig.update_yaxes(rangemode="tozero", row=3, col=1)
    for i, (title, note) in enumerate((("Motor temperature", temp_note), ("Vibration (RMS), mm/s", vib_note),
                                       ("Torque, N·m", torque_note)), start=1):
        top = fig.layout[f"yaxis{'' if i == 1 else i}"].domain[1]
        heading(fig, top + 0.015, title, note)
    if alert_at is not None:
        fig.add_vline(x=alert_at, line=dict(color="rgba(215,0,21,.45)", width=1, dash="dot"))
    fig.add_annotation(text="<span style='color:#6E6E73'>- - Expected   </span><span style='color:#0D9488'>— Actual   </span>"
                            "<span style='color:#D70015'>— Flagged</span>", x=0, xref="paper",
                       y=fig.layout.yaxis2.domain[0] - 0.04, yref="paper", xanchor="left", yanchor="top", showarrow=False,
                       font=dict(size=12), xshift=-40)
    return fig


def score_figure(r, alert_at):
    r = gapped(r)
    fig = go.Figure(go.Scatter(x=r.timestamp, y=r.anomaly_score, mode="lines", line=dict(color=TEAL, width=2),
                               hovertemplate="score %{y:.1f}"))
    over = r.anomaly_score.where(r.anomaly_score >= ALARM_THRESHOLD)
    fig.add_scatter(x=r.timestamp, y=over, mode="lines", line=dict(color=RED, width=2), hoverinfo="skip")
    fig.add_hline(y=ALARM_THRESHOLD, line=dict(color=RED, width=1.2, dash="dash"),
                  annotation_text=f"alarm {ALARM_THRESHOLD:.0f}", annotation_position="top right",
                  annotation_font=dict(color=RED, size=12))
    start = runs(r.anomaly_score >= ALARM_THRESHOLD)
    note = (f"Over the alarm level since {hms(r.timestamp.iloc[start])}" if start is not None else
            (f"Peak {SCORE_CAP:.0f}, the score's cap · alarm at {ALARM_THRESHOLD:.0f}" if r.anomaly_score.max() >= SCORE_CAP
             else f"Peak {r.anomaly_score.max():.1f} in this window · alarm at {ALARM_THRESHOLD:.0f}"))
    style(fig, 280)
    fig.update_layout(margin=dict(l=48, r=12, t=64, b=28))
    fig.update_yaxes(range=[0, max(ALARM_THRESHOLD * 2, r.anomaly_score.max() * 1.1)])
    heading(fig, 1.06, "Anomaly score", note)
    if alert_at is not None:
        fig.add_vline(x=alert_at, line=dict(color="rgba(215,0,21,.45)", width=1, dash="dot"))
    return fig


def classifier_figure(r, alert_at):
    m = gapped(r[r.ml_smoothed.notna()])
    fig = go.Figure()
    if m.empty:
        note = "Warming up"
        fig.add_annotation(text="Fault classifier warming up", showarrow=False, font=dict(color=MUTED, size=13),
                           x=0.5, y=0.5, xref="paper", yref="paper")
    else:
        names = m.ml_label.map(lambda c: cause_label(c) if isinstance(c, str) and c != "none" else "No fault")
        fig.add_scatter(x=m.timestamp, y=m.ml_smoothed, mode="lines", line=dict(color=TEAL, width=2), customdata=names,
                        hovertemplate="fault probability %{y:.0%} · %{customdata}")
        last = m.dropna(subset=["ml_smoothed"]).iloc[-1]
        note = (f"Likely {cause_label(last.ml_label).lower()} · {confidence(last.ml_confidence)}"
                if isinstance(last.ml_label, str) and last.ml_label != "none" and pd.notna(last.ml_confidence)
                else "No fault pattern recognized")
    fig.add_hline(y=ALERT_ML_PROBABILITY, line=dict(color=RED, width=1.2, dash="dash"),
                  annotation_text=f"alert {ALERT_ML_PROBABILITY:.0%}", annotation_position="bottom left",
                  annotation_font=dict(color=RED, size=12))
    style(fig, 280)
    fig.update_layout(margin=dict(l=48, r=12, t=64, b=28))
    fig.update_yaxes(range=[0, 1.04], tickformat=".0%")
    heading(fig, 1.06, "Fault classifier, smoothed", note)
    if alert_at is not None:
        fig.add_vline(x=alert_at, line=dict(color="rgba(215,0,21,.45)", width=1, dash="dot"))
    return fig


def detail_banner(robot, joint, r, wo):
    """The message above the joint's charts, in each state the analytics can be in."""
    name = f"{robot} {joint}"
    if r.empty:
        return banner("info", "Waiting", f"Waiting for the first analyzed readings from {name}."), None
    latest = r.iloc[-1]
    if latest.model_count <= WARMUP:
        return banner("info", "Warming up",
                      f"Learning what normal looks like for {name}: {int(latest.model_count)} of {WARMUP} readings so far."), None
    if not latest.alert_active:
        return banner("ok", "Normal", f"{name} is reading normally."), None
    vib, ml = bool(latest.anomaly), (latest.ml_smoothed or 0) >= ALERT_ML_PROBABILITY
    if not (vib or ml):
        return banner("info", "Recovering",
                      f"{name} is reading normally again. Its alert closes after 40 seconds of normal readings."), None
    order = wo[(wo.robot_id == robot) & (wo.joint_id == joint) & (wo.status == "open")] if not wo.empty else wo
    number = f" · WO-{order.number.iloc[0]}" if not order.empty else ""
    cause = (f"{cause_label(latest.ml_label).lower()} suspected ({confidence(latest.ml_confidence)})"
             if isinstance(latest.ml_label, str) and latest.ml_label != "none" and pd.notna(latest.ml_confidence)
             else "fault detected, cause not yet clear")
    events, alert_at = [], None   # (time, sentence), told in the order they happened
    start = runs(r.anomaly_score >= ALARM_THRESHOLD)
    if start is not None:
        events.append((r.timestamp.iloc[start], f"The anomaly score crossed its alarm level at {hms(r.timestamp.iloc[start])}"))
    ml_start = runs(r.ml_smoothed.fillna(0) >= ALERT_ML_PROBABILITY)
    if ml_start is not None:
        events.append((r.timestamp.iloc[ml_start],
                       f"The fault classifier passed {ALERT_ML_PROBABILITY:.0%} at {hms(r.timestamp.iloc[ml_start])}"))
    alert_start = runs(r.alert_active)
    if alert_start is not None and alert_start > 0:
        alert_at = r.timestamp.iloc[alert_start]
    if not order.empty:
        opened = order.opened_at.iloc[0]
        wo = f"WO-{order.number.iloc[0]}"
        same = [i for i, (t, _) in enumerate(events) if abs((t - opened).total_seconds()) < 1]
        if same:
            t, text = events[same[0]]
            events[same[0]] = (t, f"{text}, and {wo} opened")
        else:
            events.append((opened, f"{wo} opened at {hms(opened)}"))
        alert_at = alert_at if alert_at is not None else (opened if opened >= r.timestamp.iloc[0] else None)
    detail = " ".join(f"{text}." for _, text in sorted(events, key=lambda e: e[0])) if events else \
        "The alert opened before this window; choose a longer window to see how it started."
    return banner("alert", f"Alert open{number}", title=f"{robot} · {joint} {JOINT_NAMES[joint]}: {cause}",
                  detail=detail), alert_at


def robot_changed():
    """A robot chosen with the buttons shows its open alert, or J1."""
    st.session_state.f_joint = default_joint(st.session_state.f_robot)


@st.fragment(run_every=5)
def robot_detail():
    """Selectors, banner, robot view and charts. The selectors live inside this fragment, so a click reruns only
    this section, not the whole page."""
    with st.container(key="sec_robot"):
        robot = st.session_state.f_robot
        with st.container(key="ctl", horizontal=True):
            st.segmented_control("Robot", list(ROBOTS), key="f_robot", label_visibility="collapsed", required=True,
                                 on_change=robot_changed, format_func=lambda r: r if r == robot else r.removeprefix("ROBOT-"))
            st.segmented_control("Time window", [2, 5, 10, 30], key="f_minutes", label_visibility="collapsed",
                                 required=True, format_func=lambda m: f"{m} min")
        robot_body(st.session_state.f_robot, st.session_state.f_joint, st.session_state.f_minutes)


def robot_body(robot, joint, minutes):
    data = fetch(f"/api/robots/{robot}", joint=joint, minutes=minutes)
    if data is None:
        show(banner("alert", "Live data is unavailable", "Robot detail returns as soon as the API answers again."))
        return
    joints = frame(data["joints"])
    readings = frame(data["readings"])
    if joints.empty or readings.empty:
        show(banner("info", "No data", f"No readings from {robot} {joint} in the last {minutes} min."))
        return
    r = frame(data["results"])
    states = {s["joint_id"]: s for s in data["joint_states"]}
    orders = fetch("/api/work-orders")
    wo = frame(orders["latest"], times=("opened_at", "closed_at")) if orders and orders["latest"] else pd.DataFrame()
    message, alert_at = detail_banner(robot, joint, r, wo)
    show(message)

    t = now()
    rows = joints.set_index("joint_id")
    view = []
    for j in JOINTS:
        row = rows.loc[j] if j in rows.index else None
        fresh = row is not None and (t - row.timestamp).total_seconds() < 30
        state = states.get(j)
        view.append({"id": j, "name": JOINT_NAMES[j],
                     "position": round(float(row.position_deg), 2) if fresh else None,
                     "temp": round(float(row.motor_temperature_c), 2) if fresh else None,
                     "torque": round(float(row.mean_torque_nm), 2) if row is not None else None,
                     "score": None if state is None else round(float(state["anomaly_score"]), 2),
                     "status": joint_status(state, fresh)})
    left, right = st.columns([1, 2.4])
    with left:
        clicked = robot_view(robot, ROBOTS[robot], view, joint, ALARM_THRESHOLD, key="robot_view")
        if clicked and clicked.get("n") != st.session_state.get("robot_view_seen"):
            st.session_state["robot_view_seen"] = clicked.get("n")
            if clicked.get("joint") in JOINTS and clicked["joint"] != joint:
                st.session_state["f_joint"] = clicked["joint"]
                st.rerun(scope="fragment")
    with right:
        with st.container(key="signals"):
            chart(window_ticks(signals_figure(readings, r, alert_at), minutes), "signals_chart")

    show('<div class="group-title">Anomaly detection and diagnosis</div>')
    if r.empty:
        show(banner("info", "Waiting", f"Waiting for the first analyzed readings from {robot} {joint}."))
    else:
        a, b = st.columns(2)
        with a.container(key="score"):
            chart(window_ticks(score_figure(r, alert_at), minutes), "score_chart")
        with b.container(key="classifier"):
            chart(window_ticks(classifier_figure(r, alert_at), minutes), "classifier_chart")

    with st.container(key="tables"):
        with st.expander(f"Data tables: latest derived results and raw readings · {robot} {joint}, newest 15 rows each"):
            if not r.empty:
                st.markdown("**Derived results** `robot_analytics`")
                derived = r.sort_values("timestamp", ascending=False).head(15)[[
                    "timestamp", "vibration_mm_s", "expected_vibration", "anomaly_score", "anomaly", "ml_label",
                    "ml_confidence", "alert_active"]].copy()
                derived["ml_label"] = derived.ml_label.map(
                    lambda c: cause_label(c) if isinstance(c, str) and c != "none" else "No fault" if c == "none" else "–")
                for flag in ("anomaly", "alert_active"):   # text, not checkboxes that look clickable
                    derived[flag] = derived[flag].map(lambda v: "Yes" if v is True or v == 1 else "–")
                derived["ml_confidence"] = (derived.ml_confidence * 100).clip(upper=99.9)
                st.dataframe(derived, hide_index=True, width="stretch", column_config={
                    "timestamp": st.column_config.DatetimeColumn("Time (UTC)", format="HH:mm:ss"),
                    "vibration_mm_s": st.column_config.NumberColumn("Vibration", format="%.2f"),
                    "expected_vibration": st.column_config.NumberColumn("Expected", format="%.2f"),
                    "anomaly_score": st.column_config.NumberColumn("Score", format="%.1f"),
                    "anomaly": "Anomaly", "ml_label": "Likely cause",
                    "ml_confidence": st.column_config.NumberColumn("Confidence", format="%.1f%%"),
                    "alert_active": "Alert"})
            st.markdown("**Raw readings** `robot_telemetry`")
            raw = readings.sort_values("timestamp", ascending=False).head(15)[[
                "timestamp", "motor_temperature_c", "vibration_mm_s", "torque_nm", "position_deg", "power_w"]]
            st.dataframe(raw, hide_index=True, width="stretch", column_config={
                "timestamp": st.column_config.DatetimeColumn("Time (UTC)", format="HH:mm:ss"),
                "motor_temperature_c": st.column_config.NumberColumn("Motor temp", format="%.1f °C"),
                "vibration_mm_s": st.column_config.NumberColumn("Vibration", format="%.2f mm/s"),
                "torque_nm": st.column_config.NumberColumn("Torque", format="%.1f N·m"),
                "position_deg": st.column_config.NumberColumn("Position", format="%.1f°"),
                "power_w": st.column_config.NumberColumn("Power", format="%.1f W")})


# ------------------------------------------------------------------------------------------------ real robot
OUTCOMES = {(True, True): ("Caught", "ok"), (True, False): ("Missed", "bad"), (False, True): ("False alarm", "warn"),
            (False, False): ("Correctly normal", "idle")}


def real_scores(cycles):
    fig = go.Figure()
    looks = {"Caught": dict(color="#1D1D1F"), "Missed": dict(color="#FFFFFF", line=dict(color=RED, width=1.2),
                                                             pattern=dict(shape="/", fgcolor=RED, size=6, solidity=0.5)),
             "False alarm": dict(color="#E39B00"), "Correctly normal": dict(color="#9E9EA3")}
    for (fault, flagged), (name, _) in OUTCOMES.items():
        part = cycles[(cycles.anomaly == fault) & (cycles.flagged == flagged)]
        if not part.empty:
            fig.add_bar(x=part.seq, y=part.score, name=name, width=0.72, marker=dict(cornerradius=2, **looks[name]),
                        customdata=part.label, hovertemplate="%{customdata}<br>score %{y:,.0f}<extra>" + name + "</extra>")
    threshold = float(cycles.threshold.iloc[-1])
    fig.add_hline(y=threshold, line=dict(color=RED, width=1, dash="dash"))
    fig.add_annotation(text=f"alarm<br>{threshold:,.0f}", x=1, xref="paper", y=np.log10(threshold), yref="y",   # log axis
                       xanchor="left", yanchor="middle", xshift=6, showarrow=False, align="left",
                       font=dict(color=RED, size=12))
    style(fig, 340)
    fig.update_layout(barmode="overlay", hovermode="closest", showlegend=True, margin=dict(l=48, r=52, t=64, b=70),
                      legend=dict(orientation="h", x=0, xanchor="left", y=-0.2, yanchor="top", font=dict(size=12, color=MUTED)))
    fig.update_xaxes(showticklabels=False, showspikes=False, title=dict(text="Older → newer · log scale", font=dict(size=12)))
    low, high = min(cycles.score.min(), threshold), max(cycles.score.max(), threshold)
    fig.update_yaxes(type="log", range=[np.log10(low) - 0.15, np.log10(high) + 0.15], dtick=1, tickformat=",.0f")
    faults, normal = cycles[cycles.anomaly], cycles[~cycles.anomaly]
    caught, missed, false = int(faults.flagged.sum()), int((~faults.flagged).sum()), int(normal.flagged.sum())
    note = f"{caught} caught, {missed} missed, " + (plural(false, "false alarm") if false else "no false alarms")
    heading(fig, 1.06, f"Anomaly score, last {len(cycles)} cycles", note)
    return fig


@st.fragment(run_every=5)
def real_robot():
    data = fetch("/api/real-robot")
    if data is None:
        show('<div class="tile empty">Real robot data is unavailable right now.</div>')
        return
    cycles = frame(data["cycles"], times=("processed_at",))
    if cycles.empty:
        show('<div class="tile empty">Preparing the real robot data. The first cycles appear a few minutes after the '
                'pipeline starts.</div>')
        return
    last = cycles.iloc[-1]
    outcome, kind = OUTCOMES[(bool(last.anomaly), bool(last.flagged))]
    caught = f"{data['caught'] / data['faults']:.0%}" if data["faults"] else "–"
    false = f"{data['false_alarms'] / data['normal']:.1%}" if data["normal"] else "–"
    show(f"""<div class="real-row num">
<div class="tile" style="padding: 24px"><div class="big">{caught}</div><div class="what">of faults caught, last 24 hours</div>
<div class="of">{data['caught']:,} of {data['faults']:,} · offline study: 69%</div></div>
<div class="tile" style="padding: 24px"><div class="big">{false}</div><div class="what">false alarms, last 24 hours</div>
<div class="of">{data['false_alarms']:,} of {data['normal']:,} normal cycles · offline study: 2.4%</div></div>
<div class="tile latest" style="padding: 24px"><div style="display: flex; justify-content: space-between; gap: 8px">
<small>Latest cycle · voraus-AD #{int(last["sample"])}</small><span class="pill {kind}">{outcome}</span></div>
<div class="label">{escape(last.label) if bool(last.anomaly) else "No fault"}</div>
<p>Score {last.score:,.0f}, alarm at {last.threshold:,.0f}. Furthest from normal: {escape(last.top_summary)}
({f"{last.top_deviation:+.1f}".replace("-", "−")}σ). Cycle time {last.duration_s:.1f} s.</p></div></div>""")
    with st.container(key="realscores"):
        chart(real_scores(cycles), "realscores_chart")


# ------------------------------------------------------------------------------------------------ pipeline
ARROW = ('<svg width="22" height="10" viewBox="0 0 22 10" aria-hidden="true"><path d="M0 5h20M16 1l4 4-4 4" fill="none" '
         'stroke="#AEAEB2" stroke-width="1.5"/></svg>')


def health_rows(pipe, real):
    """Each step judged by how fresh its data is: amber when it falls behind, red when it stops."""
    def row(name, value, tone):
        return f'<div class="r"><span>{name}</span><b class="{tone}">{value}</b></div>'
    if pipe is None:
        return row("Pipeline", "Not available", "bad")
    rows = []
    latest = pipe["latest_reading"]
    if latest is None:
        rows.append(row("Readings arriving", "Waiting for the first reading", "warn"))
    else:
        age = (now() - pd.Timestamp(latest)).total_seconds()
        rows.append(row("Readings arriving", f"{'OK' if age <= STALE_AFTER else 'Late' if age <= 60 else 'Stopped'} · {ago(age)}",
                        "ok" if age <= STALE_AFTER else "warn" if age <= 60 else "bad"))
    for name, key in (("Raw table", "seconds_to_raw_table"), ("Analytics results", "seconds_to_derived_table")):
        v = pipe[key]
        if v is None:
            rows.append(row(name, "No data in the last minute", "warn"))
        else:
            v = float(v)
            rows.append(row(name, f"{'OK' if v <= 10 else 'Behind' if v <= 60 else 'Stopped'} · {v:.2f} s behind" if v < 10
                            else f"{'Behind' if v <= 60 else 'Stopped'} · {v:.0f} s", "ok" if v <= 10 else "warn" if v <= 60 else "bad"))
    dead = pipe.get("dead_letters_24h", 0)
    rows.append(row("Dead letters, 24 h", f"{dead:,}", "ok" if not dead else "warn"))
    if real and real["cycles"]:
        age = (now() - pd.Timestamp(real["cycles"][-1]["processed_at"])).total_seconds()
        rows.append(row("Real-robot replay", "OK" if age <= 60 else f"Stopped · {ago(age).replace(' ago', '')} ago",
                        "ok" if age <= 60 else "bad"))
    else:
        rows.append(row("Real-robot replay", "Not started", "warn"))
    return "".join(rows)


def nightly_table(nightly):
    if not nightly or not nightly["days"]:
        return '<div class="empty" style="padding: 12px 0 0">The first nightly report appears after 00:30 UTC.</div>'
    days = sorted(nightly["days"], key=lambda d: d["day"])
    checks = nightly["checks"]
    head = "".join(f"<th>{pd.Timestamp(d['day']):%b %-d}</th>" for d in days)

    def cells(fn):
        return "".join(f"<td>{fn(d)}</td>" for d in days)

    def quality(d):
        day = [c for c in checks if c["day"] == d["day"]]
        if not day:
            return '<span class="pill idle">Not run</span>'
        fails = [c for c in day if c["status"] == "fail"]
        warns = [c for c in day if c["status"] == "warn"]
        notes = "; ".join(f'{c["check_name"].replace("_", " ")}: {c["detail"]}' for c in fails + warns)
        if fails:
            return f'<span class="pill bad" title="{escape(notes)}">{len(fails)} failed</span>'
        if warns:
            return f'<span class="pill warn" title="{escape(notes)}">{len(warns)} warning{"s" if len(warns) > 1 else ""}</span>'
        return '<span class="pill ok">Passed</span>'

    def falses(d):
        n = d["false_work_orders"]
        return "–" if n is None else (f'<span class="warnv">{n}</span>' if n >= 5 else str(n))

    rows = [("Faults caught", lambda d: f"{d['caught']:,} / {d['faults']:,}"),
            ("Right cause", lambda d: share(d["cause_correct"], d["caught"])),
            ("Median time to detect",
             lambda d: span(d["median_seconds_to_work_order"]) if d["median_seconds_to_work_order"] is not None else "–"),
            ("False alarms", falses), ("Data quality", quality)]
    body = "".join(f"<tr><td>{name}</td>{cells(fn)}</tr>" for name, fn in rows)
    latest_warn = [c for c in checks if c["day"] == days[-1]["day"] and c["status"] != "pass"]
    foot = (f'<div class="foot">{pd.Timestamp(days[-1]["day"]):%b %-d} · '
            + "; ".join(escape(c["detail"]) for c in latest_warn) + ".</div>") if latest_warn else ""
    return f'<div class="tscroll"><table class="t num"><tr><th>Check</th>{head}</tr>{body}</table></div>{foot}'


@st.fragment(run_every=5)
def pipeline():
    pipe, real, nightly = fetch("/api/pipeline"), fetch("/api/real-robot"), fetch("/api/nightly-checks")
    rate = f"{pipe['events_per_second']:.0f} events/s" if pipe else "–"
    raw = f"{float(pipe['seconds_to_raw_table']):.2f} s" if pipe and pipe["seconds_to_raw_table"] is not None else "–"
    show(f"""<div class="tile flow num">
<div class="step"><b>4 robots</b><span>24 joints, every 2 s</span></div><div class="arrow">{rate}{ARROW}</div>
<div class="step"><b>Producer</b><span>keyed by robot</span></div><div class="arrow">{ARROW}</div>
<div class="step"><b>Kafka</b><span>4 partitions</span></div><div class="arrow">{ARROW}</div>
<div class="step consumers"><small>Consumers</small><b style="display: inline">Storage</b> raw readings<br>
<b style="display: inline">Analytics</b> CUSUM + classifier<br><b style="display: inline">Maintenance</b> work orders</div>
<div class="arrow">{raw + " behind" if pipe and pipe["seconds_to_raw_table"] is not None else raw}{ARROW}</div><div class="step"><b>PostgreSQL</b><span>raw · derived · orders</span></div>
<div class="arrow">{ARROW}</div><div class="step"><b>This page</b><span>refreshes every few seconds</span></div></div>""")
    left, right = st.columns([1, 2.6])
    show(f'<div class="tile health num"><h3>System health</h3><div class="lead">Judged from how fresh each table\'s data is.'
              f'</div>{health_rows(pipe, real)}</div>', left)
    show(f'<span id="nightly" class="rt-anchor"></span><div class="tile nightly"><h3>Nightly checks</h3><div class="lead">Each night at 00:30 UTC, a scheduled job grades the '
               f'live fleet\'s day of detections and checks its data.</div>{nightly_table(nightly)}</div>', right)


# ------------------------------------------------------------------------------------------------ page
def section(anchor, title, sub, extra=""):
    show(f'<span id="{anchor}" class="rt-anchor"></span><div class="head-row"><div><h2 class="h2">{title}{extra}</h2>'
            f'<p class="sub">{sub}</p></div></div>')


# Clicks on cards, rows and joints are applied here, before the controls are drawn.
for kind in ("robot", "joint"):
    if f"pending_{kind}" in st.session_state:
        st.session_state[f"f_{kind}"] = st.session_state.pop(f"pending_{kind}")
if "f_robot" not in st.session_state:   # first visit: show the newest open alert, if there is one
    first = next((s for s in (fetch("/api/fleet") or {"model_states": []})["model_states"] if s["alert_active"]), None)
    st.session_state["f_robot"], st.session_state["f_joint"] = ((first["robot_id"], first["joint_id"]) if first
                                                               else ("ROBOT-03", "J2"))
st.session_state.setdefault("f_joint", "J1")
st.session_state.setdefault("f_minutes", 5)

show('<span id="top" class="rt-anchor"></span>')
header()
overview()

section("maintenance", "Maintenance", "Work orders the system opened, and whether each named the right cause.")
maintenance()

section("robot", "Robot detail", "One joint's live signals and what the detectors make of them. Times in UTC.")
robot_detail()

section("real", "Real robot", f'The same approach, applied to recorded cycles from a real six-axis arm, replayed at their recorded '
        f'pace.<sup>2</sup> It catches fewer faults than in simulation: each cycle is scored on its own, and some fault '
        f'types, like the gripper losing the can it carries, look much like normal cycles. <a href="{STUDY_URL}" target="_blank" rel="noopener">How the '
        f'detector works ›</a>', extra=' <span class="pill idle" style="vertical-align: middle; margin-left: 8px">Recorded data</span>')
real_robot()

section("pipeline", "Pipeline", "How a reading travels from a joint to this page, and how healthy each step is.")
pipeline()

show(f"""<div class="footer"><div>1. From a 24-hour held-out simulation of a four-robot cell, on seeds the models never saw in
training.</div><div>2. Recorded on a real six-axis robot arm doing pick-and-place: <a href="{VORAUS_URL}" target="_blank"
rel="noopener">voraus-AD</a> (Brockmann et al., 2024), CC BY-NC-SA 4.0.</div>
<div class="end"><span>Simulated fleet and recorded real-robot data. Not a validated safety or maintenance system.</span>
<span>Built by Annemarie Horn · <a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a></span></div></div>""")

if st.session_state.pop("scroll_to", None):
    # A new marker each time: Streamlit reuses an identical snippet without running its script again.
    st.session_state["scrolls"] = st.session_state.get("scrolls", 0) + 1
    components.html(f"""<script>/* {st.session_state.scrolls} */ setTimeout(() => {{
const t = window.parent.document.getElementById("robot");
if (t) t.scrollIntoView({{behavior: "smooth", block: "start"}}); }}, 400);</script>""", height=0)
