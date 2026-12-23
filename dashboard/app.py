"""RoboTrack: read-only live dashboard. No telemetry is generated here."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import base64
import json
import os
from datetime import datetime, timezone
from html import escape

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from robotrack.analytics import ALARM_THRESHOLD, ALERT_ML_PROBABILITY, ML_WARMUP, WARMUP
from robotrack.maintenance import label as cause_label
from robotrack.generator import ROBOTS, JOINTS
from robot_view import robot_view

REPO_URL = "https://github.com/annemariehorn/RoboTrack"
API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
JOINT_NAMES = {"J1": "base", "J2": "shoulder", "J3": "elbow", "J4": "forearm", "J5": "wrist", "J6": "flange"}
ASSETS = Path(__file__).resolve().parent / "assets"

# Palette: near-black surfaces with one yellow accent.
BG, PANEL, CARD, LINE = "#0B0B0B", "#121212", "#161616", "#242424"
TEXT, MUTED, FAINT = "#F2F2EE", "#9A9A92", "#5F5F59"
ACCENT, ACCENT_SOFT = "#E8E145", "rgba(232, 225, 69, 0.38)"
GOOD, BAD, WARN = "#5BD67D", "#FF6B5E", "#E8B145"
GRID = "rgba(255, 255, 255, 0.07)"
FONT = "Manrope, Inter, system-ui, sans-serif"

st.set_page_config(page_title="RoboTrack | Robot fleet monitoring", page_icon="⚙️", layout="wide",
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
[data-testid="stHeader"] {{display: none;}}
[data-testid="stMain"], [data-testid="stAppViewContainer"], html {{scroll-behavior: smooth;}}
/* Streamlit sizes blocks to their section's full width including padding; keep them inside it. */
[data-testid="stElementContainer"], [data-testid="stMarkdown"] {{max-width: 100%;}}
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
/* Streamlit 1.5x+ draws the change line as a coloured pill; keep it as plain coloured text */
[data-testid="stMetricDelta"] {{background: transparent !important; padding: 0 !important; border-radius: 0 !important;}}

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
[data-testid="stExpander"] summary {{padding: 14px 18px !important;}}
[data-testid="stExpander"] summary > span {{width: 100%; flex-direction: row-reverse; justify-content: space-between;}}
@media (max-width: 720px) {{
  .rt-nav {{flex-wrap: wrap; gap: 14px; padding-bottom: 16px;}}
  .rt-chip {{display: none;}}
  .st-key-panel_kpi, .st-key-panel_fleet, .st-key-panel_viz {{padding: 16px 14px 18px; border-radius: 18px;}}
  [data-testid="stMetricValue"] {{font-size: 1.9rem !important;}}
}}
/* Hero: rendered robot image on the right, copy over a fade on the left */
.rt-hero {{--h: 420px; position: relative; height: var(--h); border-radius: 22px; overflow: hidden; border: 1px solid {LINE};
  background: {BG} url(app/static/hero.webp) right center / auto 100% no-repeat; margin-bottom: 18px;}}
.rt-hero:before {{content: ""; position: absolute; inset: 0;
  background: linear-gradient(90deg, {BG} 41%, rgba(11, 11, 11, 0) 63%);}}
.rt-hero-copy {{position: relative; padding: 40px 52px; max-width: 660px;}}
.rt-kicker {{color: {ACCENT}; font-size: .78rem; font-weight: 700; letter-spacing: .16em;}}
.rt-h1 {{color: {TEXT}; font-size: 2.6rem; line-height: 1.08; font-weight: 760; letter-spacing: -.018em;
  margin: 12px 0 14px;}}
.rt-lede {{color: #A3A39B; font-size: 1rem; line-height: 1.55; margin: 0 0 22px; max-width: 560px;}}
.rt-stats {{display: flex; gap: 30px;}}
.rt-stats b {{display: block; color: {TEXT}; font-size: 1.38rem; font-weight: 750; white-space: nowrap;}}
.rt-stats span {{color: #8A8A82; font-size: .78rem;}}
.rt-note {{color: {FAINT}; font-size: .72rem; margin-top: 8px;}}
.rt-demo {{position: absolute; right: 20px; top: 18px; color: {GOOD}; border: 1px solid rgba(91, 214, 125, .35);
  background: rgba(11, 11, 11, .6); border-radius: 999px; padding: 6px 12px; font-size: .76rem; font-weight: 600;}}
/* Live callout pinned to the shoulder joint of the pictured robot: 64.4% across and 70.4% down a 1200 x 380
   image drawn at the hero's height, right-aligned. 3.158 * (1 - .644) = 1.124 */
.rt-pin {{display: block; position: absolute; right: calc(var(--h) * 1.124 - 7px); top: calc(var(--h) * .704 - 7px);
  width: 14px; height: 14px; border-radius: 50%; background: {BG}; border: 3px solid {ACCENT};
  animation: rt-ping 2s ease-out infinite;}}
@keyframes rt-ping {{0% {{box-shadow: 0 0 0 0 rgba(232, 225, 69, .55);}} 100% {{box-shadow: 0 0 0 14px rgba(232, 225, 69, 0);}}}}
.rt-call {{position: absolute; right: calc(var(--h) * 1.124 - 225px); top: calc(var(--h) * .704 - 84px);
  background: rgba(18, 18, 18, .84); border: 1px solid #2C2C2C; border-radius: 12px; padding: 9px 12px;
  color: {TEXT}; font-size: .8rem; line-height: 1.45; backdrop-filter: blur(6px);}}
.rt-call small {{color: #8A8A82; font-size: .68rem; display: block; letter-spacing: .04em;}}
.rt-call i {{display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 6px;
  vertical-align: 1px; background: {GOOD};}}
.rt-call i.bad {{background: {BAD};}}
.rt-call i.idle {{background: {MUTED};}}

/* Fleet cards are buttons: an invisible Streamlit button covers each card */
[class*="st-key-robot_"] {{position: relative;}}
[class*="st-key-robot_"] [data-testid="stElementContainer"]:has(.stButton) {{position: absolute; inset: 0;
  z-index: 2; margin: 0;}}
[class*="st-key-robot_"] .stButton, [class*="st-key-robot_"] .stButton button {{width: 100%; height: 100%;}}
[class*="st-key-robot_"] .stButton button {{opacity: 0; cursor: pointer;}}
.rt-robot {{transition: border-color .2s, transform .2s;}}
[class*="st-key-robot_"]:hover .rt-robot {{border-color: #45452A; transform: translateY(-2px);}}
.rt-robot-go {{margin-top: 12px; font-size: .76rem; font-weight: 600; color: {MUTED};}}
.rt-robot.sel .rt-robot-go {{color: {ACCENT};}}

/* Maintenance work orders */
.st-key-panel_maint {{background: {PANEL}; border: 1px solid {LINE}; border-radius: 22px; padding: 22px 24px 24px;
  margin-bottom: 18px;}}
.st-key-wo_list {{gap: 8px !important;}}
[class*="st-key-wo_"]:not(.st-key-wo_list) {{position: relative;}}
[class*="st-key-wo_"]:not(.st-key-wo_list) [data-testid="stElementContainer"]:has(.stButton) {{position: absolute;
  inset: 0; z-index: 2; margin: 0;}}
[class*="st-key-wo_"] .stButton, [class*="st-key-wo_"] .stButton button {{width: 100%; height: 100%;}}
[class*="st-key-wo_"] .stButton button {{opacity: 0; cursor: pointer;}}
.rt-wo {{display: grid; grid-template-columns: 1.05fr 1.25fr 1.5fr .8fr 1.25fr 1.25fr; gap: 4px 14px;
  align-items: center; background: {CARD}; border: 1px solid {LINE}; border-radius: 14px; padding: 10px 14px;
  transition: border-color .2s;}}
[class*="st-key-wo_"]:hover .rt-wo {{border-color: #45452A;}}
.rt-wo.sel {{border-color: rgba(232, 225, 69, .55);}}
.rt-nightly-wrap {{overflow-x: auto; padding: 0 18px 10px;}}
.rt-nightly {{width: 100%; border-collapse: collapse; font-size: .84rem; font-variant-numeric: tabular-nums;}}
.rt-nightly th {{color: {MUTED}; font-weight: 600; font-size: .7rem; text-align: right; padding: 4px 10px 8px;
  border-bottom: 1px solid {LINE}; white-space: nowrap;}}
.rt-nightly td {{color: {TEXT}; text-align: right; padding: 8px 10px; border-bottom: 1px solid rgba(255, 255, 255, .04);
  white-space: nowrap;}}
.rt-nightly th:first-child, .rt-nightly td:first-child {{text-align: left; padding-left: 0;}}
.rt-nightly td span {{color: {MUTED}; font-size: .74rem; margin-left: 6px;}}
.rt-nightly tr:last-child td {{border-bottom: 0;}}
.rt-nightly, .rt-nightly tr, .rt-nightly th, .rt-nightly td {{border-left: 0; border-right: 0; border-top: 0;
  background: transparent;}}
.rt-wo span {{display: block; color: {MUTED}; font-size: .7rem;}}
.rt-wo b {{color: {TEXT}; font-size: .86rem; font-weight: 650;}}
.rt-wo .num {{color: {ACCENT}; font-weight: 800; letter-spacing: .02em;}}
.rt-wo .act {{grid-column: 1 / -1; color: {MUTED}; font-size: .78rem; border-top: 1px dashed {LINE}; padding-top: 6px;}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > .st-key-wo_list),
[data-testid="stVerticalBlockBorderWrapper"]:has(> .st-key-wo_list) {{scrollbar-width: thin;
  scrollbar-color: #3a3a36 transparent;}}
.st-key-wo_list {{padding-right: 4px;}}
.st-key-more_orders button {{background: transparent; border: 1px solid {LINE}; border-radius: 999px; color: {MUTED};
  font-size: .82rem; font-weight: 600; padding: 4px 18px; min-height: 0;}}
.st-key-more_orders button:hover {{border-color: #45452A; color: {TEXT};}}
.rt-wo .ok {{color: {GOOD};}}
.rt-wo .miss {{color: {BAD};}}
.rt-sev {{display: inline-block; border-radius: 999px; padding: 2px 9px; font-size: .72rem; font-weight: 700;}}
.rt-sev.High {{color: {BAD}; background: rgba(255, 107, 94, .12);}}
.rt-sev.Medium {{color: #E8B145; background: rgba(232, 177, 69, .12);}}
.rt-sev.Low {{color: {MUTED}; background: rgba(255, 255, 255, .06);}}
.rt-empty {{color: {MUTED}; font-size: .88rem; padding: 18px; border: 1px dashed {LINE}; border-radius: 14px;
  text-align: center;}}

/* Real robot replay */
.st-key-panel_real {{background: {PANEL}; border: 1px solid {LINE}; border-radius: 22px; padding: 22px 24px 24px;
  margin-bottom: 18px;}}
.rt-real-head {{display: flex; align-items: center; gap: 12px; flex-wrap: wrap;}}
.rt-real-now {{background: {CARD}; border: 1px solid {LINE}; border-radius: 18px; padding: 16px 18px; height: 100%;}}
.rt-real-now small {{display: block; color: {MUTED}; font-size: .74rem; margin-bottom: 6px;}}
.rt-real-now .what {{display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px;}}
.rt-real-now .what b {{font-size: 1.25rem; font-weight: 700; color: {TEXT};}}
.rt-real-now .rt-row b {{font-variant-numeric: tabular-nums;}}
.st-key-real_kpis [data-testid="stMetricDelta"] svg {{display: none;}}   /* counts, not trends: no arrow */
.rt-source {{color: {FAINT}; font-size: .72rem; margin-top: 10px;}}
.rt-source a {{color: {MUTED} !important;}}

/* Pipeline diagram */
.st-key-panel_pipe {{background: {PANEL}; border: 1px solid {LINE}; border-radius: 22px; padding: 22px 24px 24px;
  margin-bottom: 18px;}}
.rt-flow {{overflow-x: auto;}}
.rt-flow svg {{display: block; width: 100%; min-width: 760px; height: auto;}}
.rt-flow .node {{fill: {CARD}; stroke: #2E2E2E;}}
.rt-flow .node.hot {{stroke: rgba(232, 225, 69, .45);}}
.rt-flow .t {{fill: {TEXT}; font-size: 15px; font-weight: 700;}}
.rt-flow .s {{fill: {MUTED}; font-size: 11.5px;}}
.rt-flow .wire {{fill: none; stroke: #34342F; stroke-width: 2;}}
.rt-flow .dot {{fill: {ACCENT};}}
.rt-pipe-stats {{display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-top: 6px;}}
.rt-pipe-stats div {{background: {CARD}; border: 1px solid {LINE}; border-radius: 14px; padding: 12px 14px;}}
.rt-pipe-stats span {{display: block; color: {MUTED}; font-size: .74rem;}}
.rt-pipe-stats b {{color: {TEXT}; font-size: 1.15rem; font-weight: 700; font-variant-numeric: tabular-nums;}}
@media (max-width: 1100px) {{
  .rt-hero-copy {{max-width: 520px;}}
  .rt-pipe-stats {{grid-template-columns: repeat(2, minmax(0, 1fr));}}
  .rt-pin, .rt-call {{display: none;}}
}}
@media (max-width: 720px) {{
  .rt-hero {{height: auto; background-size: 190% auto; background-position: 76% 0;}}
  .rt-hero:before {{background: linear-gradient(180deg, rgba(11, 11, 11, 0) 0, rgba(11, 11, 11, .2) 120px, {BG} 215px);}}
  .rt-hero-copy {{padding: 200px 20px 24px;}}
  .rt-h1 {{font-size: 1.9rem;}}
  .rt-stats {{gap: 18px;}}
  .rt-stats b {{font-size: 1.15rem;}}
  .rt-demo {{right: 12px; top: 12px;}}
  .rt-pipe-stats {{grid-template-columns: 1fr;}}
  .rt-wo {{grid-template-columns: 1fr 1fr;}}
}}
/* Section bar: stays pinned to the top while scrolling */
/* The bar updates live, so Streamlit wraps it in its own block: pin that wrapper, not the element inside it. */
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] >
  [data-testid="stElementContainer"] .rt-jump) {{position: sticky; top: 8px; z-index: 60;}}
.rt-jump {{display: flex; align-items: center; gap: 6px; padding: 7px; margin-bottom: 6px; overflow-x: auto;
  scrollbar-width: none; background: rgba(11, 11, 11, .82); backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px); border: 1px solid {LINE}; border-radius: 999px;}}
.rt-jump::-webkit-scrollbar {{display: none;}}
.rt-jump b {{color: {FAINT}; font-size: .7rem; font-weight: 700; letter-spacing: .14em; text-transform: uppercase;
  white-space: nowrap; padding: 0 8px 0 12px;}}
/* Each link is a filled, outlined pill so it reads as a button, not page text. */
.rt-jump a {{display: flex; align-items: center; gap: 8px; white-space: nowrap; color: {TEXT} !important;
  text-decoration: none !important; font-size: .86rem; font-weight: 600; padding: 7px 15px; border-radius: 999px;
  background: #1a1a1a; border: 1px solid #2e2e2e; box-shadow: inset 0 1px 0 rgba(255, 255, 255, .04);
  transition: background .15s, color .15s, border-color .15s;}}
.rt-jump a:hover {{color: {ACCENT} !important; background: #1f1f12; border-color: #5a5a2c;}}
.rt-jump a span {{color: {MUTED}; font-weight: 500;}}
.rt-jump i {{width: 7px; height: 7px; border-radius: 50%; background: {GOOD};}}
.rt-jump i.bad {{background: {BAD}; box-shadow: 0 0 0 3px rgba(255, 107, 94, .2);}}
.rt-jump em {{font-style: normal; background: {BAD}; color: #160806; border-radius: 999px; min-width: 19px;
  padding: 1px 6px; font-size: .72rem; font-weight: 800; text-align: center;}}
.rt-jump .top {{margin-left: auto;}}
.rt-anchor {{display: block; height: 0; scroll-margin-top: 124px;}}
@media (max-width: 720px) {{
  .rt-jump a {{padding: 7px 12px; font-size: .82rem;}}
  .rt-jump a span, .rt-jump b {{display: none;}}
  .rt-jump .top {{order: -1; margin-left: 0;}}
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
<span id="top" class="rt-anchor"></span>
<div class="rt-nav">
  <div class="rt-brand">{LOGO}<div class="rt-word">ROBOTRACK</div></div>
  <div class="rt-actions">
    <span class="rt-chip">UTC</span>
    <a class="rt-btn" href="{REPO_URL}" target="_blank" rel="noopener">View source ↗</a>
  </div>
</div>
""", unsafe_allow_html=True)


