"""Regression tests for the capture-expansion and scope-normalization fixes."""

from datetime import datetime, timezone

from memory_service.config import Settings
from memory_service.core.time import utcnow_iso
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo, event_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def make_service(tmp_path, llm=None, **overrides):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        project_ids="proj-a",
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
    return MemoryService(db, settings, llm=llm), settings


def ctx(project_id=None):
    return RequestContext(
        tenant_id="local", user_id="local-user", project_id=project_id, role="runtime"
    )


def process(service, event_id):
    with service.db.write() as conn:
        event_repo.claim_next(conn, utcnow_iso(), "2999-01-01T00:00:00+00:00")
    assert service.process_event(event_id) == "succeeded"


def preference_candidate(content, quote, key="response_style", scope="user"):
    return {
        "memory_type": "preference",
        "scope_type": scope,
        "identity": {"preference_key": key},
        "content": content,
        "confidence": 0.95,
        "evidence_status": "user_stated",
        "evidence_quote": quote,
        "sensitivity": "internal",
    }


def rule_candidate(content, quote, key="stockout_rule", scope="user"):
    return {
        "memory_type": "rule",
        "scope_type": scope,
        "identity": {"rule_key": key},
        "content": content,
        "confidence": 0.95,
        "evidence_status": "user_stated",
        "evidence_quote": quote,
        "sensitivity": "internal",
    }


def test_rule_user_scope_is_normalized_to_project(tmp_path):
    """The extractor often emits rule/user; the type is project-only, so move it."""
    service, _ = make_service(tmp_path)
    candidate = rule_candidate("断货率要剔除闭店门店", "断货率要剔除闭店门店")
    result = service.propose(
        ctx(project_id="proj-a"), "explicit_remember", "evt-scope-rule",
        {"text": "断货率要剔除闭店门店", "_fixture_candidates": [candidate]},
    )
    process(service, result["event_id"])
    with service.db.read() as conn:
        row = conn.execute(
            "SELECT memory_type, scope_type, scope_id FROM memory_item"
        ).fetchone()
    assert (row["memory_type"], row["scope_type"], row["scope_id"]) == (
        "rule", "project", "proj-a"
    )
    service.db.close()


def test_preference_project_scope_is_normalized_to_user(tmp_path):
    """preference/project is not allowed; keep the preference and move it to user."""
    service, _ = make_service(tmp_path)
    candidate = preference_candidate(
        "销售额用万元口径", "销售额用万元口径", scope="project"
    )
    result = service.propose(
        ctx(project_id="proj-a"), "explicit_remember", "evt-scope-pref",
        {"text": "销售额用万元口径", "_fixture_candidates": [candidate]},
    )
    process(service, result["event_id"])
    with service.db.read() as conn:
        row = conn.execute(
            "SELECT memory_type, scope_type, scope_id FROM memory_item"
        ).fetchone()
    assert (row["memory_type"], row["scope_type"], row["scope_id"]) == (
        "preference", "user", "local-user"
    )
    service.db.close()


def test_turn_evidence_is_evidence_only_by_default(tmp_path):
    service, _ = make_service(tmp_path)
    candidate = preference_candidate("回答先给结论", "回答先给结论")
    result = service.propose(
        ctx(), "turn_evidence", "evt-evidence-off",
        {"text": "回答先给结论", "_fixture_candidates": [candidate]},
    )
    assert result["status"] == "succeeded"
    with service.db.read() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM memory_item").fetchone()["c"]
    assert count == 0
    service.db.close()


def test_turn_evidence_is_distilled_when_enabled(tmp_path):
    service, _ = make_service(tmp_path, distill_turn_evidence=True,
                              preference_support_threshold=1)
    candidate = preference_candidate("回答先给结论", "回答先给结论")
    result = service.propose(
        ctx(), "turn_evidence", "evt-evidence-on",
        {"text": "回答先给结论", "_fixture_candidates": [candidate]},
    )
    assert result["status"] == "pending"
    process(service, result["event_id"])
    items = service.retrieve(ctx(), "回答先给结论", ["user"], 8)["items"]
    assert [item["content"] for item in items] == ["回答先给结论"]
    service.db.close()


class RecordingLLM:
    def __init__(self, candidates):
        self.candidates = list(candidates)
        self.prompts: list[str] = []

    def complete_json(self, system: str, user: str) -> dict:
        self.prompts.append(user)
        return {"candidates": [self.candidates.pop(0)]}


def test_known_keys_are_shown_and_reused_for_merge(tmp_path):
    """The second extraction must see the first key and merge into it."""
    first = preference_candidate("回答先给结论", "以后回答先给结论")
    second = preference_candidate("回答先给理由", "以后回答先给理由")
    llm = RecordingLLM([first, second])
    service, _ = make_service(tmp_path, llm=llm)
    r1 = service.propose(
        ctx(), "explicit_remember", "evt-known-1",
        {"text": "以后回答先给结论", "_fixture_candidates": [first]},
        datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc),
    )
    process(service, r1["event_id"])

    r2 = service.propose(
        ctx(), "explicit_remember", "evt-known-2",
        {"text": "以后回答先给理由", "_fixture_candidates": [second]},
        datetime(2026, 1, 1, 11, 0, 0, tzinfo=timezone.utc),
    )
    process(service, r2["event_id"])
    second_prompt = llm.prompts[-1]
    assert "KNOWN_KEYS_JSON" in second_prompt
    assert "response_style" in second_prompt
    assert "回答先给结论" in second_prompt

    items = service.retrieve(ctx(), "回答", ["user"], 8)["items"]
    assert [item["content"] for item in items] == ["回答先给理由"]
    with service.db.read() as conn:
        versions = conn.execute(
            "SELECT version, status FROM memory_version ORDER BY version"
        ).fetchall()
    assert [(row["version"], row["status"]) for row in versions] == [
        (1, "superseded"), (2, "current")
    ]
    service.db.close()
