from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def test_checkpoint_roundtrip_and_not_in_long_term_list(tmp_path):
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt", admin_token="at")
    client = TestClient(create_app(settings))
    with client:
        saved = client.post(
            "/api/v1/checkpoints",
            json={
                "task_id": "task-1",
                "goal": "完成设计",
                "completed_steps": ["初稿"],
                "todo_blockers": ["评审"],
                "key_state": {"phase": "design"},
            },
            headers={"Authorization": "Bearer rt"},
        )
        assert saved.status_code == 201
        fetched = client.get("/api/v1/checkpoints/task-1", headers={"Authorization": "Bearer rt"})
        assert fetched.status_code == 200
        assert fetched.json()["goal"] == "完成设计"
        listed = client.get("/api/v1/memories", headers={"Authorization": "Bearer rt"})
        assert listed.json()["items"] == []
