"""Run Streamlit's test harness against live PostgreSQL tables."""
from streamlit.testing.v1 import AppTest


def main():
    app = AppTest.from_file("dashboard/app.py", default_timeout=30).run()
    assert not app.exception, app.exception
    assert len(app.metric) >= 3, "Missing live KPIs"
    assert len(app.get("plotly_chart")) >= 3, "Missing domain charts"
    print(f"PASS: {len(app.metric)} live metrics, {len(app.get('plotly_chart'))} charts, no app exceptions")


if __name__ == "__main__":
    main()
