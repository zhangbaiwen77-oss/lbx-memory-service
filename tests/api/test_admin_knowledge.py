from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def make_client(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
    )
    return TestClient(create_app(settings)), settings


def admin_headers():
    return {"Authorization": "Bearer at"}


def entry(content="公司报销制度以财务部发布为准"):
    return {
        "memory_type": "fact",
        "identity": {"entity": "公司", "attribute": "报销制度"},
        "content": content,
        "sensitivity": "internal",
        "publication_status": "draft",
    }


def test_upsert_draft_publish_and_revoke(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        created = client.post(
            "/api/v1/admin/knowledge:upsert",
            json={"scope_id": "local-org", "entries": [entry()]},
            headers=admin_headers(),
        )
        assert created.status_code == 200
        memory_id = created.json()["memories"][0]["memory_id"]
        assert created.json()["memories"][0]["status"] == "candidate"

        published = client.post(
            f"/api/v1/admin/knowledge/{memory_id}:publish",
            headers=admin_headers(),
        )
        assert published.status_code == 200
        assert published.json()["status"] == "active"

        revoked = client.post(
            f"/api/v1/admin/knowledge/{memory_id}:revoke",
            headers=admin_headers(),
        )
        assert revoked.status_code == 200
        assert revoked.json()["deleted"] is True


def test_runtime_token_cannot_admin(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/admin/knowledge:upsert",
            json={"scope_id": "local-org", "entries": [entry()]},
            headers={"Authorization": "Bearer rt"},
        )
    assert response.status_code == 403


def test_org_upsert_rejects_disallowed_type(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/admin/knowledge:upsert",
            json={
                "scope_id": "local-org",
                "entries": [{
                    "memory_type": "decision",
                    "identity": {"decision_key": "x"},
                    "content": "组织域不允许决策类型",
                    "sensitivity": "internal",
                    "publication_status": "draft",
                }],
            },
            headers=admin_headers(),
        )
    assert response.status_code == 400
