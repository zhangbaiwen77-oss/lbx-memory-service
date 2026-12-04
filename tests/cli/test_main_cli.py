"""CLI/app worker guards for unconfigured LLM (final-review finding I2)."""

import time

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from memory_service.api.app import create_app
from memory_service.cli.main import app as main_app
from memory_service.config import Settings


def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "m.db"))
    monkeypatch.setenv("MEMORY_RUNTIME_TOKEN", "rt")
    monkeypatch.setenv("MEMORY_ADMIN_TOKEN", "at")
    monkeypatch.setenv("MEMORY_LLM_MODE", "real")
    monkeypatch.setenv("MEMORY_LLM_BASE_URL", "")
    monkeypatch.setenv("MEMORY_LLM_API_KEY", "")


def test_worker_command_refuses_without_llm(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    result = CliRunner().invoke(main_app, ["worker"])
    assert result.exit_code == 1
    assert "No extraction model configured" in result.output


def test_app_does_not_start_worker_when_llm_unconfigured(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt",
                        admin_token="at", llm_mode="real", worker_poll_seconds=0.05)
    assert settings.llm_configured is False
    client = TestClient(create_app(settings))  # worker requested, but must not run
    with client:
        assert client.app.state.worker is not None
        assert client.app.state.worker_running is False
        created = client.post(
            "/api/v1/memories:propose",
            json={"event_type": "explicit_remember", "source_event_id": "evt-guard",
                  "payload": {"text": "以后回答先给结论"}},
            headers={"Authorization": "Bearer rt"},
        )
        assert created.status_code == 202
        assert created.json()["status"] == "pending"
        time.sleep(0.3)  # several poll intervals: the worker must not have claimed it
        with client.app.state.db.read() as conn:
            event = conn.execute(
                "SELECT status, attempts FROM event_queue WHERE source_event_id='evt-guard'"
            ).fetchone()
    assert event["status"] == "pending"
    assert event["attempts"] == 0


def test_app_starts_worker_when_llm_configured(tmp_path):
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt",
                        admin_token="at", llm_mode="fake", start_worker=True)
    client = TestClient(create_app(settings))
    with client:
        assert client.app.state.worker_running is True
