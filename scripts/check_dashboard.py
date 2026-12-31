"""Run Streamlit's test harness against the live API."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"   # newer Streamlit resolves relative paths per caller


def main():
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception, app.exception
    page = " ".join(m.value for m in app.markdown)
    charts = app.get("plotly_chart")
    assert len(charts) >= 3, "Missing robot detail charts"
    for text, what in (("Joints on alert", "live overview tiles"), ("Needs attention", "the fleet section"),
                       ("Last 7 days", "the maintenance section"), ("of faults caught, last 24 hours", "the real-robot panel"),
                       ("System health", "the pipeline section")):
        assert text in page, f"Missing {what}"
    assert "Live data is unavailable" not in page, "The page could not reach the API"
    print(f"PASS: {len(charts)} charts, every section present, no app exceptions")


if __name__ == "__main__":
    main()
