"""Run Streamlit's test harness against the live API."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"   # newer Streamlit resolves relative paths per caller


def main():
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception, app.exception
    assert len(app.metric) >= 3, "Missing live KPIs"
    assert len(app.get("plotly_chart")) >= 3, "Missing domain charts"
    assert any("last 14 days" in m.label for m in app.metric), "Missing the 14-day events KPI"
    assert any("Open work orders" in m.label for m in app.metric), "Missing the maintenance section"
    assert any("Faults caught, 24 h" in m.label for m in app.metric), "Missing the real-robot panel"
    print(f"PASS: {len(app.metric)} live metrics, {len(app.get('plotly_chart'))} charts, no app exceptions")


if __name__ == "__main__":
    main()
