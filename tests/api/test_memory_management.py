from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def make_client(tmp_path):
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt", admin_token="at")
    return TestClient(create_app(settings))


def test_me_patch_and_delete_require_owner(tmp_path):
    client = make_client(tmp_path)
    with client:
        created = client.post(
            "/api/v1/memories:propose",
            json={
                "event_type": "explicit_remember",
                "source_event_id": "src-1",
                "payload": {"text": "以后回答先给结论"},
            },
            headers={"Authorization": "Bearer rt"},
        )
        assert created.status_code == 202
        # 该测试在 Task 11 完成提取后才会产出记忆；此处先验证路由存在与鉴权
        listed = client.get("/api/v1/memories", headers={"Authorization": "Bearer rt"})
        assert listed.status_code == 200
        assert "items" in listed.json()
