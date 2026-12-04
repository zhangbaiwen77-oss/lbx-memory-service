import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import ValidationError

from memory_service.core.enums import (
    EventType,
    EvidenceStatus,
    GenerationMode,
    MemoryType,
    PublicationStatus,
    ScopeType,
    SourceRank,
    Status,
    VersionStatus,
)
from memory_service.core.errors import MemoryError
from memory_service.core.identity import build_identity_key, identity_hash
from memory_service.core.text import content_digest, normalize_text
from memory_service.core.time import utcnow_iso
from memory_service.extraction.client import (
    FakeLLMClient,
    LLMPermanentError,
    LLMTransientError,
    OpenAICompatibleClient,
)
from memory_service.extraction.pipeline import ExtractionPipeline, payload_text
from memory_service.policies.matrix import hard_allowed
from memory_service.policies.sensitivity import scan_text
from memory_service.retrieval import engine
from memory_service.retrieval.normalize import compact_text
from memory_service.storage import (
    admin_repo,
    audit_repo,
    checkpoint_repo,
    event_repo,
    fts,
    memory_repo,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RequestContext:
    tenant_id: str
    user_id: str
    project_id: str | None = None
    workspace_id: str | None = None
    application_id: str | None = None
    agent_id: str | None = None
    model_id: str | None = None
    request_id: str | None = None
    role: str = "runtime"


class Forbidden(MemoryError):
    code = "forbidden"


class NotFound(MemoryError):
    code = "not_found"


class InvalidRequest(MemoryError):
    code = "invalid_request"


class MemoryService:
    def __init__(self, db, settings, llm=None):
        self.db = db
        self.settings = settings
        if llm is None and settings.llm_mode == "fake":
            llm = FakeLLMClient()
        if llm is None and settings.llm_base_url and settings.llm_api_key:
            llm = OpenAICompatibleClient(
                settings.llm_base_url,
                settings.llm_api_key,
                settings.llm_model,
                settings.llm_timeout_seconds,
                settings.llm_max_retries,
            )
        self.pipeline = ExtractionPipeline(settings, llm)

    def _authorize_project(self, ctx: RequestContext) -> None:
        if ctx.project_id is None:
            return
        with self.db.read() as conn:
            allowed = admin_repo.has_permission(
                conn, ctx.tenant_id, ctx.user_id, "project", ctx.project_id, "read"
            )
        if not allowed:
            raise Forbidden("project not authorized")

    def _get_org_item(self, conn, memory_id: str):
        item = memory_repo.get_item(conn, memory_id)
        if item is None:
            raise NotFound("memory not found")
        if item.scope_type != ScopeType.ORG:
            raise InvalidRequest("only org knowledge can be managed here")
        return item

    def _upsert_org_entry(self, conn, ctx, scope_id, entry) -> dict:
        memory_type = MemoryType(entry["memory_type"])
        if memory_type not in {MemoryType.FACT, MemoryType.RULE, MemoryType.RESOURCE}:
            raise InvalidRequest("org knowledge supports fact/rule/resource only")
        if not hard_allowed(ScopeType.ORG, memory_type, GenerationMode.MANUAL_IMPORT):
            raise InvalidRequest("scope/type not allowed for org")
        identity_key = build_identity_key(memory_type, entry["identity"])
        identity_hash_value = identity_hash(identity_key)
        content = normalize_text(entry["content"])
        publication = entry.get("publication_status", "draft")
        if publication not in {PublicationStatus.DRAFT, PublicationStatus.PUBLISHED}:
            raise InvalidRequest("invalid publication status")
        sensitivity = entry.get("sensitivity", "internal")

        existing = memory_repo.find_live(
            conn, ctx.tenant_id, ScopeType.ORG, scope_id, memory_type, identity_hash_value
        )
        now = utcnow_iso()
        if existing is None:
            memory_id = str(uuid4())
            item = memory_repo.MemoryItem(
                memory_id=memory_id,
                tenant_id=ctx.tenant_id,
                scope_type=ScopeType.ORG,
                scope_id=scope_id,
                memory_type=memory_type,
                identity_key=identity_key,
                identity_hash=identity_hash_value,
                status=Status.ACTIVE if publication == PublicationStatus.PUBLISHED else Status.CANDIDATE,
                publication_status=publication,
                current_version=1,
                generation_mode=GenerationMode.MANUAL_IMPORT,
                project_id=None,
                workspace_id=None,
                maintainer_id=ctx.user_id,
                created_by=ctx.user_id,
                created_at=now,
                updated_at=now,
                deleted_at=None,
            )
            version = memory_repo.MemoryVersion(
                version_id=str(uuid4()),
                memory_id=memory_id,
                version=1,
                status=VersionStatus.CURRENT,
                content=content,
                normalized_content=content,
                confidence=1.0,
                support_count=1,
                source_type="import",
                source_id=entry.get("source_id"),
                source_rank=SourceRank.MANUAL_ORG,
                evidence_refs=json.dumps([], ensure_ascii=False),
                evidence_status=EvidenceStatus.VERIFIED,
                sensitivity_level=sensitivity,
                prompt_version="manual-v1",
                policy_version=1,
                effective_from=entry.get("effective_from"),
                effective_to=None,
                expire_at=entry.get("expire_at"),
                created_by=ctx.user_id,
                created_at=now,
                supersedes_version=None,
            )
            memory_repo.insert_item(conn, item)
            memory_repo.insert_version(conn, version)
            audit_repo.append_audit(
                conn, ctx.tenant_id, memory_id, "imported", ctx.user_id, "manual_import",
                {"type": memory_type, "publication": publication},
            )
        else:
            item, current = existing
            memory_id = item.memory_id
            if current.normalized_content != content:
                new_version = item.current_version + 1
                memory_repo.set_version_status(conn, current.version_id, VersionStatus.SUPERSEDED)
                version = memory_repo.MemoryVersion(
                    version_id=str(uuid4()),
                    memory_id=memory_id,
                    version=new_version,
                    status=VersionStatus.CURRENT,
                    content=content,
                    normalized_content=content,
                    confidence=1.0,
                    support_count=1,
                    source_type="import",
                    source_id=entry.get("source_id"),
                    source_rank=SourceRank.MANUAL_ORG,
                    evidence_refs=json.dumps([], ensure_ascii=False),
                    evidence_status=EvidenceStatus.VERIFIED,
                    sensitivity_level=sensitivity,
                    prompt_version="manual-v1",
                    policy_version=1,
                    effective_from=entry.get("effective_from"),
                    effective_to=None,
                    expire_at=entry.get("expire_at"),
                    created_by=ctx.user_id,
                    created_at=now,
                    supersedes_version=current.version,
                )
                memory_repo.insert_version(conn, version)
                memory_repo.set_current_version(conn, memory_id, new_version, now)
                audit_repo.append_audit(
                    conn, ctx.tenant_id, memory_id, "updated", ctx.user_id, "manual_import",
                    {"version": new_version},
                )
            status = Status.ACTIVE if publication == PublicationStatus.PUBLISHED else Status.CANDIDATE
            conn.execute(
                "UPDATE memory_item SET publication_status=?, status=?, maintainer_id=?, updated_at=? "
                "WHERE memory_id=?",
                (publication, status, ctx.user_id, now, memory_id),
            )
            item = memory_repo.get_item(conn, memory_id)
            version = memory_repo.get_version(conn, memory_id, item.current_version)

        if item.status == Status.ACTIVE and item.publication_status == PublicationStatus.PUBLISHED:
            fts.index_memory(conn, memory_id, version.content)
        else:
            fts.remove_memory(conn, memory_id)
        return {"memory_id": memory_id, "status": item.status}

    def upsert_knowledge(self, ctx: RequestContext, scope_id: str, entries: list[dict]) -> dict:
        if ctx.role != "admin":
            raise Forbidden("admin role required")
        with self.db.write() as conn:
            memories = [self._upsert_org_entry(conn, ctx, scope_id, entry) for entry in entries]
        return {"memories": memories}

    def import_package(self, ctx: RequestContext, package: dict) -> dict:
        if ctx.role != "admin":
            raise Forbidden("admin role required")
        scope_id = package.get("scope_id", self.settings.org_domain)
        with self.db.write() as conn:
            package_id = admin_repo.insert_knowledge_package(
                conn,
                tenant_id=ctx.tenant_id,
                name=package["name"],
                version=package["version"],
                source=package.get("source"),
                maintainer_id=ctx.user_id,
                status="imported",
                imported_by=ctx.user_id,
            )
            memories = []
            for index, entry in enumerate(package["entries"]):
                result = self._upsert_org_entry(conn, ctx, scope_id, entry)
                admin_repo.link_package_entry(conn, package_id, result["memory_id"], index)
                memories.append(result)
        return {"package_id": package_id, "memories": memories}

    def publish_knowledge(self, ctx: RequestContext, memory_id: str) -> dict:
        if ctx.role != "admin":
            raise Forbidden("admin role required")
        with self.db.write() as conn:
            item = self._get_org_item(conn, memory_id)
            now = utcnow_iso()
            conn.execute(
                "UPDATE memory_item SET status=?, publication_status=?, updated_at=? WHERE memory_id=?",
                (Status.ACTIVE, PublicationStatus.PUBLISHED, now, memory_id),
            )
            version = memory_repo.get_version(conn, memory_id, item.current_version)
            fts.index_memory(conn, memory_id, version.content)
            audit_repo.append_audit(
                conn, ctx.tenant_id, memory_id, "published", ctx.user_id, "manual_publish", {}
            )
        return {"memory_id": memory_id, "status": Status.ACTIVE}

    def revoke_knowledge(self, ctx: RequestContext, memory_id: str) -> dict:
        if ctx.role != "admin":
            raise Forbidden("admin role required")
        with self.db.write() as conn:
            item = self._get_org_item(conn, memory_id)
            versions = memory_repo.list_versions(conn, memory_id)
            previous = [v for v in versions if v.version < item.current_version]
            if previous:
                restored = previous[-1]
                now = utcnow_iso()
                memory_repo.set_version_status(conn, restored.version_id, VersionStatus.CURRENT)
                for version in versions:
                    if version.version >= item.current_version:
                        memory_repo.set_version_status(conn, version.version_id, VersionStatus.SUPERSEDED)
                memory_repo.set_current_version(conn, memory_id, restored.version, now)
                conn.execute(
                    "UPDATE memory_item SET status=?, publication_status=?, updated_at=? WHERE memory_id=?",
                    (Status.ACTIVE, PublicationStatus.PUBLISHED, now, memory_id),
                )
                fts.index_memory(conn, memory_id, restored.content)
                audit_repo.append_audit(
                    conn, ctx.tenant_id, memory_id, "revoked", ctx.user_id, "manual_revoke",
                    {"restored_version": restored.version},
                )
                return {"memory_id": memory_id, "restored_version": restored.version, "deleted": False}
            self._delete_memory(conn, item, ctx.user_id, "manual_revoke")
            return {"memory_id": memory_id, "deleted": True}

    def admin_delete(self, ctx: RequestContext, memory_id: str, reason: str | None = None) -> dict:
        if ctx.role != "admin":
            raise Forbidden("admin role required")
        with self.db.write() as conn:
            item = memory_repo.get_item(conn, memory_id)
            if item is None:
                raise NotFound("memory not found")
            if item.scope_type == ScopeType.USER:
                raise InvalidRequest("use /me for user memory")
            self._delete_memory(conn, item, ctx.user_id, reason or "admin_delete")
        return {"memory_id": memory_id, "deleted": True}

    def _serialize_item(self, item, version, score, reason="keyword_match") -> dict:
        return {
            "memory_id": item.memory_id,
            "memory_type": item.memory_type,
            "scope": {"type": item.scope_type, "id": item.scope_id},
            "content": version.content,
            "version": version.version,
            "evidence_status": version.evidence_status,
            "source_type": version.source_type,
            "source_rank": version.source_rank,
            "score": score,
            "reason": reason,
            "effective_from": version.effective_from,
        }

    def _candidate_pairs(self, conn, query: str, pairs: list, top_k: int) -> list:
        """FTS shortlist per spec 11.2.

        For a compact query of >= 3 characters, FTS5 MATCH (trigram) narrows the
        candidate set; the shortlist is intersected with the permission-filtered
        recallable rows, so ACLs are always applied first. When FTS is
        unavailable or finds nothing, fall back to scoring all recallable rows
        (LIKE/bigram path). FTS is used as a filter only; ranking stays in
        `retrieval.engine.score_item`.
        """
        if not pairs or len(compact_text(query)) < 3:
            return pairs
        by_id = {item.memory_id: (item, version) for item, version in pairs}
        hits = fts.search(conn, query, max(top_k * 8, 50))
        shortlist = [by_id[memory_id] for memory_id, _rank in hits if memory_id in by_id]
        return shortlist or pairs

    def retrieve(self, ctx: RequestContext, query: str, scopes: list[str],
                 top_k: int, include_conflicts: bool = False) -> dict:
        if ctx.role != "runtime":
            raise Forbidden("runtime role required")
        self._authorize_project(ctx)
        allowed_scopes = {ScopeType(s) for s in scopes if s in {"user", "project"}}
        project_ids = []
        if ScopeType.PROJECT in allowed_scopes and ctx.project_id:
            project_ids = [ctx.project_id]
        with self.db.read() as conn:
            pairs = memory_repo.list_recallable(
                conn, ctx.tenant_id, ctx.user_id, project_ids, [], include_org=False
            )
            if ScopeType.USER not in allowed_scopes:
                pairs = [p for p in pairs if p[0].scope_type != ScopeType.USER]
            pairs = self._candidate_pairs(
                conn, query, pairs, min(top_k, self.settings.recall_max_top_k)
            )
            now = utcnow_iso()
            scored = []
            for item, version in pairs:
                score = engine.score_item(query, item, version, now)
                if score > 0:
                    scored.append(engine.ScoredItem(item, version, score))
            selected, truncated = engine.select(
                scored,
                min(top_k, self.settings.recall_max_top_k),
                self.settings.recall_token_budget,
            )
            items = [self._serialize_item(s.item, s.version, s.score) for s in selected]
            usage_ids = [
                admin_repo.insert_usage(
                    conn,
                    request_id=ctx.request_id,
                    memory_id=s.item.memory_id,
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id,
                    score=s.score,
                    application_id=ctx.application_id,
                    agent_id=ctx.agent_id,
                    model_id=ctx.model_id,
                )
                for s in selected
            ]
            conflicts = []
            if include_conflicts:
                scope_clauses = ["(scope_type='user' AND scope_id=?)"]
                params = [ctx.tenant_id, ctx.user_id]
                if project_ids:
                    placeholders = ",".join("?" for _ in project_ids)
                    scope_clauses.append(f"(scope_type='project' AND scope_id IN ({placeholders}))")
                    params.extend(project_ids)
                rows = conn.execute(
                    "SELECT memory_id, identity_key FROM memory_item "
                    "WHERE tenant_id=? AND status='conflicted' "
                    f"AND ({' OR '.join(scope_clauses)})",
                    params,
                ).fetchall()
                conflicts = [dict(row) for row in rows]
        return {"items": items, "conflicts": conflicts, "truncated": truncated, "usage_ids": usage_ids}

    def search_knowledge(self, ctx: RequestContext, query: str, top_k: int) -> dict:
        if ctx.role != "runtime":
            raise Forbidden("runtime role required")
        with self.db.read() as conn:
            allowed = admin_repo.has_permission(
                conn, ctx.tenant_id, ctx.user_id, "org_domain", self.settings.org_domain, "read"
            )
            if not allowed:
                raise Forbidden("org domain not authorized")
            pairs = memory_repo.list_recallable(
                conn, ctx.tenant_id, ctx.user_id, [], [self.settings.org_domain], include_org=True
            )
            pairs = [p for p in pairs if p[0].scope_type == ScopeType.ORG]
            pairs = self._candidate_pairs(
                conn, query, pairs, min(top_k, self.settings.recall_max_top_k)
            )
            now = utcnow_iso()
            scored = []
            for item, version in pairs:
                score = engine.score_item(query, item, version, now)
                if score > 0:
                    scored.append(engine.ScoredItem(item, version, score))
            selected, truncated = engine.select(
                scored, min(top_k, self.settings.recall_max_top_k), self.settings.recall_token_budget
            )
            items = [self._serialize_item(s.item, s.version, s.score) for s in selected]
        return {"items": items, "truncated": truncated}

    def _delete_memory(self, conn, item, actor: str, reason: str) -> None:
        versions = memory_repo.list_versions(conn, item.memory_id)
        for version in versions:
            memory_repo.insert_tombstone(
                conn,
                memory_id=item.memory_id,
                tenant_id=item.tenant_id,
                scope_type=item.scope_type,
                scope_id=item.scope_id,
                memory_type=item.memory_type,
                identity_hash=item.identity_hash,
                content_digest=content_digest(version.content),
                deleted_at=utcnow_iso(),
                deleted_by=actor,
                reason=reason,
            )
        fts.remove_memory(conn, item.memory_id)
        memory_repo.delete_versions(conn, item.memory_id)
        now = utcnow_iso()
        conn.execute(
            "UPDATE memory_item SET status=?, deleted_at=?, updated_at=? WHERE memory_id=?",
            (Status.DELETED, now, now, item.memory_id),
        )
        audit_repo.append_audit(
            conn, item.tenant_id, item.memory_id, "deleted", actor, reason, {}
        )

    def _owned_user_item(self, conn, ctx, memory_id):
        item = memory_repo.get_item(conn, memory_id)
        if item is None:
            raise NotFound("memory not found")
        if item.scope_type != ScopeType.USER or item.scope_id != ctx.user_id:
            raise Forbidden("not owner")
        return item

    def list_memories(self, ctx, scope_type=None, statuses=None, memory_types=None, limit=100):
        self._authorize_project(ctx)
        scope_id = None
        if scope_type == "user":
            scope_id = ctx.user_id
        elif scope_type == "project":
            if not ctx.project_id:
                raise InvalidRequest("project_id required for project scope")
            scope_id = ctx.project_id
        with self.db.read() as conn:
            items = memory_repo.list_items(
                conn, ctx.tenant_id, scope_type=scope_type, scope_id=scope_id,
                statuses=statuses, memory_types=memory_types, limit=limit,
            )
            if scope_type is None:
                items = [item for item in items if item.scope_type != ScopeType.ORG]
            result = []
            for item in items:
                current = memory_repo.get_current(conn, item.memory_id)
                if current:
                    result.append(self._serialize_item(item, current[1], 0.0))
        return {"items": result}

    def get_memory(self, ctx, memory_id):
        with self.db.read() as conn:
            current = memory_repo.get_current(conn, memory_id)
            if current is None:
                raise NotFound("memory not found")
            item, version = current
            if item.scope_type == ScopeType.USER and item.scope_id != ctx.user_id:
                raise Forbidden("not owner")
            if item.scope_type == ScopeType.PROJECT:
                if not admin_repo.has_permission(conn, ctx.tenant_id, ctx.user_id, "project", item.scope_id, "read"):
                    raise Forbidden("project not authorized")
            if item.scope_type == ScopeType.ORG:
                if not admin_repo.has_permission(conn, ctx.tenant_id, ctx.user_id, "org_domain", item.scope_id, "read"):
                    raise Forbidden("org domain not authorized")
            versions = memory_repo.list_versions(conn, memory_id)
        return {
            "item": self._serialize_item(item, version, 0.0),
            "versions": [
                {"version": v.version, "status": v.status, "content": v.content, "created_at": v.created_at}
                for v in versions
            ],
        }

    def patch_my_memory(self, ctx, memory_id, content, sensitivity=None):
        if len(content) > self.settings.max_content_chars:
            raise InvalidRequest("content too long")
        if scan_text(content).hard_block:
            raise InvalidRequest("content contains sensitive data")
        with self.db.write() as conn:
            item = self._owned_user_item(conn, ctx, memory_id)
            current = memory_repo.get_version(conn, memory_id, item.current_version)
            now = utcnow_iso()
            new_version = item.current_version + 1
            memory_repo.set_version_status(conn, current.version_id, VersionStatus.SUPERSEDED)
            version = memory_repo.MemoryVersion(
                version_id=str(uuid4()),
                memory_id=memory_id,
                version=new_version,
                status=VersionStatus.CURRENT,
                content=normalize_text(content),
                normalized_content=normalize_text(content),
                confidence=1.0,
                support_count=1,
                source_type="manual",
                source_id=None,
                source_rank=SourceRank.USER_STATED,
                evidence_refs=json.dumps([], ensure_ascii=False),
                evidence_status=EvidenceStatus.USER_STATED,
                sensitivity_level=sensitivity or current.sensitivity_level,
                prompt_version="manual-v1",
                policy_version=1,
                effective_from=now,
                effective_to=None,
                expire_at=current.expire_at,
                created_by=ctx.user_id,
                created_at=now,
                supersedes_version=current.version,
            )
            memory_repo.insert_version(conn, version)
            memory_repo.set_current_version(conn, memory_id, new_version, now)
            memory_repo.set_item_status(conn, memory_id, Status.ACTIVE, now)
            fts.index_memory(conn, memory_id, version.content)
            audit_repo.append_audit(conn, ctx.tenant_id, memory_id, "updated", ctx.user_id, "user_edit", {})
        return {"memory_id": memory_id, "version": new_version}

    def delete_my_memory(self, ctx, memory_id):
        with self.db.write() as conn:
            item = self._owned_user_item(conn, ctx, memory_id)
            self._delete_memory(conn, item, ctx.user_id, "user_delete")
        return {"memory_id": memory_id, "deleted": True}

    def save_checkpoint(self, ctx, task_id, goal, completed_steps, todo_blockers, key_state, ttl_hours=None):
        ttl = ttl_hours or self.settings.checkpoint_ttl_hours
        expire_at = (datetime.now(timezone.utc) + timedelta(hours=ttl)).isoformat()
        with self.db.write() as conn:
            checkpoint_id = checkpoint_repo.upsert_checkpoint(
                conn,
                tenant_id=ctx.tenant_id,
                task_id=task_id,
                user_id=ctx.user_id,
                goal=goal,
                completed_steps=completed_steps,
                todo_blockers=todo_blockers,
                key_state=key_state,
                expire_at=expire_at,
                project_id=ctx.project_id,
                agent_id=ctx.agent_id,
                model_id=ctx.model_id,
            )
        return {"checkpoint_id": checkpoint_id, "expire_at": expire_at}

    def get_checkpoint(self, ctx, task_id):
        with self.db.read() as conn:
            row = checkpoint_repo.get_checkpoint(conn, ctx.tenant_id, ctx.user_id, task_id)
        if row is None:
            raise NotFound("checkpoint not found or expired")
        return {key: row[key] for key in row.keys()}

    def propose(self, ctx, event_type, source_event_id, payload, occurred_at=None):
        if ctx.role != "runtime":
            raise Forbidden("runtime role required")
        et = EventType(event_type)
        if et in {EventType.PHASE_COMPLETED, EventType.DECISION, EventType.TOOL_VERIFIED} and not ctx.project_id:
            raise InvalidRequest("project_id is required for this event type")
        if ctx.project_id:
            with self.db.read() as conn:
                if not admin_repo.has_permission(
                    conn, ctx.tenant_id, ctx.user_id, "project", ctx.project_id, "write"
                ):
                    raise Forbidden("project write not authorized")
        if et == EventType.SESSION_CHECKPOINT and (
            "task_id" not in payload or "goal" not in payload
        ):
            raise InvalidRequest("checkpoint payload requires task_id and goal")
        payload_json = json.dumps(payload, ensure_ascii=False)
        if len(payload_json.encode("utf-8")) > self.settings.max_payload_bytes:
            raise InvalidRequest("payload too large")
        # Preflight scans the full serialized payload: a secret in any field
        # (not only `text`) must never reach the external LLM.
        sensitive = scan_text(payload_json)
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(days=self.settings.event_retention_days)
        ).isoformat()
        if isinstance(occurred_at, datetime):
            occurred_at_str = occurred_at.isoformat()
        elif isinstance(occurred_at, str):
            occurred_at_str = occurred_at
        else:
            occurred_at_str = None

        with self.db.write() as conn:
            existing = event_repo.get_by_source_event(conn, source_event_id)
            if existing is not None:
                return {
                    "event_id": existing["event_id"],
                    "status": existing["status"],
                    "duplicate": True,
                }
            if sensitive.hard_block:
                event_id = event_repo.insert_event(
                    conn, tenant_id=ctx.tenant_id, event_type=et,
                    source_event_id=source_event_id, user_id=ctx.user_id,
                    payload=payload, project_id=ctx.project_id,
                    workspace_id=ctx.workspace_id, application_id=ctx.application_id,
                    agent_id=ctx.agent_id, model_id=ctx.model_id, status="rejected",
                    expires_at=expires_at, occurred_at=occurred_at_str,
                )
                audit_repo.append_audit(
                    conn, ctx.tenant_id, None, "rejected", ctx.user_id,
                    "sensitive_blocked", {"event_id": event_id},
                )
                return {"event_id": event_id, "status": "rejected", "duplicate": False}

            if et == EventType.SESSION_CHECKPOINT:
                checkpoint_id = checkpoint_repo.upsert_checkpoint(
                    conn,
                    tenant_id=ctx.tenant_id,
                    task_id=payload["task_id"],
                    user_id=ctx.user_id,
                    goal=payload["goal"],
                    completed_steps=payload.get("completed_steps", []),
                    todo_blockers=payload.get("todo_blockers", []),
                    key_state=payload.get("key_state", {}),
                    expire_at=payload.get("expire_at") or (
                        datetime.now(timezone.utc)
                        + timedelta(hours=self.settings.checkpoint_ttl_hours)
                    ).isoformat(),
                    project_id=ctx.project_id,
                    agent_id=ctx.agent_id,
                    model_id=ctx.model_id,
                )
                event_id = event_repo.insert_event(
                    conn, tenant_id=ctx.tenant_id, event_type=et,
                    source_event_id=source_event_id, user_id=ctx.user_id,
                    payload=payload, project_id=ctx.project_id,
                    workspace_id=ctx.workspace_id, application_id=ctx.application_id,
                    agent_id=ctx.agent_id, model_id=ctx.model_id, status="succeeded",
                    expires_at=expires_at, occurred_at=occurred_at_str,
                )
                return {
                    "event_id": event_id, "status": "succeeded",
                    "checkpoint_id": checkpoint_id, "duplicate": False,
                }

            status = (
                "succeeded"
                if et == EventType.TURN_EVIDENCE and not self.settings.distill_turn_evidence
                else "pending"
            )
            event_id = event_repo.insert_event(
                conn, tenant_id=ctx.tenant_id, event_type=et,
                source_event_id=source_event_id, user_id=ctx.user_id,
                payload=payload, project_id=ctx.project_id,
                workspace_id=ctx.workspace_id, application_id=ctx.application_id,
                agent_id=ctx.agent_id, model_id=ctx.model_id, status=status,
                expires_at=expires_at, occurred_at=occurred_at_str,
            )
        return {"event_id": event_id, "status": status, "duplicate": False}

    def _known_keys(self, conn, event) -> list[dict]:
        """Existing identities shown to the extractor for key reuse.

        Without this, the model invents a new key for the same rule whenever the
        wording changes, so dedup and revocation can never match. Only the
        event's own user/project scopes are exposed.
        """
        rows = memory_repo.list_identity_hints(
            conn,
            event["tenant_id"],
            event["user_id"],
            event["project_id"],
            limit=self.settings.known_keys_limit,
        )
        return [
            {
                "memory_type": row["memory_type"],
                "scope": row["scope_type"],
                "identity_key": row["identity_key"],
                "content": (row["content"] or "")[:120],
            }
            for row in rows
        ]

    def process_event(self, event_id: str) -> str:
        with self.db.read() as conn:
            event = event_repo.get_event(conn, event_id)
        if event is None:
            return "missing"
        if event["status"] != "processing":
            return event["status"]
        event_dict = dict(event)
        payload = json.loads(event["payload"])
        if scan_text(payload_text(payload)).hard_block:
            with self.db.write() as conn:
                event_repo.mark_rejected(conn, event_id, "sensitive_blocked")
                audit_repo.append_audit(
                    conn, event["tenant_id"], None, "rejected", "system",
                    "sensitive_blocked", {"event_id": event_id},
                )
            return "rejected"
        if self.pipeline.llm is None:
            # No extraction model configured: do not consume attempts and keep
            # the event pending (bounded retry delay) so it processes once the
            # LLM is configured.
            next_at = (
                datetime.now(timezone.utc)
                + timedelta(seconds=min(60, max(self.settings.worker_poll_seconds, 5)))
            ).isoformat()
            with self.db.write() as conn:
                event_repo.park_unconfigured(conn, event_id, next_at, "llm_not_configured")
            logger.warning(
                "event %s kept pending: no extraction model configured "
                "(set MEMORY_LLM_MODE=fake or MEMORY_LLM_BASE_URL/API_KEY/MODEL)",
                event_id,
            )
            return "unconfigured"
        try:
            with self.db.read() as conn:
                known_keys = self._known_keys(conn, event)
            candidates = self.pipeline.extract(event_dict, known_keys=known_keys)
            with self.db.write() as conn:
                current = event_repo.get_event(conn, event_id)
                if current["status"] != "processing":
                    return current["status"]
                self.pipeline.apply(conn, event_dict, candidates)
                event_repo.mark_succeeded(conn, event_id)
            return "succeeded"
        except LLMTransientError as exc:
            with self.db.write() as conn:
                if event["attempts"] >= self.settings.worker_max_attempts:
                    event_repo.mark_failed(conn, event_id, str(exc)[:500])
                else:
                    next_at = (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=min(60, 2 ** event["attempts"]))
                    ).isoformat()
                    event_repo.reschedule(conn, event_id, next_at, str(exc)[:500])
            return "retry"
        except (LLMPermanentError, ValidationError) as exc:
            with self.db.write() as conn:
                event_repo.mark_rejected(conn, event_id, str(exc)[:500])
                audit_repo.append_audit(
                    conn, event["tenant_id"], None, "rejected", "system",
                    "extraction_failed", {"event_id": event_id},
                )
            return "rejected"
        except Exception as exc:  # unexpected pipeline/policy failure
            # Never mark unexpected failures as rejected: bounded retry with
            # backoff, then terminal `failed` once attempts are exhausted.
            logger.exception("unexpected failure processing event %s", event_id)
            detail = f"unexpected: {exc}"[:500]
            with self.db.write() as conn:
                if event["attempts"] >= self.settings.worker_max_attempts:
                    event_repo.mark_failed(conn, event_id, detail)
                else:
                    next_at = (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=min(60, 2 ** event["attempts"]))
                    ).isoformat()
                    event_repo.reschedule(conn, event_id, next_at, detail)
            return "retry"

    def list_events(self, ctx, status=None):
        with self.db.read() as conn:
            rows = event_repo.list_events(conn, ctx.tenant_id, status=status)
        return {"items": [dict(row) for row in rows]}

    def stats(self, ctx):
        with self.db.read() as conn:
            memory_counts = [
                dict(row) for row in conn.execute(
                    "SELECT scope_type, memory_type, status, COUNT(*) AS count FROM memory_item "
                    "WHERE tenant_id=? GROUP BY scope_type, memory_type, status",
                    (ctx.tenant_id,),
                )
            ]
            event_counts = [
                dict(row) for row in conn.execute(
                    "SELECT status, COUNT(*) AS count FROM event_queue "
                    "WHERE tenant_id=? GROUP BY status",
                    (ctx.tenant_id,),
                )
            ]
            rejected_reasons = [
                dict(row) for row in conn.execute(
                    "SELECT reason, COUNT(*) AS count FROM memory_audit "
                    "WHERE tenant_id=? AND event_type='rejected' GROUP BY reason",
                    (ctx.tenant_id,),
                )
            ]
        return {"memory_counts": memory_counts, "event_counts": event_counts, "rejected_reasons": rejected_reasons}

    def list_audit(self, ctx, limit=100):
        with self.db.read() as conn:
            rows = audit_repo.list_audit(conn, ctx.tenant_id, limit=limit)
        return {"items": [dict(row) for row in rows]}
