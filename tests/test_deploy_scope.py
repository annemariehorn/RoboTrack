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
    (["scripts/scale_test.py", ".github/workflows/scale-test.yml", "docs/scale-test.md"], "none"),
    (["scripts/uptime_check.py", ".github/workflows/uptime.yml"], "none"),
    ([".gitignore", "deploy/vps/update.sh"], "none"),
    (["scripts/evaluate.py", "robotrack/models/fault_classifier.joblib"], "all"),
    (["dashboard/app.py", "README.md"], "dashboard"),
    (["robotrack/api.py"], "all"),
    (["robotrack/realdata.py", "requirements-realdata.txt"], "all"),
    (["deploy/vps/Caddyfile"], "all"),
    (["docs/model-evaluation.json", "docs/engineering-notes.md"], "dashboard"),
    (["dashboard/robot_view/frontend/dist/index.html", ".streamlit/config.toml"], "dashboard"),
    (["dashboard/app.py", "robotrack/retention.py"], "all"),
    (["docker-compose.yml"], "all"),
    (["database/init.sql"], "all"),
    (["requirements.txt"], "all"),
    (["robotrack/health.py", "robotrack/flows.py", "tests/test_health.py"], "flows"),
    (["robotrack/health.py", "dashboard/app.py"], "dashboard flows"),
    (["docs/model-evaluation.json", "robotrack/flows.py"], "dashboard flows"),
    (["robotrack/health.py", "robotrack/analytics.py"], "all"),
    (["requirements-flows.txt"], "all"),
])
def test_deploy_scope(paths, expected):
    assert scope(*paths) == expected


def run_ensure_secrets(env_text, tmp_path):
    body = SCRIPT.read_text()
    start = body.index("ensure_secrets() {")
    end = body.index("\n}\n", start) + 3
    (tmp_path / ".env").write_text(env_text)
    subprocess.run(["bash", "-c", body[start:end] + "\nensure_secrets"], cwd=tmp_path, check=True,
                   capture_output=True)
    return (tmp_path / ".env").read_text()


def test_older_settings_file_gets_a_prefect_credential_once(tmp_path):
    first = run_ensure_secrets("POSTGRES_PASSWORD=abc\nSITE_ADDRESS=robotrack.example.com\n", tmp_path)
    lines = [l for l in first.splitlines() if l.startswith("PREFECT_API_AUTH_STRING=")]
    assert len(lines) == 1 and lines[0].startswith("PREFECT_API_AUTH_STRING=robotrack:") and len(lines[0]) > 50
    assert "POSTGRES_PASSWORD=abc" in first
    assert run_ensure_secrets(first, tmp_path) == first          # never replaced once set


def test_empty_prefect_credential_is_filled_in(tmp_path):
    out = run_ensure_secrets("POSTGRES_PASSWORD=abc\nPREFECT_API_AUTH_STRING=\n", tmp_path)
    lines = [l for l in out.splitlines() if l.startswith("PREFECT_API_AUTH_STRING=")]
    assert len(lines) == 1 and len(lines[0]) > 50


def test_older_settings_file_gets_a_read_only_database_password_once(tmp_path):
    first = run_ensure_secrets("POSTGRES_PASSWORD=abc\nPOSTGRES_READER_PASSWORD=\n", tmp_path)
    lines = [l for l in first.splitlines() if l.startswith("POSTGRES_READER_PASSWORD=")]
    assert len(lines) == 1 and len(lines[0]) == len("POSTGRES_READER_PASSWORD=") + 36
    assert run_ensure_secrets(first, tmp_path) == first


def run_sync_proxy(tmp_path, running, live_config):
    """Run sync_proxy with a stand-in for docker that records what it was asked to do."""
    body = SCRIPT.read_text()
    start = body.index("sync_proxy() {")
    end = body.index("\n}\n", start) + 3
    (tmp_path / "deploy" / "vps").mkdir(parents=True)
    (tmp_path / "deploy" / "vps" / "Caddyfile").write_text("new config\n")
    fake = f'''docker() {{
  case "$*" in
    *" ps -q caddy") [ "{running}" = yes ] && echo abc123 ;;
    *" exec -T caddy cat /etc/caddy/Caddyfile") printf '%b' "{live_config}" ;;
    *" up -d --force-recreate --no-deps caddy") echo RECREATED ;;
  esac
}}
'''
    out = subprocess.run(["bash", "-c", fake + body[start:end] + "\nsync_proxy"], cwd=tmp_path, check=True,
                         capture_output=True, text=True)
    return out.stdout


def test_caddy_is_recreated_only_when_its_running_config_is_stale(tmp_path):
    assert "RECREATED" in run_sync_proxy(tmp_path / "a", "yes", "old config\\n")
    assert run_sync_proxy(tmp_path / "b", "yes", "new config\\n") == ""
    assert run_sync_proxy(tmp_path / "c", "no", "old config\\n") == ""      # no proxy (e.g. local Compose)


@pytest.mark.parametrize("before, after", [("SIMULATION_SEED=706", "SIMULATION_SEED="),
                                           ("SIMULATION_SEED=42", "SIMULATION_SEED=42"),
                                           ("SIMULATION_SEED=", "SIMULATION_SEED=")])
