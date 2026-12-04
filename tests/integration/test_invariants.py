"""Integration invariants (final-review finding I10, plus I2 worker behavior)."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings
from memory_service.core.time import utcnow_iso
from memory_service.extraction.client import LLMTransientError
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo, event_repo, fts
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def make_service(tmp_path, llm="fake", **overrides):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        project_ids="proj-a,proj-b",
        llm_mode=llm,
        **overrides,
    )
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id,
            settings.project_id_list, settings.org_domain,
        )
    service = MemoryService(db, settings)
    return service, settings


def make_client(tmp_path, **overrides):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        project_ids="proj-a,proj-b",
        llm_mode="fake",
        **overrides,
    )
    return TestClient(create_app(settings, start_worker=False)), settings


def ctx(project_id=None, role="runtime", user_id="local-user"):
    return RequestContext(
        tenant_id="local",
        user_id=user_id,
        project_id=project_id,
        role=role,
    )


def seed_user_memory(db, memory_id, scope_id, content, status="active"):
    """Insert a user-scope memory directly (bypasses the extraction pipeline)."""
    now = utcnow_iso()
    with db.write() as conn:
        conn.execute(
            "INSERT INTO memory_item (memory_id, tenant_id, scope_type, scope_id, memory_type, "
            "identity_key, identity_hash, status, publication_status, current_version, "
            "generation_mode, project_id, workspace_id, maintainer_id, created_by, created_at, "
            "updated_at, deleted_at) VALUES (?, 'local', 'user', ?, 'fact', '{\"entity\":"
            "\"e\", \"attribute\": \"a\"}', ?, ?, NULL, 1, 'manual_import', NULL, NULL, NULL, "
            "'seed', ?, ?, NULL)",
            (memory_id, scope_id, f"hash-{memory_id}", status, now, now),
        )
        conn.execute(
            "INSERT INTO memory_version (version_id, memory_id, version, status, content, "
            "normalized_content, confidence, support_count, source_type, source_id, source_rank, "
            "evidence_refs, evidence_status, sensitivity_level, prompt_version, policy_version, "
            "effective_from, effective_to, expire_at, created_by, created_at, supersedes_version) "
            "VALUES (?, ?, 1, 'current', ?, ?, 1.0, 1, 'import', NULL, 'manual_org', '[]', "
            "'user_stated', 'internal', 'seed-v1', 1, ?, NULL, NULL, 'seed', ?, NULL)",
            (f"v-{memory_id}", memory_id, content, content, now, now),
        )
        fts.index_memory(conn, memory_id, content)


def test_stale_processing_event_is_reclaimed(tmp_path):
    """I10.1: a processing event with an expired lease is claimable again."""
    service, settings = make_service(tmp_path)
    result = service.propose(ctx(), "explicit_remember", "evt-stale", {"text": "以后回答先给结论"})
    with service.db.write() as conn:
        conn.execute(
            "UPDATE event_queue SET status='processing', locked_at='2020-01-01T00:00:00+00:00', "
            "attempts=1 WHERE event_id=?",
            (result["event_id"],),
        )
    cutoff = (
        datetime.now(timezone.utc) - timedelta(seconds=settings.worker_lease_seconds)
    ).isoformat()
    with service.db.write() as conn:
        claimed = event_repo.claim_next(conn, utcnow_iso(), cutoff)
    assert claimed is not None
    assert claimed["event_id"] == result["event_id"]
    assert claimed["status"] == "processing"
    assert claimed["attempts"] == 2  # reclaimed claim increments attempts
    service.db.close()


def org_entry(entity, attribute, content):
    return {
        "memory_type": "fact",
        "identity": {"entity": entity, "attribute": attribute},
        "content": content,
        "sensitivity": "internal",
        "publication_status": "published",
    }


def test_org_revoke_restores_previous_published_version(tmp_path):
    """I10.2a: revoking a two-version org memory restores the previous version."""
    service, settings = make_service(tmp_path)
    admin = ctx(role="admin")
    runtime = ctx(role="runtime")
    scope = settings.org_domain
    first = service.upsert_knowledge(
        admin, scope, [org_entry("公司", "报销制度", "公司报销制度以财务部发布为准")]
    )["memories"][0]
    memory_id = first["memory_id"]
    # Second published version with changed content.
    service.upsert_knowledge(
        admin, scope, [org_entry("公司", "报销制度", "公司报销制度改由行政部门发布")]
    )
    items = service.search_knowledge(runtime, "报销制度", 8)["items"]
    assert items[0]["content"] == "公司报销制度改由行政部门发布"

    result = service.revoke_knowledge(admin, memory_id)
    assert result["deleted"] is False
    assert result["restored_version"] == 1
    items = service.search_knowledge(runtime, "报销制度", 8)["items"]
    assert [item["content"] for item in items] == ["公司报销制度以财务部发布为准"]
    with service.db.read() as conn:
        row = conn.execute(
            "SELECT status, publication_status, current_version FROM memory_item WHERE memory_id=?",
            (memory_id,),
        ).fetchone()
    assert row["status"] == "active"
    assert row["publication_status"] == "published"
    assert row["current_version"] == 1
    service.db.close()


def test_org_revoke_without_previous_version_deletes(tmp_path):
    """I10.2b: revoking a single-version org memory deletes it."""
    service, settings = make_service(tmp_path)
    admin = ctx(role="admin")
    runtime = ctx(role="runtime")
    created = service.upsert_knowledge(
        admin, settings.org_domain, [org_entry("公司", "考勤制度", "考勤以门禁记录为准")]
    )["memories"][0]
    memory_id = created["memory_id"]
    assert service.search_knowledge(runtime, "考勤", 8)["items"]

    result = service.revoke_knowledge(admin, memory_id)
    assert result["deleted"] is True
    assert service.search_knowledge(runtime, "考勤", 8)["items"] == []
    service.db.close()


def test_me_patch_delete_and_owner_boundary(tmp_path):
    """I10.3: PATCH/DELETE manage own memory; another user's memory is 403."""
    client, settings = make_client(tmp_path)
    headers = {"Authorization": "Bearer rt"}
    with client:
        seed_user_memory(client.app.state.db, "mem-own", "local-user", "我自己偏好暗色主题")
        seed_user_memory(client.app.state.db, "mem-other", "other-user", "他人偏好亮色主题")

        patched = client.patch(
            "/api/v1/me/memories/mem-own",
            json={"content": "我自己偏好浅色主题"},
            headers=headers,
        )
        assert patched.status_code == 200
        assert patched.json()["version"] == 2

        got = client.get("/api/v1/memories/mem-own", headers=headers)
        assert got.status_code == 200
        assert got.json()["item"]["content"] == "我自己偏好浅色主题"
        assert got.json()["item"]["version"] == 2

        # A memory owned by another user (and its scope) is not manageable.
        forbidden_patch = client.patch(
            "/api/v1/me/memories/mem-other",
            json={"content": "越权修改"},
            headers=headers,
        )
        assert forbidden_patch.status_code == 403
        forbidden_delete = client.delete("/api/v1/me/memories/mem-other", headers=headers)
        assert forbidden_delete.status_code == 403
        still_there = client.get("/api/v1/memories/mem-other", headers=headers)
        assert still_there.status_code == 403

        deleted = client.delete("/api/v1/me/memories/mem-own", headers=headers)
        assert deleted.status_code == 200
        after = client.get("/api/v1/memories/mem-own", headers=headers)
        assert after.status_code == 404
    client.app.state.db.close()