@st.fragment(run_every=5)
def section_bar():
    """Jump links to each section, pinned to the top, with live counts from the work orders."""
    open_orders = robots = 0
    try:
        counts = [r["open"] for r in api("/api/fleet")["open_work_orders"]]
        open_orders, robots = sum(counts), len(counts)
    except Exception:
        pass  # API not reachable yet: show the links without counts
    robot, joint = selected("f_robot", "ROBOT-03"), selected("f_joint", "J2")
    fleet = (f'<i class="bad" title="{robots} robot{"s" if robots != 1 else ""} with an open work order"></i>'
             if robots else '<i title="No open work orders"></i>')
    badge = f'<em title="{open_orders} open work order{"s" if open_orders != 1 else ""}">{open_orders}</em>' \
        if open_orders else ""
    st.markdown(f"""<nav class="rt-jump" aria-label="Page sections">
  <b>Jump to</b>
  <a href="#fleet" target="_self">{fleet}Fleet</a>
  <a href="#maintenance" target="_self">Maintenance{badge}</a>
  <a href="#detail" target="_self">Robot detail<span>{robot.replace("ROBOT-", "R-")} · {joint}</span></a>
  <a href="#real" target="_self">Real robot</a>
  <a href="#pipeline" target="_self">Data pipeline</a>
  <a class="top" href="#top" target="_self">↑ Top</a>
</nav>""", unsafe_allow_html=True)


