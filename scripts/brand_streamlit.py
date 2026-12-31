"""Give the dashboard a proper title and link preview before JavaScript runs.

Streamlit serves a static index.html titled "Streamlit"; st.set_page_config only
changes the title after the app loads, so link previews (LinkedIn, iMessage,
Slack) and search results would show "Streamlit". Run once at image build time.
"""
import html
import sys
from pathlib import Path

TITLE = "RoboTrack | Robot fleet monitoring"
DESCRIPTION = ("Simulated industrial robot telemetry streamed through Apache Kafka into PostgreSQL, "
               "with anomaly detection, an ML fault classifier and maintenance work orders.")
URL = "https://robotrack.annemariehorn.com"
IMAGE = URL + "/app/static/og.png"  # dashboard/static/og.png, 1200 x 630, served by Streamlit's static serving
IMAGE_ALT = "RoboTrack: condition monitoring for a robot fleet, with a six-axis robot arm"


def brand(index):
    text = index.read_text()
    if "og:title" in text:
        return False  # already branded
    t, d = html.escape(TITLE), html.escape(DESCRIPTION)
    head = (f"<title>{t}</title>\n"
            f'    <meta name="description" content="{d}" />\n'
            f'    <meta property="og:type" content="website" />\n'
            f'    <meta property="og:title" content="{t}" />\n'
            f'    <meta property="og:description" content="{d}" />\n'
            f'    <meta property="og:url" content="{URL}" />\n'
            f'    <meta property="og:image" content="{IMAGE}" />\n'
            f'    <meta property="og:image:width" content="1200" />\n'
            f'    <meta property="og:image:height" content="630" />\n'
            f'    <meta property="og:image:alt" content="{html.escape(IMAGE_ALT)}" />\n'
            f'    <meta name="twitter:card" content="summary_large_image" />\n'
            f'    <meta name="twitter:image" content="{IMAGE}" />')
    if "<title>Streamlit</title>" not in text:
        raise SystemExit(f"Unexpected Streamlit index.html layout: {index}")
    index.write_text(text.replace("<title>Streamlit</title>", head, 1))
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = Path(sys.argv[1])
    else:
        import streamlit
        target = Path(streamlit.__file__).parent / "static" / "index.html"
    print(("Branded " if brand(target) else "Already branded ") + str(target))
