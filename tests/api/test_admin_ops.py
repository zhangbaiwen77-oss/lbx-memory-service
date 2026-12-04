from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings
from memory_service.core.time import utcnow_iso


def test_admin_stats_events_audit_and_policy(tmp_path):
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt", admin_token="at")
    client = TestClient(create_app(settings))
    with client:
        headers = {"Authorization": "Bearer at"}
        policy = client.post(
            "/api/v1/admin/policies",
            json={
                "scope_type": "project",
                "memory_type": "rule",
                "params": {"confidence_threshold": 0.8},
                "comment": "tighten",
            },
            headers=headers,
        )
        assert policy.status_code == 200
        policy_id = policy.json()["policy_id"]
        rolled = client.post(f"/api/v1/admin/policies/{policy_id}:rollback", headers=headers)
        assert rolled.status_code == 200
        assert client.get("/api/v1/admin/events", headers=headers).status_code == 200
        stats = client.get("/api/v1/admin/stats", headers=headers)
        assert stats.status_code == 200
        assert "memory_counts" in stats.json()
        assert client.get("/api/v1/admin/audit", headers=headers).status_code == 200


def test_admin_policy_rejects_unknown_params(tmp_path):
    """I9: unknown policy params must be rejected with 400, not poison the worker."""
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt", admin_token="at")
    client = TestClient(create_app(settings))
    with client:
        headers = {"Authorization": "Bearer at"}
        bad_key = client.post(
            "/api/v1/admin/policies",
            json={
                "scope_type": "project",
                "memory_type": "rule",
                "params": {"confidence_threshold": 0.8, "bogus_key": 1},
            },
            headers=headers,
        )
        assert bad_key.status_code == 400
        assert "unknown policy params" in bad_key.json()["error"]["message"]
        bad_value = client.post(
            "/api/v1/admin/policies",
            json={
                "scope_type": "project",
                "memory_type": "rule",
                "params": {"confidence_threshold": "high"},
            },
            headers=headers,
        )
        assert bad_value.status_code == 400
        # A valid policy still stores fine and the stored JSON parses back.
        good = client.post(
            "/api/v1/admin/policies",
            json={
                "scope_type": "project",
                "memory_type": "rule",
                "params": {"confidence_threshold": 0.8},
            },
            headers=headers,
        )
        assert good.status_code == 200
        stored = client.get("/api/v1/admin/policies/project/rule", headers=headers)
        assert stored.status_code == 200
        import json as jsonlib

        params = jsonlib.loads(stored.json()["policy"]["params"])
        assert params == {"confidence_threshold": 0.8}


def test_admin_stats_excludes_other_tenants(tmp_path):
    """Regression: stats() must filter by tenant_id so other tenants' rows are not counted."""
    settings = Settings(_env_file=None, db_path=tmp_path / "m.db", runtime_token="rt", admin_token="at")
    client = TestClient(create_app(settings))
    with client:
        headers = {"Authorization": "Bearer at"}
        # Seed rows for a different tenant directly via the DB
        app = client.app
        now = utcnow_iso()
        with app.state.db.write() as conn:
            conn.execute(
                "INSERT INTO memory_item (memory_id, tenant_id, scope_type, scope_id, memory_type, "
                "identity_key, identity_hash, status, publication_status, current_version, generation_mode, "
                "project_id, workspace_id, maintainer_id, created_by, created_at, updated_at, deleted_at) "
                "VALUES (?, 'other-tenant', 'user', 'u1', 'fact', '{}', 'h1', 'active', NULL, 1, "
                "'manual_import', NULL, NULL, 'u1', 'u1', ?, ?, NULL)",
                ("mem-other", now, now),
            )
            conn.execute(
                "INSERT INTO event_queue (event_id, tenant_id, event_type, source_event_id, user_id, "
                "payload, status, attempts, created_at, updated_at) "
                "VALUES (?, 'other-tenant', 'explicit_remember', 'src-other', 'u1', '{}', 'pending', 0, ?, ?)",
                ("evt-other", now, now),
            )
            conn.execute(
                "INSERT INTO memory_audit (audit_id, tenant_id, memory_id, event_type, actor, reason, "
                "details, created_at) VALUES (?, 'other-tenant', 'mem-other', 'rejected', 'u1', 'test_reason', '{}', ?)",
                ("aud-other", now),
            )

        stats = client.get("/api/v1/admin/stats", headers=headers)
        assert stats.status_code == 200
        data = stats.json()
        # No memory_item rows for the configured tenant
        total_memories = sum(row["count"] for row in data["memory_counts"])
        assert total_memories == 0
        # No event_queue rows for the configured tenant
        total_events = sum(row["count"] for row in data["event_counts"])
        assert total_events == 0
        # No audit rows for the configured tenant with event_type='rejected'
        total_rejected = sum(row["count"] for row in data["rejected_reasons"])
        assert total_rejected == 0