SESSION = requests.Session()


def api(path, **params):
    """All data comes from the RoboTrack API; the dashboard has no database access of its own."""
    response = SESSION.get(f"{API_URL}{path}", params=params, timeout=5)
    response.raise_for_status()
    return response.json()


def frame(rows, times=("timestamp",)):
    """Rows from the API as a DataFrame, with its time columns parsed (UTC)."""
    df = pd.DataFrame(rows)
    for column in times:
        if column in df:
            df[column] = pd.to_datetime(df[column], utc=True)
    return df


def when(value):
    return None if value is None else pd.Timestamp(value)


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
    st.plotly_chart(fig, width="stretch", theme=None, key=key, config={"displayModeBar": False})


def card(name, title, note=""):
    box = st.container(key=f"card_{name}")
    box.markdown(f'<div class="rt-card-title"><b>{escape(title)}</b><span>{escape(note)}</span></div>',
                 unsafe_allow_html=True)
    return box


def confidence(value):
    """A model is never certain: anything that would round to 100% shows as over 99%."""
    return ">99%" if value >= 0.995 else f"{value:.0%}"


def pct(now, before):
    return None if not before else f"{round((now - before) / before * 100, 1) + 0.0:+.1f}% vs 5 min ago"


def selected(key, default):
    value = st.session_state.get(key)
    return default if value is None else value


def hero_stats():
    """Headline numbers from the 24-hour held-out run (long_run in docs/model-evaluation.json)."""
    try:
        r = json.loads((Path(__file__).resolve().parents[1] / "docs" / "model-evaluation.json").read_text())
        r = r["long_run"]
        accuracy = f"{r['diagnosis_accuracy']:.1%}".replace(".0%", "%")  # 99.6%, not a rounded-up 100%
        stats = [(f"{r['episodes_with_work_order']} / {r['fault_episodes']}", "faults caught"),
                 (f"{r['median_seconds_to_work_order']:.0f} s", "median time to a work order"),
                 (accuracy, "diagnosed correctly")]
    except (OSError, KeyError, TypeError, ValueError):
        return ""
    return "".join(f"<div><b>{v}</b><span>{t}</span></div>" for v, t in stats)


HERO_STATS = hero_stats()