def test_old_default_seed_is_retired_but_a_chosen_one_is_kept(tmp_path, before, after):
    env = tmp_path / ".env"
    env.write_text(f"POSTGRES_PASSWORD=x\n{before}\nRETENTION_DAYS=14\n")
    env.chmod(0o600)
    subprocess.run(["bash", "-c", f'source <(sed -n "/^retire_fixed_seed() {{/,/^}}/p" {SCRIPT}); retire_fixed_seed'],
                   cwd=tmp_path, check=True, capture_output=True)
    assert env.read_text() == f"POSTGRES_PASSWORD=x\n{after}\nRETENTION_DAYS=14\n"
    assert env.stat().st_mode & 0o777 == 0o600   # still readable only by its owner


def test_a_failed_deploy_is_retried_on_the_next_run(tmp_path):
    """git moves to the new commit before the rebuild, so the script must remember what actually deployed."""
    def git(*args, cwd):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout.strip()

    origin, server, bin_dir = tmp_path / "origin.git", tmp_path / "server", tmp_path / "bin"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    git("clone", "-q", str(origin), str(server), cwd=tmp_path)
    (server / "deploy" / "vps").mkdir(parents=True)
    (server / "deploy" / "vps" / "update.sh").write_text(SCRIPT.read_text())
    (server / "app.py").write_text("v1\n")
    git("add", ".", cwd=server)
    git("commit", "-q", "-m", "v1", cwd=server)
    git("push", "-q", "origin", "HEAD:main", cwd=server)
    first = git("rev-parse", "HEAD", cwd=server)
    work = tmp_path / "work"
    git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    (work / "app.py").write_text("v2\n")
    git("commit", "-qam", "v2", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    second = git("rev-parse", "HEAD", cwd=work)

    # Stand-ins: GitHub reports v2 as the newest passing commit; docker fails while FAIL_BUILD exists.
    bin_dir.mkdir()
    (bin_dir / "curl").write_text(f'#!/bin/sh\necho \'{{"workflow_runs": [{{"head_sha": "{second}"}}]}}\'\n')
    (bin_dir / "docker").write_text(f'#!/bin/sh\necho "docker $*" >> {tmp_path}/docker.log\n'
                                    f'case "$*" in *build*) [ -e {tmp_path}/FAIL_BUILD ] && exit 1 ;; esac\nexit 0\n')
    for tool in ("curl", "docker"):
        (bin_dir / tool).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}

    def deploy():
        return subprocess.run(["bash", str(server / "deploy" / "vps" / "update.sh")], env=env,
                              capture_output=True, text=True)

    (tmp_path / "FAIL_BUILD").touch()
    assert deploy().returncode != 0                                    # the rebuild fails...
    assert git("rev-parse", "HEAD", cwd=server) == second             # ...after git already moved to v2
    assert (server / ".git" / "deployed-commit").read_text().strip() == first   # but v1 is still what runs

    (tmp_path / "FAIL_BUILD").unlink()
    retry = deploy()                                                   # the next run tries again
    assert retry.returncode == 0, retry.stderr
    assert f"Deploying {second} (was {first}), scope: all" in retry.stdout
    assert (server / ".git" / "deployed-commit").read_text().strip() == second

    builds = (tmp_path / "docker.log").read_text().count("--build")
    assert deploy().stdout == ""                                       # then nothing more to do
    assert (tmp_path / "docker.log").read_text().count("--build") == builds

    # GitHub lists the older v1 first (as on Jan 1, 2027): the server keeps v2 and rebuilds nothing.
    (bin_dir / "curl").write_text(f'#!/bin/sh\necho \'{{"workflow_runs": [{{"head_sha": "{first}"}}]}}\'\n')
    stale = deploy()
    assert stale.returncode == 0, stale.stderr
    assert f"GitHub listed {first}, which is older than the deployed {second}; keeping {second}." in stale.stdout
    assert git("rev-parse", "HEAD", cwd=server) == second
    assert (server / ".git" / "deployed-commit").read_text().strip() == second
    assert (tmp_path / "docker.log").read_text().count("--build") == builds


def run_forward_only(repo, deployed, tested):
    body = SCRIPT.read_text()
    start = body.index("forward_only() {")
    end = body.index("\n}\n", start) + 3
    return subprocess.run(["bash", "-c", body[start:end] + '\nforward_only "$1" "$2"', "_", deployed, tested],
                          cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def history(tmp_path):
    """A main line old -> deployed -> newer, plus a rewritten commit that shares only old."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    commits = {}
    for name in ("old", "deployed", "newer"):
        git("commit", "-q", "--allow-empty", "-m", name)
        commits[name] = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "rewritten", commits["old"])
    git("commit", "-q", "--allow-empty", "-m", "rewritten")
    commits["rewritten"] = git("rev-parse", "HEAD")
    return tmp_path, commits


def test_deploy_never_goes_back_to_an_older_commit(history):
    repo, c = history
    assert run_forward_only(repo, c["deployed"], c["old"]) == c["deployed"]


@pytest.mark.parametrize("tested", ["newer", "deployed", "rewritten"])
def test_deploy_takes_a_newer_same_or_rewritten_commit(history, tested):
    repo, c = history
    assert run_forward_only(repo, c["deployed"], c[tested]) == c[tested]


def test_deploy_takes_the_tested_commit_when_the_deployed_one_is_unknown(history):
    repo, c = history
    assert run_forward_only(repo, "0" * 40, c["old"]) == c["old"]
