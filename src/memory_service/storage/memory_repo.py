import json
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True)
class MemoryItem:
    memory_id: str
    tenant_id: str
    scope_type: str
    scope_id: str
    memory_type: str
    identity_key: str
    identity_hash: str
    status: str
    publication_status: str | None
    current_version: int
    generation_mode: str
    project_id: str | None
    workspace_id: str | None
    maintainer_id: str | None
    created_by: str
    created_at: str
    updated_at: str
    deleted_at: str | None

    @classmethod
    def from_row(cls, row):
        return cls(**{key: row[key] for key in cls.__dataclass_fields__})


@dataclass(frozen=True)
class MemoryVersion:
    version_id: str
    memory_id: str
    version: int
    status: str
    content: str
    normalized_content: str
    confidence: float
    support_count: int
    source_type: str
    source_id: str | None
    source_rank: str
    evidence_refs: str
    evidence_status: str
    sensitivity_level: str
    prompt_version: str
    policy_version: int
    effective_from: str | None
    effective_to: str | None
    expire_at: str | None
    created_by: str
    created_at: str
    supersedes_version: int | None

    @classmethod
    def from_row(cls, row):
        return cls(**{key: row[key] for key in cls.__dataclass_fields__})

    def evidence_list(self) -> list[dict]:
        return json.loads(self.evidence_refs)


_ITEM_COLUMNS = ", ".join(MemoryItem.__dataclass_fields__)
_VERSION_COLUMNS = ", ".join(MemoryVersion.__dataclass_fields__)


def insert_item(conn, item: MemoryItem) -> None:
    placeholders = ", ".join("?" for _ in MemoryItem.__dataclass_fields__)
    conn.execute(
        f"INSERT INTO memory_item ({_ITEM_COLUMNS}) VALUES ({placeholders})",
        tuple(getattr(item, name) for name in MemoryItem.__dataclass_fields__),
    )


def insert_version(conn, version: MemoryVersion) -> None:
    placeholders = ", ".join("?" for _ in MemoryVersion.__dataclass_fields__)
    conn.execute(
        f"INSERT INTO memory_version ({_VERSION_COLUMNS}) VALUES ({placeholders})",
        tuple(getattr(version, name) for name in MemoryVersion.__dataclass_fields__),
    )


def get_item(conn, memory_id: str) -> MemoryItem | None:
    row = conn.execute(
        "SELECT * FROM memory_item WHERE memory_id = ?", (memory_id,)
    ).fetchone()
    return MemoryItem.from_row(row) if row else None


def get_version(conn, memory_id: str, version: int) -> MemoryVersion | None:
    row = conn.execute(
        "SELECT * FROM memory_version WHERE memory_id=? AND version=?",
        (memory_id, version),
    ).fetchone()
    return MemoryVersion.from_row(row) if row else None


def get_current(conn, memory_id: str):
    item = get_item(conn, memory_id)
    if item is None:
        return None
    version = get_version(conn, memory_id, item.current_version)
    if version is None:
        return None
    return item, version


def find_live(conn, tenant_id, scope_type, scope_id, memory_type, identity_hash):
    row = conn.execute(
        "SELECT * FROM memory_item "
        "WHERE tenant_id=? AND scope_type=? AND scope_id=? AND memory_type=? "
        "AND identity_hash=? AND status IN ('candidate','active','conflicted')",
        (tenant_id, scope_type, scope_id, memory_type, identity_hash),
    ).fetchone()
    if row is None:
        return None
    item = MemoryItem.from_row(row)
    version = get_version(conn, item.memory_id, item.current_version)
    if version is None:
        return None
    return item, version


def set_item_status(conn, memory_id: str, status: str, updated_at: str) -> None:
    conn.execute(
        "UPDATE memory_item SET status=?, updated_at=? WHERE memory_id=?",
        (status, updated_at, memory_id),
    )


def set_version_status(conn, version_id: str, status: str) -> None:
    conn.execute(
        "UPDATE memory_version SET status=? WHERE version_id=?", (status, version_id)
    )


def set_current_version(conn, memory_id: str, version: int, updated_at: str) -> None:
    conn.execute(
        "UPDATE memory_item SET current_version=?, updated_at=? WHERE memory_id=?",
        (version, updated_at, memory_id),
    )