def hero(callout=""):
    st.markdown(f"""
<div class="rt-hero">
  <div class="rt-hero-copy">
    <div class="rt-kicker">PREDICTIVE MAINTENANCE</div>
    <div class="rt-h1">Real-time condition monitoring for a robot fleet</div>
    <p class="rt-lede">RoboTrack reads all 24 joints across the fleet every two seconds. When a joint starts to
    wear, it opens a work order naming the robot, the joint and the likely cause, so the repair goes on the
    maintenance schedule instead of interrupting a shift.</p>
    <div class="rt-stats">{HERO_STATS}</div>
    <div class="rt-note">Simulation testing: a 24-hour held-out run of a modeled four-robot cell.</div>
  </div>
  <span class="rt-demo">● Live demo · simulated fleet</span>
  {callout}
</div>""", unsafe_allow_html=True)


def joint_state(rows):
    """Status word for one joint's latest analytics row (None if there is no row)."""
    if rows is None or rows.empty:
        return "calibrating"
    row = rows.iloc[0]
    if row.model_count <= WARMUP:
        return "calibrating"
    return "anomaly" if row.alert_active else "normal"


def pick(kind, value):
    """Select a robot or joint from a click inside a fragment, then rerun the whole page.

    Widget values cannot change after the widget is drawn, so the choice is applied at the top of the
    next full run, before the filter controls are created.
    """
    st.session_state[f"pending_{kind}"] = value
    st.rerun(scope="app")


@st.fragment(run_every=2)
def overview():
    """KPI cards and robot status. Only the newest seconds of each table are scanned."""
    try:
        data = api("/api/fleet")
    except Exception:
        hero()
        st.error("Live data is unavailable. Check that the API, database and pipeline services are running.")
        return
    summary = {"latest": when(data["latest_reading"]), "stored": data["stored_readings"]}
    fleet, earlier, states = frame(data["readings"]), frame(data["five_minutes_earlier"]), frame(data["model_states"])
    last_minute = data["readings_last_minute"]
    open_orders = frame(data["open_work_orders"], times=())

    callout = ""
    shoulder = fleet[(fleet.robot_id == "ROBOT-01") & (fleet.joint_id == "J2")] if not fleet.empty else fleet
    if not shoulder.empty:
        state = joint_state(states[(states.robot_id == "ROBOT-01") & (states.joint_id == "J2")]
                            if not states.empty else None)
        dot = {"normal": "", "anomaly": "bad", "calibrating": "idle"}[state]
        callout = (f'<span class="rt-pin"></span><div class="rt-call"><small>ROBOT-01 · J2 SHOULDER</small>'
                   f'<i class="{dot}"></i>{state.capitalize()} · {shoulder.motor_temperature_c.iloc[0]:.1f} °C</div>')
    hero(callout)

    with st.container(key="panel_kpi"):
        head, status = st.columns([3, 2], vertical_alignment="center")
        head.markdown('<span id="fleet" class="rt-anchor"></span><p class="rt-panel-title">Fleet overview</p>',
                      unsafe_allow_html=True)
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
        alerts = 0 if recent.empty else int(recent.alert_active.sum())
        temp_now, power_now = fleet.motor_temperature_c.mean(), fleet.power_w.sum()
        temp_before = None if earlier.empty else earlier.motor_temperature_c.mean()
        power_before = None if earlier.empty else earlier.power_w.sum()

        left, right = st.columns([3, 2], gap="large")
        with left:
            with st.container(key="kpi_fleet"):
                a, b, c = st.columns(3)
                a.metric(":material/stacked_line_chart: Events, last 14 days", f"{summary['stored']:,}",
                         delta=f"+{last_minute:,} last minute",
                         help="Joint readings kept in PostgreSQL. Readings older than 14 days are pruned "
                              "automatically, so this levels off after two weeks of running.")
                b.metric(":material/precision_manufacturing: Active robots",
                         f"{fresh.robot_id.nunique()} / {len(ROBOTS)}",
                         help="Robots with a new reading in the last 15 seconds.")
                c.metric(":material/bolt: Fleet power", f"{power_now:,.0f} W",
                         delta=pct(power_now, power_before), delta_color="off",
                         help="Estimated electrical power of all 24 joints, from the latest readings.")
        with right:
            with st.container(key="kpi_condition"):
                d, e = st.columns(2)
                change = None if temp_before is None else round(temp_now - temp_before, 1) + 0.0
                d.metric(":material/device_thermostat: Mean motor temp", f"{temp_now:.1f} °C",
                         delta=None if change is None else f"{change:+.1f} °C vs 5 min ago",
                         delta_color="inverse" if change else "off")   # no change: grey, not a red "rise"
                e.metric(":material/vibration: Flagged joints", f"{alerts} / {len(ROBOTS) * len(JOINTS)}",
                         help="Joints with an open alert, raised by the vibration model or the fault classifier.")

    chosen = selected("f_robot", "ROBOT-03")
    orders = dict(zip(open_orders.robot_id, open_orders.open)) if not open_orders.empty else {}
    with st.container(key="panel_fleet"):
        st.markdown('<p class="rt-panel-title">Fleet status</p>', unsafe_allow_html=True)
        for column, (rid, task) in zip(st.columns(4), ROBOTS.items()):
            current = fresh[fresh.robot_id == rid]
            flags = recent[recent.robot_id == rid] if not recent.empty else recent
            if len(current) < len(JOINTS):
                pill = '<span class="rt-pill idle"><i></i>Stale</span>'
            elif flags.empty or len(flags) < len(JOINTS) or flags.model_count.min() <= WARMUP:
                pill = '<span class="rt-pill warn"><i></i>Calibrating</span>'
            elif flags.alert_active.any():
                pill = '<span class="rt-pill bad"><i></i>Anomaly</span>'
            else:
                pill = '<span class="rt-pill good"><i></i>Normal</span>'
            max_temp = f"{current.motor_temperature_c.max():.1f} °C" if not current.empty else "–"
            power = f"{current.power_w.sum():.0f} W" if not current.empty else "–"
            with column.container(key=f"robot_{rid}"):
                st.markdown(f"""
<div class="rt-robot{' sel' if rid == chosen else ''}">
  <div class="rt-robot-top"><span class="rt-robot-id">{rid}</span>{pill}</div>
  <div class="rt-robot-task">{escape(task)}</div>
  <div class="rt-row"><span>Max motor temp</span><b>{max_temp}</b></div>
  <div class="rt-row"><span>Power</span><b>{power}</b></div>
  <div class="rt-row"><span>Open work orders</span><b>{orders.get(rid, 0)}</b></div>
  <div class="rt-robot-go">{'Showing below' if rid == chosen else 'View details →'}</div>
</div>""", unsafe_allow_html=True)
                if st.button(f"Show {rid} in robot detail", key=f"pick_{rid}") and rid != chosen:
                    pick("robot", rid)


