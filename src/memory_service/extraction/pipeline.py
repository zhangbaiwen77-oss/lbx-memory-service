import json
from datetime import datetime, timezone
from uuid import uuid4

from memory_service.core.enums import (
    EventType,
    EvidenceStatus,
    GenerationMode,
    MemoryType,
    ScopeType,
    SourceRank,
    Status,
    VersionStatus,
)
from memory_service.core.errors import IdentityError
from memory_service.core.identity import build_identity_key, identity_hash
from memory_service.core.lifecycle import Existing, Incoming, MergeAction, decide_merge
from memory_service.core.text import content_digest, normalize_text
from memory_service.core.time import utcnow_iso
from memory_service.extraction.client import LLMTransientError
from memory_service.extraction.prompts import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt
from memory_service.extraction.schemas import Candidate, ExtractionResult
from memory_service.policies.matrix import (
    PolicyParams,
    WriteMode,
    default_policy,
    hard_allowed,
)
from memory_service.policies.sensitivity import scan_text
from memory_service.storage import admin_repo, audit_repo, fts, memory_repo

USER_TYPES = {ScopeType.USER: {MemoryType.PREFERENCE, MemoryType.FACT}}
# Ordinary conversation turns (and explicit "remember" turns) can yield the
# same set of long-term shapes. Experience is included so a problem-cause-fix
# conversation can be stored as a case instead of degrading into a rule.
CONVERSATION_TYPES = {
    **USER_TYPES,
    ScopeType.PROJECT: {
        MemoryType.FACT, MemoryType.RULE, MemoryType.DECISION,
        MemoryType.PROGRESS, MemoryType.EXPERIENCE,
    },
}
ALLOWED_SCOPES = {
    EventType.TURN_EVIDENCE: CONVERSATION_TYPES,
    EventType.PHASE_COMPLETED: {
        **USER_TYPES,
        ScopeType.PROJECT: {
            MemoryType.PROGRESS, MemoryType.FACT, MemoryType.RULE,
            MemoryType.RESOURCE, MemoryType.EXPERIENCE,
        },
    },
    EventType.DECISION: {
        **USER_TYPES,
        ScopeType.PROJECT: {
            MemoryType.DECISION, MemoryType.FACT, MemoryType.RULE,
            MemoryType.EXPERIENCE,
        },
    },
    EventType.EXPLICIT_REMEMBER: CONVERSATION_TYPES,
    EventType.CORRECTION: {
        **USER_TYPES,
        ScopeType.PROJECT: {
            MemoryType.FACT, MemoryType.RULE, MemoryType.DECISION,
            MemoryType.PROGRESS, MemoryType.EXPERIENCE, MemoryType.RESOURCE,
        },
    },
    EventType.TOOL_VERIFIED: {
        **USER_TYPES,
        ScopeType.PROJECT: {MemoryType.EXPERIENCE, MemoryType.PROGRESS, MemoryType.RESOURCE},
    },
}


def normalize_scope(candidate: Candidate, event_type: EventType, has_project: bool):
    """Move a candidate to the canonical scope for its type instead of dropping it.

    The extractor occasionally emits `rule/user` or `preference/project`. The
    type is the meaningful signal; the scope is derivable, so normalize it when
    the event type allows the type in the other scope. Returns None only when
    the type is not allowed in any scope for this event.
    """
    allowed = ALLOWED_SCOPES.get(event_type, {})
    memory_type = candidate.memory_type
    if memory_type in allowed.get(candidate.scope_type, set()):
        return candidate
    if has_project and memory_type in allowed.get(ScopeType.PROJECT, set()):
        return candidate.model_copy(update={"scope_type": ScopeType.PROJECT})
    if memory_type in allowed.get(ScopeType.USER, set()):
        return candidate.model_copy(update={"scope_type": ScopeType.USER})
    return None


def event_text(payload: dict) -> str:
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return text
    return json.dumps(payload, ensure_ascii=False)


def payload_text(payload: dict) -> str:
    """Full serialized payload used for preflight secret scanning.

    `event_text` returns the user-visible text and is used for evidence-quote
    matching; secrets may live in any payload field, so preflight must scan the
    entire serialized payload before anything is sent to the external LLM.
    """
    return json.dumps(payload, ensure_ascii=False)


