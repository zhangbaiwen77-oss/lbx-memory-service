"""Regression tests for extraction gates (final-review findings C1, I3, I5)."""

from datetime import datetime, timezone

from memory_service.config import Settings
from memory_service.core.time import utcnow_iso
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo, audit_repo, event_repo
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
            conn, settings.tenant_id, settings.user_id,
            settings.project_id_list, settings.org_domain,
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


def pref_candidate(content="回答先给结论", quote="以后回答先给结论", confidence=0.95):
    return {
        "memory_type": "preference",
        "scope_type": "user",
        "identity": {"preference_key": "response_style"},
        "content": content,
        "confidence": confidence,
        "evidence_status": "user_stated",
        "evidence_quote": quote,
        "sensitivity": "internal",
    }


def exp_candidate(evidence_status="verified"):
    return {
        "memory_type": "experience",
        "scope_type": "project",
        "identity": {
            "problem_signature": "port-conflict",
            "environment": "ci",
            "version": "v1",
            "solution_signature": "restart",
        },
        "content": "构建失败的端口冲突已在重启后恢复",
        "confidence": 0.9,
        "evidence_status": evidence_status,
        "evidence_quote": "构建失败的端口冲突已在重启后恢复",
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
            claimed = event_repo.claim_next(conn, utcnow_iso(), "2999-01-01T00:00:00+00:00")
        assert claimed["event_id"] == result["event_id"]
        assert service.process_event(result["event_id"]) == "succeeded"
    return result


def rejected_reasons(service):
    with service.db.read() as conn:
        rows = audit_repo.list_audit(conn, "local", limit=200)
    return [row["reason"] for row in rows if row["event_type"] == "rejected"]


def pref_item_status(service):
    with service.db.read() as conn:
        rows = conn.execute(
            "SELECT status FROM memory_item WHERE memory_type='preference' "
            "AND identity_key LIKE '%response_style%'"
        ).fetchall()
    return [row["status"] for row in rows]


def test_secret_in_non_text_payload_field_is_rejected(tmp_path):
    """C1: a secret in a non-text payload field must block the event."""
    service, _ = make_service(tmp_path)
    result = service.propose(
        ctx(), "explicit_remember", "evt-secret-payload",
        {"text": "设计完成", "config": {"api_key": "sk-abcdef1234567890"}},
    )
    assert result["status"] == "rejected"
    with service.db.read() as conn:
        event = event_repo.get_event(conn, result["event_id"])
        count = conn.execute("SELECT COUNT(*) AS c FROM memory_item").fetchone()["c"]
    assert event["status"] == "rejected"
    assert count == 0  # no memory written
    service.db.close()


def test_secret_in_candidate_content_is_hard_blocked(tmp_path):
    """C1: a secret inside candidate content/evidence must never be written.

    Drives the pipeline directly because in production candidates come from the
    LLM, not from the event payload (which propose preflight already blocks).
    """
    service, settings = make_service(tmp_path)
    leaked = pref_candidate(
        content="部署时使用 api_key=sk-abcdef1234567890 作为密钥",
        quote="api_key=sk-abcdef1234567890 作为密钥",
    )
    event_id = event_repo.insert_event(
        service.db.connect(), tenant_id="local", event_type="explicit_remember",
        source_event_id="evt-secret-candidate", user_id="local-user",
        payload={"text": "请记住部署偏好"}, status="processing",
    )
    event = dict(event_repo.get_event(service.db.connect(), event_id))
    from memory_service.extraction.schemas import Candidate as CandidateModel

    candidate = CandidateModel.model_validate(leaked)
    with service.db.write() as conn:
        service.pipeline.apply(conn, event, [candidate])
    assert "sensitive_blocked" in rejected_reasons(service)
    with service.db.read() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM memory_item").fetchone()["c"]
    assert count == 0
    service.db.close()


def test_low_confidence_new_version_stays_candidate(tmp_path):
    """I3: a NEW_VERSION below the confidence gate must not become active."""
    service, _ = make_service(tmp_path)
    project_ctx = ctx(project_id="proj-a")
    t1 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 1, 13, 0, 0, tzinfo=timezone.utc)
    # First implicit event creates a candidate preference.
    propose_and_process(
        service, project_ctx, "phase_completed", "evt-i3-1",
        "项目讨论中用户偏好先给结论", [pref_candidate(quote="用户偏好先给结论")],
        occurred_at=t1,
    )
    assert pref_item_status(service) == ["candidate"]
    # Second implicit event with different content and low confidence:
    # the NEW_VERSION must not activate the chain.
    propose_and_process(
        service, project_ctx, "phase_completed", "evt-i3-2",
        "项目讨论中用户偏好先给理由",
        [pref_candidate(content="回答先给理由", quote="用户偏好先给理由", confidence=0.3)],
        occurred_at=t2,
    )
    assert pref_item_status(service) == ["candidate"]
    assert service.retrieve(ctx(), "先给理由", ["user"], 8)["items"] == []
    # The gated NEW_VERSION is audited as `candidate` with reason `threshold`.
    with service.db.read() as conn:
        audit_rows = audit_repo.list_audit(conn, "local", limit=200)
    assert any(row["reason"] == "threshold" and row["event_type"] == "candidate" for row in audit_rows)
    service.db.close()