@st.fragment(run_every=2)
def visuals(robot, joint, minutes):
    try:
        data = api(f"/api/robots/{robot}", joint=joint, minutes=minutes)
    except Exception:
        st.error("Live data is unavailable.")
        return
    latest = frame(data["joints"])
    if latest.empty:
        st.info("No recent readings for this selection.")
        return
    selection = frame(data["readings"])
    if selection.empty:
        st.info("Waiting for readings from the selected joint.")
        return
    d, joint_states = frame(data["results"]), frame(data["joint_states"])

    st.markdown(f'<p class="rt-section">{robot} · {joint} {JOINT_NAMES[joint]}</p>', unsafe_allow_html=True)
    view, series = st.columns([5, 7])
    with view:
        latest = latest.set_index("joint_id")
        scores = joint_states.set_index("joint_id") if not joint_states.empty else joint_states
        joints = []
        for j in JOINTS:
            row = latest.loc[j] if j in latest.index else None
            fresh = row is not None and (pd.Timestamp.now(tz="UTC") - row.timestamp).total_seconds() < 30
            state = scores.loc[j] if j in scores.index else None
            joints.append({
                "id": j,
                "position": round(float(row.position_deg), 2) if fresh else None,
                "temp": round(float(row.motor_temperature_c), 2) if fresh else None,
                "vibration": round(float(row.vibration_mm_s), 3) if fresh else None,
                "score": None if state is None else round(float(state.anomaly_score), 2),
                "anomaly": bool(state is not None and state.alert_active),
                "calibrating": state is None or int(state.model_count) <= WARMUP,
                "elevated": bool(state is not None and (state.anomaly_score >= ALARM_THRESHOLD / 2 or
                                                        (state.ml_smoothed or 0) >= ALERT_ML_PROBABILITY / 2)),
                "cause": None if state is None or pd.isna(state.ml_label) or state.ml_label == "none"
                         else cause_label(state.ml_label),
                "confidence": None if state is None or pd.isna(state.ml_confidence) else round(float(state.ml_confidence), 3),
                "mlReady": bool(state is not None and int(state.model_count) > ML_WARMUP),
            })
        with st.container(key="card_robotview"):
            clicked = robot_view(robot, ROBOTS[robot], joints, joint, ALARM_THRESHOLD, key="robot_view")
        if clicked and clicked.get("n") != st.session_state.get("robot_view_seen"):
            st.session_state["robot_view_seen"] = clicked.get("n")
            if clicked.get("joint") in JOINTS and clicked["joint"] != joint:
                pick("joint", clicked["joint"])
    with series:
        with card("temp", "Motor temperature"):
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
            chart(style(fig, "°C", height=232), "thermal")
        with card("motion", "Joint position"):
            fig = go.Figure(go.Scatter(x=selection.timestamp, y=selection.position_deg, name="Position",
                                       mode="lines", line=dict(color="rgba(255,255,255,0.85)", width=1.8,
                                                               shape="spline"),
                                       fill="tozeroy", fillcolor="rgba(255,255,255,0.05)"))
            fig.update_layout(showlegend=False)
            chart(style(fig, "Degrees", height=232), "motion")
    left, right = st.columns(2)
    with left:
        with card("torque", "Torque across joints", f"mean, last {minutes} min"):
            averages = latest.reset_index()[["joint_id", "mean_torque_nm"]].rename(columns={"mean_torque_nm": "torque_nm"})
            colors = [ACCENT if j == joint else "rgba(255,255,255,0.22)" for j in averages.joint_id]
            fig = go.Figure(go.Bar(x=averages.joint_id, y=averages.torque_nm, marker=dict(color=colors,
                                   cornerradius=6), width=0.55, texttemplate="%{y:.0f}", textposition="outside",
                                   textfont=dict(color=MUTED, size=11), name="Mean torque",
                                   hovertemplate="%{x}: %{y:.1f} N·m<extra></extra>"))
            fig.update_layout(showlegend=False, hovermode="closest")
            fig.update_yaxes(range=[0, averages.torque_nm.max() * 1.18])
            chart(style(fig, "N·m"), "torque")
    with right:
        with card("vibration", "Vibration and rolling RMS"):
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

    st.markdown('<p class="rt-section" style="margin-top:14px">Anomaly detection and diagnosis</p>',
                unsafe_allow_html=True)
    if d.empty:
        st.markdown('<div class="rt-banner idle">Waiting for analytics consumer results.</div>',
                    unsafe_allow_html=True)
        return
    latest = d.iloc[-1]
    if latest.model_count <= WARMUP:
        st.markdown(f'<div class="rt-banner idle">Model warming up: {latest.model_count}/{WARMUP} '
                    'observations.</div>', unsafe_allow_html=True)
    elif latest.alert_active:
        firing = [name for name, on in (("vibration model", bool(latest.anomaly)),
                                        ("fault classifier", (latest.ml_smoothed or 0) >= ALERT_ML_PROBABILITY)) if on]
        if firing:
            found = (f" · likely {cause_label(latest.ml_label).lower()} ({confidence(latest.ml_confidence)})"
                     if isinstance(latest.ml_label, str) and latest.ml_label != "none" else "")
            st.markdown(f'<div class="rt-banner bad">● Alert open on {robot} {joint}: the {" and ".join(firing)} '
                        f'{"see" if len(firing) > 1 else "sees"} a fault{found}. A work order is open in '
                        'Maintenance.</div>', unsafe_allow_html=True)
        else:
            st.markdown(f'<div class="rt-banner idle">● {robot} {joint} is reading normally again. Its alert '
                        'closes after 40 seconds of normal readings.</div>', unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="rt-banner good">● No current anomaly on {robot} {joint}</div>',
                    unsafe_allow_html=True)
    left, middle, right = st.columns(3)
    with left:
        with card("forecast", "One-step vibration forecast"):
            fig = go.Figure()
            fig.add_scatter(x=d.timestamp, y=d.vibration_mm_s, name="Actual", mode="lines",
                            line=dict(color="rgba(255,255,255,0.85)", width=1.7))
            fig.add_scatter(x=d.timestamp, y=d.expected_vibration, name="Predicted", mode="lines",
                            line=dict(color=ACCENT, width=2.2, dash="dash"))
            flagged = d[d.anomaly]
            fig.add_scatter(x=flagged.timestamp, y=flagged.vibration_mm_s, name="Flagged", mode="markers",
                            marker=dict(color=BAD, size=7, line=dict(color=BG, width=1)))
            chart(style(fig, "mm/s"), "forecast")
    with middle:
        with card("score", "Cumulative anomaly score"):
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
    with right:
        with card("classifier", "Fault classifier"):
            m = d[d.ml_fault_probability.notna()]
            fig = go.Figure()
            if m.empty:
                fig.add_annotation(text="Classifier warming up", showarrow=False, font=dict(color=MUTED))
            else:
                names = m.ml_label.map(lambda c: cause_label(c) if c != "none" else "Normal")
                fig.add_scatter(x=m.timestamp, y=m.ml_fault_probability, name="Fault probability", mode="markers",
                                marker=dict(color="rgba(255,255,255,0.35)", size=4), customdata=names,
                                hovertemplate="%{y:.0%} · %{customdata}<extra></extra>")
                fig.add_scatter(x=m.timestamp, y=m.ml_smoothed, name="Smoothed", mode="lines",
                                line=dict(color=ACCENT, width=2.4), fill="tozeroy", fillgradient=gradient(0.32))
            fig.add_hline(y=ALERT_ML_PROBABILITY, line_dash="dash", line_color="rgba(255,255,255,0.45)",
                          annotation_text="Alert threshold", annotation_font_color=MUTED,
                          annotation_position="top left")
            fig.update_layout(showlegend=False)
            fig.update_yaxes(range=[0, 1.04], tickformat=".0%")
            chart(style(fig, "Fault probability"), "classifier")

    with st.expander("Data tables: latest derived results and raw readings"):
        st.markdown("**Latest derived results** (`robot_analytics`)")
        st.dataframe(d.sort_values("timestamp", ascending=False).head(15)[[
            "timestamp", "rolling_temperature_c", "rolling_torque_nm", "rolling_vibration_rms",
            "expected_vibration", "anomaly_score", "anomaly", "ml_label", "ml_confidence", "alert_active",
            "simulated_fault"
        ]], hide_index=True, width="stretch")
        st.markdown("**Latest raw readings** (`robot_telemetry`)")
        st.dataframe(selection.sort_values("timestamp", ascending=False).head(15), hide_index=True,
                     width="stretch")