def quote_matches(quote: str, source_text: str) -> bool:
    normalized_quote = normalize_text(quote).casefold()
    normalized_source = normalize_text(source_text).casefold()
    # Remove all whitespace for substring matching so that extra spaces in the quote
    # don't prevent it from being found in the source text.
    compact_quote = normalized_quote.replace(" ", "")
    compact_source = normalized_source.replace(" ", "")
    return bool(compact_quote) and compact_quote in compact_source


def _dt(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _source_rank(event_type: EventType, quote: str = "", user_text: str = "") -> SourceRank:
    if event_type in {EventType.EXPLICIT_REMEMBER, EventType.CORRECTION}:
        return SourceRank.USER_STATED
    if event_type == EventType.TOOL_VERIFIED:
        return SourceRank.VERIFIED_TOOL
    # turn_evidence carries both sides of the turn; a quote that comes from the
    # user's own message is user-stated, anything else is model-inferred.
    if (
        event_type == EventType.TURN_EVIDENCE
        and quote
        and user_text
        and quote_matches(quote, user_text)
    ):
        return SourceRank.USER_STATED
    return SourceRank.AI_INFERRED


class ExtractionPipeline:
    def __init__(self, settings, llm):
        self.settings = settings
        self.llm = llm

    def _policy(self, conn, tenant_id, scope_type, memory_type) -> tuple[PolicyParams, int]:
        row = admin_repo.get_active_policy(conn, tenant_id, scope_type, memory_type)
        if row is None:
            return default_policy(scope_type, memory_type), 1
        return PolicyParams(**json.loads(row["params"])), row["version"]

    def extract(self, event: dict, known_keys: list[dict] | None = None) -> list[Candidate]:
        if self.llm is None:
            raise LLMTransientError("no extraction model configured")
        payload = json.loads(event["payload"])
        raw = self.llm.complete_json(
            SYSTEM_PROMPT,
            build_user_prompt(event["event_type"], payload, known_keys=known_keys),
        )
        result = ExtractionResult.model_validate(raw)
        return result.candidates[:10]

    def apply(self, conn, event: dict, candidates: list[Candidate]) -> dict:
        payload = json.loads(event["payload"])
        source_text = event_text(payload)
        accepted = rejected = 0
        for candidate in candidates:
            outcome = self._apply_one(conn, event, candidate, source_text)
            if outcome == "rejected":
                rejected += 1
            else:
                accepted += 1
        return {"accepted": accepted, "rejected": rejected}

    def _reject(self, conn, event, candidate, reason: str) -> str:
        audit_repo.append_audit(
            conn,
            event["tenant_id"],
            None,
            "rejected",
            "system",
            reason,
            {
                "event_id": event["event_id"],
                "memory_type": str(candidate.memory_type),
                "content_digest": content_digest(candidate.content),
            },
        )
        return "rejected"

    def _apply_one(self, conn, event, candidate: Candidate, source_text: str) -> str:
        event_type = EventType(event["event_type"])
        payload = json.loads(event["payload"])
        original = candidate
        candidate = normalize_scope(
            candidate, event_type, has_project=bool(event["project_id"])
        )
        if candidate is None:
            return self._reject(conn, event, original, "scope_type_not_allowed")
        if not hard_allowed(candidate.scope_type, candidate.memory_type, GenerationMode.AUTO_EXTRACT):
            return self._reject(conn, event, candidate, "hard_rule")

        if candidate.sensitivity.value == "restricted":
            return self._reject(conn, event, candidate, "sensitive_restricted")
        if candidate.sensitivity.value == "confidential":
            return self._reject(conn, event, candidate, "sensitive_confidential")

        # Hard-block secrets that appear in the candidate itself (content or
        # evidence), independent of the model-declared sensitivity level.
        if scan_text(candidate.content).hard_block or scan_text(candidate.evidence_quote).hard_block:
            return self._reject(conn, event, candidate, "sensitive_blocked")

        conversational_experience = False
        if candidate.memory_type == MemoryType.EXPERIENCE:
            if event_type == EventType.TOOL_VERIFIED:
                if candidate.evidence_status != EvidenceStatus.VERIFIED:
                    # Tool-derived experience still requires a verified result.
                    return self._reject(conn, event, candidate, "experience_unverified")
            else:
                # Conversation-derived experience (case / skill lesson) is
                # allowed but never treated as verified. It is written as a
                # candidate unless the operator opts into immediate recall.
                if candidate.evidence_status == EvidenceStatus.VERIFIED:
                    candidate = candidate.model_copy(
                        update={"evidence_status": EvidenceStatus.USER_STATED}
                    )
                conversational_experience = True

        if not quote_matches(candidate.evidence_quote, source_text):
            return self._reject(conn, event, candidate, "evidence_mismatch")

        if candidate.scope_type == ScopeType.PROJECT:
            if not event["project_id"]:
                return self._reject(conn, event, candidate, "missing_project")
            scope_id = event["project_id"]
        else:
            scope_id = event["user_id"]

        try:
            identity_key = build_identity_key(candidate.memory_type, candidate.identity)
        except IdentityError:
            return self._reject(conn, event, candidate, "invalid_identity")
        identity_hash_value = identity_hash(identity_key)
        content = normalize_text(candidate.content)
        digest = content_digest(content)

        if event_type != EventType.EXPLICIT_REMEMBER:
            tombstone = memory_repo.find_tombstone(
                conn, event["tenant_id"], candidate.scope_type, scope_id,
                candidate.memory_type, identity_hash_value, digest,
            )
            if tombstone is not None:
                return self._reject(conn, event, candidate, "tombstoned")

        policy, policy_version = self._policy(
            conn, event["tenant_id"], candidate.scope_type, candidate.memory_type
        )
        if not policy.enabled or policy.write_mode != WriteMode.AUTO:
            return self._reject(conn, event, candidate, "policy_disabled")

        existing = memory_repo.find_live(
            conn, event["tenant_id"], candidate.scope_type, scope_id,
            candidate.memory_type, identity_hash_value,
        )
        now = utcnow_iso()
        effective_from = candidate.effective_from.isoformat() if candidate.effective_from else (event.get("occurred_at") or now)
        source_rank = _source_rank(
            event_type,
            candidate.evidence_quote,
            payload.get("user_text") or payload.get("text") or source_text,
        )
        explicit = event_type in {EventType.EXPLICIT_REMEMBER, EventType.CORRECTION}
        support_needed = (
            self.settings.preference_support_threshold
            if candidate.memory_type == MemoryType.PREFERENCE and not explicit
            else 1
        )
        base_active = candidate.confidence >= policy.confidence_threshold
        if conversational_experience and not self.settings.conversational_experience_active:
            base_active = False

        if existing is None:
            status = Status.ACTIVE if base_active and support_needed <= 1 else Status.CANDIDATE
            memory_id = str(uuid4())
            item = memory_repo.MemoryItem(
                memory_id=memory_id,
                tenant_id=event["tenant_id"],
                scope_type=candidate.scope_type,
                scope_id=scope_id,
                memory_type=candidate.memory_type,
                identity_key=identity_key,
                identity_hash=identity_hash_value,
                status=status,
                publication_status=None,
                current_version=1,
                generation_mode=GenerationMode.AUTO_EXTRACT,
                project_id=scope_id if candidate.scope_type == ScopeType.PROJECT else None,
                workspace_id=event["workspace_id"],
                maintainer_id=None,
                created_by="system",
                created_at=now,
                updated_at=now,
                deleted_at=None,
            )
            memory_repo.insert_item(conn, item)
            self._insert_version(
                conn, memory_id, 1, VersionStatus.CURRENT,
                candidate, content, source_rank, event, policy_version, effective_from, None, 1,
            )
            if status == Status.ACTIVE:
                fts.index_memory(conn, memory_id, content)
                audit_repo.append_audit(conn, event["tenant_id"], memory_id, "created", "system", "auto_extract", {})
            else:
                audit_repo.append_audit(conn, event["tenant_id"], memory_id, "candidate", "system", "threshold", {})
            return status.value

        item, current = existing
        action = decide_merge(
            Existing(
                current.normalized_content,
                SourceRank(current.source_rank),
                _dt(current.effective_from),
            ),
            Incoming(content, source_rank, _dt(effective_from)),
        )

        if action == MergeAction.APPEND_EVIDENCE:
            new_support = current.support_count + 1
            memory_repo.append_evidence(
                conn, current.version_id,
                {"event_id": event["event_id"], "quote": candidate.evidence_quote, "occurred_at": now},
                new_support,
            )
            if item.status == Status.CANDIDATE and base_active and new_support >= support_needed:
                memory_repo.set_item_status(conn, item.memory_id, Status.ACTIVE, now)
                fts.index_memory(conn, item.memory_id, current.content)
                audit_repo.append_audit(conn, event["tenant_id"], item.memory_id, "activated", "system", "threshold", {})
            return "appended"

        if action == MergeAction.NEW_VERSION:
            new_version = item.current_version + 1
            memory_repo.set_version_status(conn, current.version_id, VersionStatus.SUPERSEDED)
            self._insert_version(
                conn, item.memory_id, new_version, VersionStatus.CURRENT,
                candidate, content, source_rank, event, policy_version, effective_from,
                current.version, 1,
            )
            memory_repo.set_current_version(conn, item.memory_id, new_version, now)
            # The confidence gate applies to new versions too: a low-confidence
            # candidate (or an implicit preference below its support threshold)
            # starts as `candidate` and is not recallable or FTS-indexed.
            new_status = Status.ACTIVE if base_active and support_needed <= 1 else Status.CANDIDATE
            memory_repo.set_item_status(conn, item.memory_id, new_status, now)
            if new_status == Status.ACTIVE:
                fts.index_memory(conn, item.memory_id, content)
                audit_repo.append_audit(
                    conn, event["tenant_id"], item.memory_id, "updated", "system",
                    "new_version", {"version": new_version},
                )
                return "updated"
            fts.remove_memory(conn, item.memory_id)
            audit_repo.append_audit(
                conn, event["tenant_id"], item.memory_id, "candidate", "system",
                "threshold", {"version": new_version},
            )
            return "candidate"

        if action == MergeAction.CONFLICT:
            new_version = item.current_version + 1
            memory_repo.set_version_status(conn, current.version_id, VersionStatus.CONFLICT)
            self._insert_version(
                conn, item.memory_id, new_version, VersionStatus.CONFLICT,
                candidate, content, source_rank, event, policy_version, effective_from,
                current.version, 1,
            )
            memory_repo.set_current_version(conn, item.memory_id, new_version, now)
            memory_repo.set_item_status(conn, item.memory_id, Status.CONFLICTED, now)
            fts.remove_memory(conn, item.memory_id)
            audit_repo.append_audit(conn, event["tenant_id"], item.memory_id, "conflicted", "system", "merge", {"version": new_version})
            return "conflicted"

        audit_repo.append_audit(
            conn, event["tenant_id"], None, "rejected", "system", "low_rank",
            {"event_id": event["event_id"], "content_digest": digest},
        )
        return "rejected"

    def _insert_version(self, conn, memory_id, version, version_status, candidate, content,
                        source_rank, event, policy_version, effective_from,
                        supersedes_version, support_count):
        memory_repo.insert_version(
            conn,
            memory_repo.MemoryVersion(
                version_id=str(uuid4()),
                memory_id=memory_id,
                version=version,
                status=version_status,
                content=content,
                normalized_content=content,
                confidence=candidate.confidence,
                support_count=support_count,
                source_type="tool" if event["event_type"] == EventType.TOOL_VERIFIED.value else "conversation",
                source_id=event["event_id"],
                source_rank=source_rank,
                evidence_refs=json.dumps(
                    [{"event_id": event["event_id"], "quote": candidate.evidence_quote,
                      "occurred_at": utcnow_iso()}],
                    ensure_ascii=False,
                ),
                evidence_status=candidate.evidence_status,
                sensitivity_level=candidate.sensitivity,
                prompt_version=PROMPT_VERSION,
                policy_version=policy_version,
                effective_from=effective_from,
                effective_to=None,
                expire_at=candidate.expire_at.isoformat() if candidate.expire_at else None,
                created_by="system",
                created_at=utcnow_iso(),
                supersedes_version=supersedes_version,
            ),
        )
