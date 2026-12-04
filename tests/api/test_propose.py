from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def make_client(tmp_path, **overrides):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        project_ids="proj-a",
        llm_mode="fake",
        **overrides,
    )
    return TestClient(create_app(settings, start_worker=False))


def test_propose_is_idempotent(tmp_path):
    client = make_client(tmp_path)
    with client:
        body = {
            "event_type": "turn_evidence",
            "source_event_id": "evt-1",
            "payload": {"text": "轮次证据"},
        }
        first = client.post("/api/v1/memories:propose", json=body, headers={"Authorization": "Bearer rt"})
        second = client.post("/api/v1/memories:propose", json=body, headers={"Authorization": "Bearer rt"})
    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json()["duplicate"] is True


def test_project_event_requires_project_id(tmp_path):
    client = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/memories:propose",
            json={"event_type": "phase_completed", "source_event_id": "evt-2", "payload": {"text": "x"}},
            headers={"Authorization": "Bearer rt"},
        )
    assert response.status_code == 400


def test_sensitive_payload_is_not_queued_for_extraction(tmp_path):
    client = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/memories:propose",
            json={
                "event_type": "explicit_remember",
                "source_event_id": "evt-3",
                "payload": {"text": "记住 api_key=sk-abcdef1234567890"},
            },
            headers={"Authorization": "Bearer rt"},
        )
    assert response.status_code == 202
    assert response.json()["status"] == "rejected"