def ago(ts, now):
    seconds = int(max(0, (now - ts).total_seconds()))   # whole units, rounded down, so it agrees with span()
    if seconds < 90:
        return f"{seconds} s ago"
    if seconds < 5400:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h ago" if seconds < 129600 else ts.strftime("%b %d, %H:%M")


def span(seconds):
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


COLLAPSED_ORDERS = 4


@st.fragment(run_every=5)
def maintenance():
    """Work orders opened by the maintenance consumer from the robot-alerts topic."""
    try:
        data = api("/api/work-orders")
    except Exception:
        st.info("Maintenance records will appear once the maintenance consumer is running.")
        return
    orders = frame(data["latest"], times=("opened_at", "closed_at", "last_update_at"))
    causes = frame(data["causes_7d"], times=()).rename(columns={"work_orders": "n"})
    stats = {"open": data["open"], "day": data["opened_last_24h"], "judged": data["judged_7d"],
             "correct": data["correct_7d"], "median_open": data["median_seconds_open_7d"]}

    a, b, c, d = st.columns(4)
    a.metric(":material/build: Open work orders", stats["open"],
             help="Alerts still active. A work order resolves itself once the joint reads normal for 40 seconds.")
    b.metric(":material/assignment: Opened, last 24 h", stats["day"])
    c.metric(":material/neurology: Diagnosis accuracy, 7 days",
             f"{stats['correct'] / stats['judged']:.0%}" if stats["judged"] else "–",
             help="Closed work orders whose predicted cause matches the fault the simulator injected. "
                  "The simulator's label is only used for this check, never as model input.")
    d.metric(":material/timer: Median time open", span(stats["median_open"]) if stats["median_open"] else "–",
             help="From the first alert to the joint reading normal again (last 7 days).")

    now = pd.Timestamp.now(tz="UTC")
    robot, joint = selected("f_robot", "ROBOT-03"), selected("f_joint", "J2")
    left, right = st.columns([7, 3], gap="medium")
    with left:
        st.markdown('<p class="rt-section">Latest work orders</p>', unsafe_allow_html=True)
        if orders.empty:
            st.markdown('<div class="rt-empty">No work orders yet. The fleet is running normally; the first one '
                        'opens when a joint shows a fault pattern.</div>', unsafe_allow_html=True)
        expanded = st.session_state.get("orders_expanded", False)
        shown = orders if expanded else orders.head(COLLAPSED_ORDERS)
        # Expanded, the list becomes a scrollable box so the page itself stays short.
        with st.container(key="wo_list", height=470 if expanded else "content", border=False):
            for o in shown.itertuples():
                if o.status == "open":
                    status = '<span class="rt-pill bad"><i></i>Open</span>'
                    when, lasted = ago(o.opened_at, now), f"open {span((now - o.opened_at).total_seconds())}"
                else:
                    status = ('<span class="rt-pill good"><i></i>Resolved</span>' if o.status == "resolved" else
                              '<span class="rt-pill idle"><i></i>Closed</span>')
                    when, lasted = ago(o.opened_at, now), f"lasted {span((o.closed_at - o.opened_at).total_seconds())}"
                if isinstance(o.cause, str):
                    diagnosis, certainty = cause_label(o.cause), f"{confidence(o.confidence)} confidence"
                else:
                    diagnosis, certainty = "Assessing…", "classifier warming up"
                if o.simulated_fault in (None, "none"):
                    actual = '<b class="miss">No fault</b><span>false alarm</span>'
                elif o.simulated_fault == o.cause:
                    actual = f'<b class="ok">✓ {cause_label(o.simulated_fault)}</b><span>diagnosis correct</span>'
                else:
                    actual = f'<b class="miss">✗ {cause_label(o.simulated_fault)}</b><span>diagnosis differs</span>'
                found = " and ".join(n for n, f in (("vibration model", o.by_vibration_model),
                                                    ("fault classifier", o.by_classifier)) if f) or "monitoring"
                sel = " sel" if (o.robot_id, o.joint_id) == (robot, joint) else ""
                with st.container(key=f"wo_{o.number}"):
                    st.markdown(f"""<div class="rt-wo{sel}">
  <div><b class="num">WO-{o.number}</b><span>{status}</span></div>
  <div><b>{o.robot_id} · {o.joint_id}</b><span>{JOINT_NAMES[o.joint_id]}</span></div>
  <div><b>{diagnosis}</b><span>{certainty}</span></div>
  <div><span class="rt-sev {o.severity}">{o.severity}</span></div>
  <div><b>{when}</b><span>{lasted}</span></div>
  <div>{actual}</div>
  <div class="act">Found by the {found}. {escape(o.recommended_action)}</div>
</div>""", unsafe_allow_html=True)
                    if st.button(f"Show {o.robot_id} {o.joint_id} for WO-{o.number}", key=f"wob_{o.number}"):
                        st.session_state["pending_robot"] = o.robot_id
                        pick("joint", o.joint_id)
        if len(orders) > COLLAPSED_ORDERS:
            more = len(orders) - COLLAPSED_ORDERS
            st.button("Show less ↑" if expanded else f"Show {more} more ↓", key="more_orders",
                      on_click=lambda: st.session_state.update(orders_expanded=not expanded))
    with right:
        with card("causes", "Causes, last 7 days"):
            if causes.empty:
                fig = go.Figure()
                fig.add_annotation(text="No work orders yet", showarrow=False, font=dict(color=MUTED))
            else:
                names = causes.cause.map(cause_label)
                fig = go.Figure(go.Bar(x=causes.n, y=names, orientation="h", marker=dict(color=ACCENT, cornerradius=5),
                                       texttemplate="%{x}", textposition="outside", textfont=dict(color=MUTED),
                                       hovertemplate="%{y}: %{x}<extra></extra>", width=0.55))
                fig.update_xaxes(range=[0, causes.n.max() * 1.25])
                fig.update_yaxes(automargin=True, ticksuffix="  ")
            fig.update_layout(showlegend=False, hovermode="closest", margin=dict(l=8))
            chart(style(fig, height=300), "causes")
    nightly_checks()