def test_include_conflicts_returns_conflict_block(tmp_path):
    """I10.4: include_conflicts=true surfaces conflicted items in a separate block."""
    client, _ = make_client(tmp_path)
    headers = {"Authorization": "Bearer rt"}
    now = utcnow_iso()
    with client:
        with client.app.state.db.write() as conn:
            conn.execute(
                "INSERT INTO memory_item (memory_id, tenant_id, scope_type, scope_id, memory_type, "
                "identity_key, identity_hash, status, publication_status, current_version, "
                "generation_mode, project_id, workspace_id, maintainer_id, created_by, created_at, "
                "updated_at, deleted_at) VALUES ('mem-cfl', 'local', 'user', 'local-user', 'fact', "
                "'{}', 'hash-cfl', 'conflicted', NULL, 1, 'auto_extract', NULL, NULL, NULL, "
                "'system', ?, ?, NULL)",
                (now, now),
            )
        without = client.post(
            "/api/v1/memories:retrieve",
            json={"query": "任意", "scopes": ["user"], "include_conflicts": False},
            headers=headers,
        )
        assert without.status_code == 200
        assert without.json()["conflicts"] == []
        assert [i["memory_id"] for i in without.json()["items"]] == []

        with_conflicts = client.post(
            "/api/v1/memories:retrieve",
            json={"query": "任意", "scopes": ["user"], "include_conflicts": True},
            headers=headers,
        )
        assert with_conflicts.status_code == 200
        conflicts = with_conflicts.json()["conflicts"]
        assert [c["memory_id"] for c in conflicts] == ["mem-cfl"]
        assert conflicts[0]["identity_key"] == "{}"
    client.app.state.db.close()


class AlwaysTransientLLM:
    def complete_json(self, system: str, user: str) -> dict:
        raise LLMTransientError("gateway unavailable")