def append_evidence(conn, version_id: str, evidence_ref: dict, support_count: int) -> None:
    row = conn.execute(
        "SELECT evidence_refs FROM memory_version WHERE version_id=?", (version_id,)
    ).fetchone()
    refs = json.loads(row["evidence_refs"])
    refs.append(evidence_ref)
    conn.execute(
        "UPDATE memory_version SET evidence_refs=?, support_count=? WHERE version_id=?",
        (json.dumps(refs, ensure_ascii=False), support_count, version_id),
    )


def list_recallable(conn, tenant_id, user_id, project_ids, org_domains, include_org=True):
    scope_clauses = ["(i.scope_type='user' AND i.scope_id=?)"]
    params: list = [tenant_id, user_id]
    if project_ids:
        placeholders = ",".join("?" for _ in project_ids)
        scope_clauses.append(f"(i.scope_type='project' AND i.scope_id IN ({placeholders}))")
        params.extend(project_ids)
    if include_org and org_domains:
        placeholders = ",".join("?" for _ in org_domains)
        scope_clauses.append(f"(i.scope_type='org' AND i.scope_id IN ({placeholders}))")
        params.extend(org_domains)
    sql = (
        "SELECT * FROM memory_item i "
        "WHERE i.tenant_id=? AND i.status='active' "
        f"AND ({' OR '.join(scope_clauses)}) "
        "AND (i.scope_type <> 'org' OR i.publication_status='published')"
    )
    result = []
    for row in conn.execute(sql, params):
        item = MemoryItem.from_row(row)
        version = get_version(conn, item.memory_id, item.current_version)
        if version is not None:
            result.append((item, version))
    return result


def list_items(conn, tenant_id, scope_type=None, scope_id=None, statuses=None, memory_types=None, limit=100):
    clauses = ["tenant_id=?"]
    params: list = [tenant_id]
    if scope_type:
        clauses.append("scope_type=?")
        params.append(scope_type)
    if scope_id:
        clauses.append("scope_id=?")
        params.append(scope_id)
    if statuses:
        clauses.append(f"status IN ({','.join('?' for _ in statuses)})")
        params.extend(statuses)
    if memory_types:
        clauses.append(f"memory_type IN ({','.join('?' for _ in memory_types)})")
        params.extend(memory_types)
    params.append(limit)
    rows = conn.execute(
        f"SELECT * FROM memory_item WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?",
        params,
    ).fetchall()
    return [MemoryItem.from_row(row) for row in rows]


def list_identity_hints(conn, tenant_id, user_id, project_id, limit=30):
    """Current live identities for the event's user/project scopes.

    Fed to the extractor so it can reuse a key for the same rule instead of
    inventing a new one; this is what makes cross-session dedup and revocation
    deterministic rather than wording-dependent.
    """
    clauses = [
        "mi.tenant_id=?",
        "mi.status IN ('candidate','active','conflicted')",
    ]
    params: list = [tenant_id]
    if project_id:
        clauses.append(
            "((mi.scope_type='user' AND mi.scope_id=?) OR "
            "(mi.scope_type='project' AND mi.scope_id=?))"
        )
        params.extend([user_id, project_id])
    else:
        clauses.append("(mi.scope_type='user' AND mi.scope_id=?)")
        params.append(user_id)
    params.append(limit)
    rows = conn.execute(
        "SELECT mi.memory_type, mi.scope_type, mi.identity_key, mv.content "
        "FROM memory_item mi "
        "JOIN memory_version mv ON mv.memory_id=mi.memory_id "
        "AND mv.version=mi.current_version "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY mi.updated_at DESC LIMIT ?",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def list_versions(conn, memory_id: str) -> list[MemoryVersion]:
    rows = conn.execute(
        "SELECT * FROM memory_version WHERE memory_id=? ORDER BY version",
        (memory_id,),
    ).fetchall()
    return [MemoryVersion.from_row(row) for row in rows]


def delete_versions(conn, memory_id: str) -> None:
    conn.execute("DELETE FROM memory_version WHERE memory_id=?", (memory_id,))


def insert_tombstone(conn, **values) -> None:
    values.setdefault("tombstone_id", str(uuid4()))
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    conn.execute(
        f"INSERT INTO memory_tombstone ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def find_tombstone(conn, tenant_id, scope_type, scope_id, memory_type, identity_hash, content_digest):
    return conn.execute(
        "SELECT * FROM memory_tombstone WHERE tenant_id=? AND scope_type=? AND scope_id=? "
        "AND memory_type=? AND identity_hash=? AND content_digest=?",
        (tenant_id, scope_type, scope_id, memory_type, identity_hash, content_digest),
    ).fetchone()