def test_explicit_high_confidence_correction_activates_new_version(tmp_path):
    """I3 control: the gate must not demote a passing explicit correction."""
    service, _ = make_service(tmp_path)
    propose_and_process(
        service, ctx(), "explicit_remember", "evt-i3-3",
        "以后回答先给结论", [pref_candidate()],
        occurred_at=datetime(2026, 1, 1, 8, 0, 0, tzinfo=timezone.utc),
    )
    propose_and_process(
        service, ctx(), "correction", "evt-i3-4",
        "以后回答先给理由",
        [pref_candidate(content="回答先给理由", quote="以后回答先给理由")],
        occurred_at=datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc),
    )
    items = service.retrieve(ctx(), "回答", ["user"], 8)["items"]
    assert [item["content"] for item in items] == ["回答先给理由"]
    service.db.close()


def test_experience_conversation_is_candidate_but_tool_verified_is_active(tmp_path):
    """I5: conversation experience is a candidate; only verified tool results go active."""
    service, _ = make_service(tmp_path)
    # A conversation-derived experience is accepted, but downgraded from the
    # model's claimed "verified" and kept as a candidate (not recallable yet).
    propose_and_process(
        service, ctx(project_id="proj-a"), "phase_completed", "evt-i5-1",
        "构建失败的端口冲突已在重启后恢复", [exp_candidate(evidence_status="verified")],
    )
    with service.db.read() as conn:
        rows = conn.execute(
            "SELECT status FROM memory_item WHERE memory_type='experience'"
        ).fetchall()
    assert [row["status"] for row in rows] == ["candidate"]
    with service.db.read() as conn:
        evidence = conn.execute(
            "SELECT evidence_status FROM memory_version "
            "WHERE memory_id=(SELECT memory_id FROM memory_item WHERE memory_type='experience')"
        ).fetchone()["evidence_status"]
    assert evidence == "user_stated"
    # tool_verified with planned evidence is still rejected.
    propose_and_process(
        service, ctx(project_id="proj-a"), "tool_verified", "evt-i5-2",
        "构建失败的端口冲突已在重启后恢复", [exp_candidate(evidence_status="planned")],
    )
    assert "experience_unverified" in rejected_reasons(service)
    # tool_verified with verified evidence is active and recallable.
    propose_and_process(
        service, ctx(project_id="proj-a"), "tool_verified", "evt-i5-3",
        "构建失败的端口冲突已在重启后恢复", [exp_candidate(evidence_status="verified")],
    )
    with service.db.read() as conn:
        rows = conn.execute(
            "SELECT status FROM memory_item WHERE memory_type='experience'"
        ).fetchall()
    # Same identity key: the verified tool event upgrades the existing
    # conversational candidate instead of creating a second row.
    assert [row["status"] for row in rows] == ["active"]
    items = service.retrieve(
        ctx(project_id="proj-a"), "端口冲突", ["project"], 8
    )["items"]
    assert len(items) == 1
    service.db.close()


def test_conversational_experience_can_be_active_when_opted_in(tmp_path):
    service, _ = make_service(tmp_path, conversational_experience_active=True)
    propose_and_process(
        service, ctx(project_id="proj-a"), "explicit_remember", "evt-exp-active",
        "构建失败的端口冲突已在重启后恢复", [exp_candidate(evidence_status="user_stated")],
    )
    items = service.retrieve(ctx(project_id="proj-a"), "端口冲突", ["project"], 8)["items"]
    assert len(items) == 1
    service.db.close()