def process_n_times(service, event_id, n):
    outcomes = []
    for _ in range(n):
        # Claim with a far-future clock so retry backoff never blocks the loop.
        with service.db.write() as conn:
            claimed = event_repo.claim_next(conn, "2999-01-01T00:00:00+00:00", "2999-01-01T00:00:00+00:00")
        if claimed is None:
            outcomes.append("none")
            continue
        assert claimed["event_id"] == event_id
        outcomes.append(service.process_event(event_id))
    return outcomes


def test_transient_llm_failure_fails_after_max_attempts(tmp_path):
    """I10.5: transient LLM errors retry with backoff, then reach `failed`."""
    service, settings = make_service(tmp_path)
    failing = MemoryService(service.db, settings, llm=AlwaysTransientLLM())
    result = failing.propose(ctx(), "explicit_remember", "evt-transient", {"text": "以后回答先给结论"})
    outcomes = process_n_times(failing, result["event_id"], settings.worker_max_attempts)
    assert outcomes == ["retry", "retry", "retry"]
    with service.db.read() as conn:
        event = event_repo.get_event(conn, result["event_id"])
    assert event["status"] == "failed"
    assert "gateway unavailable" in event["last_error"]
    # A terminal event is not claimed again.
    with service.db.write() as conn:
        assert event_repo.claim_next(conn, utcnow_iso(), "2999-01-01T00:00:00+00:00") is None
    service.db.close()


def test_unconfigured_llm_keeps_event_pending_without_consuming_attempts(tmp_path):
    """I2: without an extraction model the event stays pending and retryable."""
    service, settings = make_service(tmp_path, llm="real")  # no base_url/api_key
    assert settings.llm_configured is False
    result = service.propose(
        ctx(), "explicit_remember", "evt-unconf",
        {"text": "以后回答先给结论", "_fixture_candidates": [{
            "memory_type": "preference", "scope_type": "user",
            "identity": {"preference_key": "response_style"},
            "content": "回答先给结论", "confidence": 0.95,
            "evidence_status": "user_stated", "evidence_quote": "以后回答先给结论",
            "sensitivity": "internal",
        }]},
    )
    outcomes = process_n_times(service, result["event_id"], 2)
    assert outcomes == ["unconfigured", "unconfigured"]
    with service.db.read() as conn:
        event = event_repo.get_event(conn, result["event_id"])
    assert event["status"] == "pending"
    assert event["attempts"] == 0  # attempts are not consumed while unconfigured
    assert event["next_retry_at"] is not None
    assert event["last_error"] == "llm_not_configured"
    # After configuration the same event processes successfully.
    from memory_service.extraction.client import FakeLLMClient

    configured = MemoryService(service.db, settings, llm=FakeLLMClient())
    with service.db.write() as conn:
        claimed = event_repo.claim_next(conn, "2999-01-01T00:00:00+00:00", "2999-01-01T00:00:00+00:00")
    assert claimed["event_id"] == result["event_id"]
    assert configured.process_event(result["event_id"]) == "succeeded"
    items = configured.retrieve(ctx(), "回答", ["user"], 8)["items"]
    assert len(items) == 1
    service.db.close()


def test_poisoned_policy_param_fails_event_after_max_attempts(tmp_path):
    """I9: an unexpected pipeline failure retries bounded, then marks `failed`."""
    service, settings = make_service(tmp_path)
    now = utcnow_iso()
    with service.db.write() as conn:
        # Simulate a legacy/foreign writer storing params that no longer parse.
        conn.execute(
            "INSERT INTO policy_version (policy_id, tenant_id, scope_type, memory_type, params, "
            "version, active, created_by, created_at, comment) VALUES "
            "('pol-poison', 'local', 'user', 'preference', "
            "'{\"confidence_threshold\": 0.6, \"bogus_key\": 1}', 1, 1, 'admin', ?, 'poison')",
            (now,),
        )
    result = service.propose(
        ctx(), "explicit_remember", "evt-poison",
        {"text": "以后回答先给结论", "_fixture_candidates": [{
            "memory_type": "preference", "scope_type": "user",
            "identity": {"preference_key": "response_style"},
            "content": "回答先给结论", "confidence": 0.95,
            "evidence_status": "user_stated", "evidence_quote": "以后回答先给结论",
            "sensitivity": "internal",
        }]},
    )
    outcomes = process_n_times(service, result["event_id"], settings.worker_max_attempts)
    assert outcomes == ["retry", "retry", "retry"]
    with service.db.read() as conn:
        event = event_repo.get_event(conn, result["event_id"])
    assert event["status"] == "failed"
    assert "unexpected" in event["last_error"]
    assert event["last_error"]  # error recorded for diagnosis
    service.db.close()
