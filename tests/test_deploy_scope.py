"""The server's deploy script restarts only what a commit affects."""
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "vps" / "update.sh"


def scope(*paths):
    body = SCRIPT.read_text()
    start = body.index("deploy_scope() {")
    end = body.index("\n}\n", start) + 3
    return subprocess.run(["bash", "-c", body[start:end] + '\ndeploy_scope "$1"', "_", "\n".join(paths)],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.parametrize("paths, expected", [
    (["README.md", "docs/deployment.md", "tests/test_analytics.py"], "none"),
    ([], "none"),
    (["scripts/fault_signatures.py", "docs/fault-signatures.json"], "none"),
    (["scripts/real_robot_study.py", "docs/real-robot-results.json", "requirements-dev.txt"], "none"),
    (["scripts/evaluate.py", "robotrack/models/fault_classifier.joblib"], "all"),
    (["dashboard/app.py", "README.md"], "dashboard"),
    (["dashboard/robot_view/frontend/dist/index.html", ".streamlit/config.toml"], "dashboard"),
    (["dashboard/app.py", "robotrack/retention.py"], "all"),
    (["docker-compose.yml"], "all"),
    (["database/init.sql"], "all"),
    (["requirements.txt"], "all"),
])
def test_deploy_scope(paths, expected):
    assert scope(*paths) == expected
