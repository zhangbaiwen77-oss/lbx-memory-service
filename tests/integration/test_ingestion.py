from datetime import datetime, timezone

from memory_service.config import Settings
from memory_service.core.time import utcnow_iso
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo, event_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def make_service(tmp_path, **overrides):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        project_ids="proj-a,proj-b",
        llm_mode="fake",
        **overrides,
    )
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id, settings.project_id_list, settings.org_domain
        )
    return MemoryService(db, settings), settings


def ctx(project_id=None, agent_id="agent-a", role="runtime"):
    return RequestContext(
        tenant_id="local",
        user_id="local-user",
        project_id=project_id,
        agent_id=agent_id,
        role=role,
    )


def pref_candidate(content="回答先给结论", quote="以后回答先给结论"):
    return {
        "memory_type": "preference",
        "scope_type": "user",
        "identity": {"preference_key": "response_style"},
        "content": content,
        "confidence": 0.95,
        "evidence_status": "user_stated",
        "evidence_quote": quote,
        "sensitivity": "internal",
    }


def rule_candidate(content="项目 A 使用 SQLite", quote="项目 A 使用 SQLite"):
    return {
        "memory_type": "rule",
        "scope_type": "project",
        "identity": {"rule_key": "storage"},
        "content": content,
        "confidence": 0.95,
        "evidence_status": "user_stated",
        "evidence_quote": quote,
        "sensitivity": "internal",
    }


def propose_and_process(service, context, event_type, source_event_id, text, candidates,
                        occurred_at=None):
    result = service.propose(
        context, event_type, source_event_id, {"text": text, "_fixture_candidates": candidates},
        occurred_at,
    )
    assert result["status"] in {"pending", "succeeded"}
    if result["status"] == "pending":
        with service.db.write() as conn:
            claimed = event_repo.claim_next(
                conn, utcnow_iso(), "2999-01-01T00:00:00+00:00"
            )
        assert claimed["event_id"] == result["event_id"]
        assert service.process_event(result["event_id"]) == "succeeded"
    return result


def test_explicit_preference_is_shared_across_agents(tmp_path):
    service, _ = make_service(tmp_path)
    propose_and_process(
        service, ctx(), "explicit_remember", "evt-1", "以后回答先给结论", [pref_candidate()]
    )
    result = service.retrieve(ctx(agent_id="agent-b"), "回答风格", ["user"], 8)
    assert [item["content"] for item in result["items"]] == ["回答先给结论"]
    service.db.close()


def test_project_rule_is_isolated_between_projects(tmp_path):
    service, _ = make_service(tmp_path)
    propose_and_process(
        service, ctx(project_id="proj-a"), "phase_completed", "evt-2",
        "项目 A 使用 SQLite 作为数据库", [rule_candidate()]
    )
    in_a = service.retrieve(ctx(project_id="proj-a"), "SQLite", ["project"], 8)
    in_b = service.retrieve(ctx(project_id="proj-b"), "SQLite", ["project"], 8)
    assert [item["content"] for item in in_a["items"]] == ["项目 A 使用 SQLite"]
    assert in_b["items"] == []
    service.db.close()


def test_correction_creates_new_version(tmp_path):
    service, _ = make_service(tmp_path)
    propose_and_process(
        service, ctx(), "explicit_remember", "evt-3", "以后回答先给结论", [pref_candidate()],
        occurred_at=datetime(2026, 1, 1, 8, 0, 0, tzinfo=timezone.utc),
    )
    corrected = pref_candidate(content="回答先给理由", quote="以后回答先给理由")
    propose_and_process(
        service, ctx(), "correction", "evt-4", "以后回答先给理由", [corrected],
        occurred_at=datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc),
    )
    result = service.retrieve(ctx(), "回答", ["user"], 8)
    assert result["items"][0]["content"] == "回答先给理由"
    assert result["items"][0]["version"] == 2
    service.db.close()


def test_bad_evidence_quote_is_rejected(tmp_path):
    service, _ = make_service(tmp_path)
    bad = pref_candidate(quote="这句话不在原文里")
    propose_and_process(
        service, ctx(), "explicit_remember", "evt-5", "以后回答先给结论", [bad]
    )
    assert service.retrieve(ctx(), "回答", ["user"], 8)["items"] == []
    service.db.close()


def test_tombstone_blocks_auto_but_not_explicit_readd(tmp_path):
    service, _ = make_service(tmp_path)
    propose_and_process(
        service, ctx(), "explicit_remember", "evt-6", "以后回答先给结论", [pref_candidate()]
    )
    memory_id = service.retrieve(ctx(), "回答", ["user"], 8)["items"][0]["memory_id"]
    service.delete_my_memory(ctx(), memory_id)
    assert service.retrieve(ctx(), "回答", ["user"], 8)["items"] == []

    auto_again = pref_candidate()
    propose_and_process(
        service, ctx(), "correction", "evt-7", "以后回答先给结论", [auto_again]
    )
    assert service.retrieve(ctx(), "回答", ["user"], 8)["items"] == []

    propose_and_process(
        service, ctx(), "explicit_remember", "evt-8", "以后回答先给结论", [pref_candidate()]
    )
    assert len(service.retrieve(ctx(), "回答", ["user"], 8)["items"]) == 1
    service.db.close()


def test_implicit_preference_needs_three_supports(tmp_path):
    service, _ = make_service(tmp_path)
    project_ctx = ctx(project_id="proj-a")
    for index in range(2):
        propose_and_process(
            service, project_ctx, "phase_completed", f"evt-p{index}",
            "项目讨论中用户偏好先给结论", [pref_candidate(quote="用户偏好先给结论")]
        )
    assert service.retrieve(ctx(), "回答", ["user"], 8)["items"] == []
    propose_and_process(
        service, project_ctx, "phase_completed", "evt-p2",
        "项目讨论中用户偏好先给结论", [pref_candidate(quote="用户偏好先给结论")]
    )
    assert len(service.retrieve(ctx(), "回答", ["user"], 8)["items"]) == 1
    service.db.close()


def test_occurred_at_is_stored_and_used_as_effective_from_fallback(tmp_path):
    service, _ = make_service(tmp_path)
    fixed_time = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
    # Propose with an explicit occurred_at datetime
    result = service.propose(
        ctx(), "explicit_remember", "evt-occ-1",
        {"text": "以后回答先给结论", "_fixture_candidates": [pref_candidate()]},
        occurred_at=fixed_time,
    )
    assert result["status"] == "pending"

    # Verify the event row stores occurred_at
    with service.db.read() as conn:
        event = event_repo.get_event(conn, result["event_id"])
    assert event["occurred_at"] == fixed_time.isoformat()

    # Process and verify the candidate uses occurred_at as effective_from fallback
    with service.db.write() as conn:
        event_repo.claim_next(conn, utcnow_iso(), "2999-01-01T00:00:00+00:00")
    assert service.process_event(result["event_id"]) == "succeeded"

    items = service.retrieve(ctx(), "回答", ["user"], 8)["items"]
    assert len(items) == 1
    assert items[0]["effective_from"] == fixed_time.isoformat()
    service.db.close()