OUTCOMES = {  # (fault?, flagged?) -> how the detector did on that cycle
    (True, True): ("Caught", "good", ACCENT), (True, False): ("Missed", "bad", BAD),
    (False, True): ("False alarm", "bad", "rgba(255,107,94,0.45)"), (False, False): ("Correctly normal", "idle", "rgba(255,255,255,0.22)"),
}


@st.fragment(run_every=2)
def real_robot():
    """Real recorded cycles from voraus-AD, replayed through Kafka and scored live by the study's detector."""
    try:
        data = api("/api/real-robot")
    except Exception:
        st.markdown('<div class="rt-empty">Real robot data is unavailable right now.</div>', unsafe_allow_html=True)
        return
    cycles = frame(data["cycles"], times=("processed_at",))
    if cycles.empty:
        st.markdown('<div class="rt-empty">Preparing the real robot data. The first cycles appear a few minutes after '
                    'the pipeline starts.</div>', unsafe_allow_html=True)
        return
    now = cycles.iloc[-1]
    outcome, kind, _ = OUTCOMES[(bool(now.anomaly), bool(now.flagged))]
    left, right = st.columns([5, 7], gap="medium")
    with left:
        st.markdown(f"""<div class="rt-real-now">
  <small>Latest cycle · voraus-AD #{now["sample"]} · {escape(now.session)}</small>
  <div class="what"><b>{escape(now.label)}</b><span class="rt-pill {kind}"><i></i>{outcome}</span></div>
  <div class="rt-row"><span>Anomaly score</span><b>{now.score:,.0f} · alarm at {now.threshold:,.0f}</b></div>
  <div class="rt-row"><span>Furthest from normal</span><b>{escape(now.top_summary)} ({now.top_deviation:+.1f}σ)</b></div>
  <div class="rt-row"><span>Cycle length</span><b>{now.duration_s:.1f} s</b></div>
</div>""", unsafe_allow_html=True)
        a, b = st.container(key="real_kpis").columns(2)
        a.metric(":material/target: Faults caught, 24 h",
                 f"{data['caught'] / data['faults']:.0%}" if data["faults"] else "–",
                 delta=f"{data['caught']:,} of {data['faults']:,}", delta_color="off",
                 help="Recorded faulty cycles whose score passed the alarm threshold.")
        b.metric(":material/notifications_off: False alarms, 24 h",
                 f"{data['false_alarms'] / data['normal']:.1%}" if data["normal"] else "–",
                 delta=f"{data['false_alarms']:,} of {data['normal']:,}", delta_color="off",
                 help="Recorded normal cycles whose score passed the alarm threshold.")
    with right:
        with card("realscores", "Anomaly score per cycle", "last 40 cycles · dashed line: alarm threshold"):
            fig = go.Figure()
            for (fault, flagged), (name, _, color) in OUTCOMES.items():
                part = cycles[(cycles.anomaly == fault) & (cycles.flagged == flagged)]
                if not part.empty:
                    fig.add_bar(x=part.seq, y=part.score, name=name, width=0.72, marker=dict(color=color, cornerradius=3),
                                customdata=part.label, hovertemplate="%{customdata}<br>score %{y:,.0f}<extra></extra>")
            fig.add_hline(y=float(now.threshold), line_dash="dash", line_color="rgba(255,255,255,0.45)")
            fig.update_layout(barmode="overlay", hovermode="closest")
            fig.update_xaxes(showticklabels=False)
            low, high = min(cycles.score.min(), now.threshold), max(cycles.score.max(), now.threshold)
            fig.update_yaxes(type="log", range=[np.log10(low) - 0.15, np.log10(high) + 0.15], dtick=1,
                             tickformat=",.0f")
            chart(style(fig, "Score (log)", height=290), "realscores")
    st.markdown('<div class="rt-source">Recorded on a real six-axis robot arm doing pick-and-place: '
                '<a href="https://github.com/vorausrobotik/voraus-ad-dataset" target="_blank" rel="noopener">voraus-AD</a> '
                '(Brockmann et al., 2024), CC BY-NC-SA 4.0. Held-out cycles replayed at their recorded pace; '
                '<a href="https://github.com/annemariehorn/RoboTrack/blob/main/docs/real-robot-data.md" target="_blank" '
                'rel="noopener">how the detector works</a>.</div>', unsafe_allow_html=True)


CHECK_NAMES = {"completeness": "completeness", "longest_gap": "gaps", "impossible_values": "impossible values",
               "duplicates": "duplicates", "analytics_coverage": "analytics coverage", "consumer_lag": "consumer lag",
               "dead_letters": "dead letters"}


def nightly_checks():
    """Results of the nightly Prefect flow: the live system scored against the simulator's labels."""
    try:
        data = api("/api/nightly-checks")
    except Exception:
        return   # the rest of the section does not depend on the nightly report
    days = frame(data["days"], times=()).rename(columns={"median_seconds_to_work_order": "median_s"})
    checks = frame(data["checks"], times=()) if data["checks"] else pd.DataFrame(columns=["day", "check_name", "status", "detail"])
    for df in (days, checks):
        if not df.empty:
            df["day"] = pd.to_datetime(df["day"]).dt.date
    if not checks.empty:
        checks = checks.sort_values("check_name")
    with card("nightly", "Nightly checks, last 7 days"):
        if days.empty:
            st.markdown('<div class="rt-empty">The first nightly report appears after 00:30 UTC.</div>',
                        unsafe_allow_html=True)
            return
        share = lambda n, d: f"{n:,}<span>{n / d:.0%}</span>" if d else "–"
        rows = []
        for d in days.itertuples():
            day_checks = checks[checks.day == d.day]
            failed = day_checks[day_checks.status == "fail"]
            warned = day_checks[day_checks.status == "warn"]
            if day_checks.empty:
                quality = '<span class="rt-pill idle"><i></i>Not run</span>'
            else:
                if len(failed):
                    kind, text = "bad", f"{len(failed)} failed"
                elif len(warned):
                    kind, text = "warn", f"{len(warned)} warning{'s' * (len(warned) > 1)}"
                else:
                    kind, text = "good", "All passed"
                notes = "; ".join(f"{CHECK_NAMES.get(c.check_name, c.check_name)}: {c.detail}"
                                  for c in day_checks.itertuples() if c.status != "pass")
                quality = f'<span class="rt-pill {kind}" title="{escape(notes or "every check passed")}"><i></i>{text}</span>'
            rows.append(f"""<tr><td>{d.day:%b %-d}</td><td>{d.faults:,}</td><td>{share(d.caught, d.faults)}</td>
<td>{share(d.cause_correct, d.caught)}</td><td>{span(d.median_s) if pd.notna(d.median_s) else "–"}</td>
<td>{d.false_work_orders:,}</td><td>{quality}</td></tr>""")
        st.markdown(f"""<div class="rt-nightly-wrap"><table class="rt-nightly">
<tr><th>Day</th><th>Faults</th><th>Caught</th><th>Right cause</th><th>Median time to work order</th>
<th>False work orders</th><th>Data checks</th></tr>{"".join(rows)}</table></div>""", unsafe_allow_html=True)


