import pytest

from memory_service.core.enums import (
    EvidenceStatus,
    GenerationMode,
    MemoryType,
    ScopeType,
    SourceRank,
    Status,
    VersionStatus,
)
from memory_service.storage import memory_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def item(**overrides):
    base = dict(
        memory_id="m1",
        tenant_id="local",
        scope_type=ScopeType.USER,
        scope_id="local-user",
        memory_type=MemoryType.PREFERENCE,
        identity_key='{"preference_key": "tone"}',
        identity_hash="h1",
        status=Status.ACTIVE,
        publication_status=None,
        current_version=1,
        generation_mode=GenerationMode.AUTO_EXTRACT,
        project_id=None,
        workspace_id=None,
        maintainer_id=None,
        created_by="system",
        created_at="2026-12-02T00:00:00Z",
        updated_at="2026-12-02T00:00:00Z",
        deleted_at=None,
    )
    base.update(overrides)
    return memory_repo.MemoryItem(**base)


def version(**overrides):
    base = dict(
        version_id="v1",
        memory_id="m1",
        version=1,
        status=VersionStatus.CURRENT,
        content="先给结论",
        normalized_content="先给结论",
        confidence=0.9,
        support_count=1,
        source_type="conversation",
        source_id="evt-1",
        source_rank=SourceRank.USER_STATED,
        evidence_refs="[]",
        evidence_status=EvidenceStatus.USER_STATED,
        sensitivity_level="internal",
        prompt_version="extract-v1",
        policy_version=1,
        effective_from="2026-12-02T00:00:00Z",
        effective_to=None,
        expire_at=None,
        created_by="system",
        created_at="2026-12-02T00:00:00Z",
        supersedes_version=None,
    )
    base.update(overrides)
    return memory_repo.MemoryVersion(**base)


def test_insert_and_find_live(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        memory_repo.insert_item(conn, item())
        memory_repo.insert_version(conn, version())
        found = memory_repo.find_live(
            conn, "local", ScopeType.USER, "local-user", MemoryType.PREFERENCE, "h1"
        )
    assert found is not None
    assert found[0].memory_id == "m1"
    assert found[1].content == "先给结论"
    db.close()


def test_second_live_identity_is_rejected(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        memory_repo.insert_item(conn, item())
        memory_repo.insert_version(conn, version())
        with pytest.raises(Exception):
            memory_repo.insert_item(conn, item(memory_id="m2"))
    db.close()


def test_tombstone_lookup(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        memory_repo.insert_tombstone(
            conn,
            memory_id="m1",
            tenant_id="local",
            scope_type=ScopeType.USER,
            scope_id="local-user",
            memory_type=MemoryType.PREFERENCE,
            identity_hash="h1",
            content_digest="d1",
            deleted_at="2026-12-02T00:00:00Z",
            deleted_by="local-user",
            reason="user_delete",
        )
        assert memory_repo.find_tombstone(
            conn, "local", ScopeType.USER, "local-user", MemoryType.PREFERENCE, "h1", "d1"
        ) is not None
    db.close()
