"""Runtime route validation (selected quick minors from the final review)."""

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


def headers():
    return {"Authorization": "Bearer rt"}


def test_retrieve_rejects_out_of_range_top_k(tmp_path):
    client = make_client(tmp_path)
    with client:
        zero = client.post(
            "/api/v1/memories:retrieve",
            json={"query": "回答", "scopes": ["user"], "top_k": 0},
            headers=headers(),
        )
        assert zero.status_code == 400
        assert "top_k" in zero.json()["error"]["message"]

        huge = client.post(
            "/api/v1/memories:retrieve",
            json={"query": "回答", "scopes": ["user"], "top_k": 10_000},
            headers=headers(),
        )
        assert huge.status_code == 400

        search_huge = client.post(
            "/api/v1/knowledge:search",
            json={"query": "回答", "top_k": -1},
            headers=headers(),
        )
        assert search_huge.status_code == 400

        ok = client.post(
            "/api/v1/memories:retrieve",
            json={"query": "回答", "scopes": ["user"], "top_k": 8},
            headers=headers(),
        )
        assert ok.status_code == 200


def test_checkpoint_via_propose_returns_201(tmp_path):
    client = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/memories:propose",
            json={
                "event_type": "session_checkpoint",
                "source_event_id": "ckpt-201",
                "payload": {"task_id": "t1", "goal": "完成验证"},
            },
            headers=headers(),
        )
    assert response.status_code == 201
    assert response.json()["status"] == "succeeded"
    assert response.json()["checkpoint_id"]

    # Distill events keep the async 202 contract.
    distill = client.post(
        "/api/v1/memories:propose",
        json={"event_type": "turn_evidence", "source_event_id": "evt-202", "payload": {"text": "x"}},
        headers=headers(),
    )
    assert distill.status_code == 202


def test_propose_sets_payload_expiry(tmp_path):
    """Payload retention: events carry expires_at so purge can reclaim them."""
    client = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/memories:propose",
            json={"event_type": "turn_evidence", "source_event_id": "evt-exp", "payload": {"text": "x"}},
            headers=headers(),
        )
        assert response.status_code == 202
        with client.app.state.db.read() as conn:
            event = conn.execute(
                "SELECT expires_at, payload FROM event_queue WHERE source_event_id='evt-exp'"
            ).fetchone()
    assert event["expires_at"] is not None
    assert event["payload"] != "{}"


def test_expired_event_payload_is_purged(tmp_path):
    client = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/memories:propose",
            json={"event_type": "turn_evidence", "source_event_id": "evt-old", "payload": {"text": "旧证据"}},
            headers=headers(),
        )
        assert response.status_code == 202
        with client.app.state.db.write() as conn:
            conn.execute(
                "UPDATE event_queue SET expires_at='2020-01-01T00:00:00+00:00' "
                "WHERE source_event_id='evt-old'"
            )
            from memory_service.storage.event_repo import purge_expired_payloads

            purged = purge_expired_payloads(conn, "2026-12-02T00:00:00+00:00")
            row = conn.execute(
                "SELECT payload FROM event_queue WHERE source_event_id='evt-old'"
            ).fetchone()
    assert purged == 1
    assert row["payload"] == "{}"
    # The event row itself is retained (status kept, payload blanked).
    with client.app.state.db.read() as conn:
        kept = conn.execute(
            "SELECT status FROM event_queue WHERE source_event_id='evt-old'"
        ).fetchone()
    assert kept["status"] == "succeeded"


def seed_user_memory(app, memory_id, content):
    from memory_service.core.time import utcnow_iso

    now = utcnow_iso()
    with app.state.db.write() as conn:
        conn.execute(
            "INSERT INTO memory_item (memory_id, tenant_id, scope_type, scope_id, memory_type, "
            "identity_key, identity_hash, status, publication_status, current_version, "
            "generation_mode, project_id, workspace_id, maintainer_id, created_by, created_at, "
            "updated_at, deleted_at) VALUES (?, 'local', 'user', 'local-user', 'fact', '{}', ?, "
            "'active', NULL, 1, 'manual_import', NULL, NULL, NULL, 'seed', ?, ?, NULL)",
            (memory_id, f"hash-{memory_id}", now, now),
        )
        conn.execute(
            "INSERT INTO memory_version (version_id, memory_id, version, status, content, "
            "normalized_content, confidence, support_count, source_type, source_id, source_rank, "
            "evidence_refs, evidence_status, sensitivity_level, prompt_version, policy_version, "
            "effective_from, effective_to, expire_at, created_by, created_at, supersedes_version) "
            "VALUES (?, ?, 1, 'current', ?, ?, 1.0, 1, 'import', NULL, 'manual_org', '[]', "
            "'user_stated', 'internal', 'seed-v1', 1, NULL, NULL, NULL, 'seed', ?, NULL)",
            (f"v-{memory_id}", memory_id, content, content, now),
        )


def test_patch_me_validates_content_and_sensitivity(tmp_path):
    client = make_client(tmp_path, max_content_chars=50)
    with client:
        seed_user_memory(client.app, "mem-patch", "原始内容")

        too_long = client.patch(
            "/api/v1/me/memories/mem-patch",
            json={"content": "x" * 51},
            headers=headers(),
        )
        assert too_long.status_code == 400

        secret = client.patch(
            "/api/v1/me/memories/mem-patch",
            json={"content": "我的密钥是 api_key=sk-abcdef1234567890"},
            headers=headers(),
        )
        assert secret.status_code == 400

        bad_sensitivity = client.patch(
            "/api/v1/me/memories/mem-patch",
            json={"content": "正常内容", "sensitivity": "ultra"},
            headers=headers(),
        )
        assert bad_sensitivity.status_code == 422

        ok = client.patch(
            "/api/v1/me/memories/mem-patch",
            json={"content": "更新后的正常内容", "sensitivity": "internal"},
            headers=headers(),
        )
        assert ok.status_code == 200
        got = client.get("/api/v1/memories/mem-patch", headers=headers())
        assert got.json()["item"]["content"] == "更新后的正常内容"