def flow_diagram():
    """Kafka pipeline as an SVG with readings flowing along each connection (SMIL animation, no JavaScript)."""
    nodes = [  # x, y, w, h, title, subtitle, highlighted
        (8, 118, 140, 64, "4 robots", "24 joints · every 2 s", False),
        (180, 118, 140, 64, "Producer", "keyed by robot_id", False),
        (352, 110, 196, 80, "Kafka", "robot-telemetry · 4 partitions", True),
        (582, 20, 176, 64, "Storage consumer", "raw readings", False),
        (582, 118, 176, 64, "Analytics consumer", "CUSUM + ML classifier", False),
        (582, 216, 176, 64, "Kafka", "robot-alerts topic", True),
        (792, 216, 176, 64, "Maintenance", "consumer · work orders", False),
        (1004, 118, 160, 64, "PostgreSQL", "raw · derived · orders", False),
        (1004, 216, 160, 64, "Dashboard", "refreshes every 2 s", False),
    ]
    wires = ["M148 150 H180", "M320 150 H352", "M548 140 C565 140 565 52 582 52", "M548 150 H582",
             "M670 182 V216", "M758 248 H792", "M758 52 C880 52 880 140 1004 140", "M758 150 H1004",
             "M968 248 C988 248 988 166 1004 166", "M1084 182 V216"]
    parts = ['<svg viewBox="0 0 1172 290" role="img" aria-label="Pipeline: robots to producer to Kafka; storage '
             'and analytics consumers write to PostgreSQL; analytics publishes alerts to a second Kafka topic that a '
             'maintenance consumer turns into work orders">']
    for x, y, w, h, t, sub, hot in nodes:
        parts.append(f'<rect class="node{" hot" if hot else ""}" x="{x}" y="{y}" width="{w}" height="{h}" rx="14"/>'
                     f'<text class="t" x="{x + 16}" y="{y + h / 2 - 3}">{t}</text>'
                     f'<text class="s" x="{x + 16}" y="{y + h / 2 + 15}">{sub}</text>')
    for i, d in enumerate(wires):
        parts.append(f'<path class="wire" d="{d}"/>')
        for k in range(2):
            parts.append(f'<circle class="dot" r="3.6"><animateMotion dur="2s" begin="{-(k + i * 0.3):.1f}s" '
                         f'repeatCount="indefinite" path="{d}"/></circle>')
    parts.append("</svg>")
    return "".join(parts)


@st.fragment(run_every=2)
def pipeline_stats():
    """Live health of the pipeline: throughput and how long a reading takes to reach each table."""
    try:
        data = api("/api/pipeline")
    except Exception:
        return
    if data["latest_reading"] is None:
        return

    def seconds(v):
        return "–" if v is None else f"{float(v):.2f} s"

    # Same markup on every run, so the browser keeps the running animation instead of restarting it.
    st.markdown(f'<div class="rt-flow">{flow_diagram()}</div>', unsafe_allow_html=True)
    st.markdown(f"""<div class="rt-pipe-stats">
  <div><span>Throughput</span><b>{data["events_per_second"]:.1f} events/s</b></div>
  <div><span>Robot → raw table</span><b>{seconds(data["seconds_to_raw_table"])}</b></div>
  <div><span>Robot → derived table</span><b>{seconds(data["seconds_to_derived_table"])}</b></div>
  <div><span>Dead letters, 24 h</span><b>{data.get("dead_letters_24h", 0):,}</b></div>
</div>""", unsafe_allow_html=True)


# Clicks on fleet cards and robot joints are applied here, before the filter controls are drawn.
for kind in ("robot", "joint"):
    if f"pending_{kind}" in st.session_state:
        st.session_state[f"f_{kind}"] = st.session_state.pop(f"pending_{kind}")
for key, default in (("f_robot", "ROBOT-03"), ("f_joint", "J2"), ("f_minutes", 5)):
    st.session_state.setdefault(key, default)

section_bar()
overview()

with st.container(key="panel_maint"):
    st.markdown('<span id="maintenance" class="rt-anchor"></span><p class="rt-panel-title">Maintenance</p>',
                unsafe_allow_html=True)
    maintenance()

with st.container(key="panel_viz"):
    title, filters = st.columns([1.5, 6], vertical_alignment="bottom")
    title.markdown('<span id="detail" class="rt-anchor"></span><p class="rt-panel-title">Robot detail</p>',
                   unsafe_allow_html=True)
    with filters.container(key="filters"):
        f1, f2, f3 = st.columns([4, 5, 3.6])
        f1.segmented_control("Robot", list(ROBOTS), key="f_robot", format_func=lambda r: r.replace("ROBOT-", "R-"))
        f2.segmented_control("Joint", list(JOINTS), key="f_joint")
        f3.segmented_control("Window", [2, 5, 10, 30], key="f_minutes", format_func=lambda m: f"{m}m")
    visuals(selected("f_robot", "ROBOT-03"), selected("f_joint", "J2"), selected("f_minutes", 5))

with st.container(key="panel_real"):
    st.markdown('<span id="real" class="rt-anchor"></span><div class="rt-real-head"><p class="rt-panel-title">Real robot'
                '</p><span class="rt-pill idle"><i></i>Recorded data</span></div>', unsafe_allow_html=True)
    real_robot()

with st.container(key="panel_pipe"):
    st.markdown('<span id="pipeline" class="rt-anchor"></span><p class="rt-panel-title">Data pipeline</p>',
                unsafe_allow_html=True)
    pipeline_stats()

st.markdown(f"""<div class="rt-footer">Simulated fleet and recorded real-robot data · not a validated safety or maintenance system ·
<a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a></div>""", unsafe_allow_html=True)
