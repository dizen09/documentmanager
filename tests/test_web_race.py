"""Stage 5.1/5.2: гонки запросов и авторизации Web-интерфейса (Node.js)."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
SCENARIO = TESTS / "web_race_scenario.js"
AUTH_SCENARIO = TESTS / "web_auth_scenario.js"


def _run_node(args: list[str]) -> subprocess.CompletedProcess:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js не установлен — сценарий гонок Web-UI пропущен")
    return subprocess.run(
        [node, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


def test_web_requests_ignore_stale_responses_and_respect_logout():
    result = _run_node([str(SCENARIO), str(ROOT / "web" / "js" / "app.js")])
    assert result.returncode == 0, result.stderr + result.stdout
    assert "WEB_RACE_OK" in result.stdout


def test_late_401_from_previous_session_does_not_end_new_session():
    """Stage 5.2: старый запрос → выход → вход другим пользователем → старый 401."""
    result = _run_node(
        [
            str(AUTH_SCENARIO),
            str(ROOT / "web" / "js" / "api.js"),
            str(ROOT / "web" / "js" / "app.js"),
        ]
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "WEB_AUTH_GENERATION_OK" in result.stdout
