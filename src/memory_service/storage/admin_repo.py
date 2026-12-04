import json
from uuid import uuid4

from memory_service.core.time import utcnow_iso


def seed_acl(conn, tenant_id, user_id, project_ids, org_domain) -> None:
    for project_id in project_ids:
        for permission in ("read", "write", "admin"):
            conn.execute(
                "INSERT OR IGNORE INTO memory_acl "
                "(tenant_id, subject_type, subject_id, resource_type, resource_id, permission) "
                "VALUES (?, 'user', ?, 'project', ?, ?)",
                (tenant_id, user_id, project_id, permission),
            )
    conn.execute(
        "INSERT OR IGNORE INTO memory_acl "
        "(tenant_id, subject_type, subject_id, resource_type, resource_id, permission) "
        "VALUES (?, 'user', ?, 'org_domain', ?, 'read')",
        (tenant_id, user_id, org_domain),
    )


def has_permission(conn, tenant_id, user_id, resource_type, resource_id, permission) -> bool:
    return conn.execute(
        "SELECT 1 FROM memory_acl WHERE tenant_id=? AND subject_type='user' AND subject_id=? "
        "AND resource_type=? AND resource_id=? AND permission=?",
        (tenant_id, user_id, resource_type, resource_id, permission),
    ).fetchone() is not None


def insert_usage(conn, *, request_id, memory_id, tenant_id, user_id, score,
                 application_id=None, agent_id=None, model_id=None) -> str:
    usage_id = str(uuid4())
    conn.execute(
        "INSERT INTO memory_usage (usage_id, request_id, memory_id, tenant_id, application_id, "
        "agent_id, model_id, user_id, retrieval_score, used_in_prompt, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
        (usage_id, request_id, memory_id, tenant_id, application_id, agent_id, model_id,
         user_id, score, utcnow_iso()),
    )
    return usage_id


def get_active_policy(conn, tenant_id, scope_type, memory_type):
    return conn.execute(
        "SELECT * FROM policy_version WHERE tenant_id=? AND scope_type=? AND memory_type=? AND active=1",
        (tenant_id, scope_type, memory_type),
    ).fetchone()


def insert_policy_version(conn, tenant_id, scope_type, memory_type, params, created_by, comment=None) -> str:
    previous = conn.execute(
        "SELECT MAX(version) AS v FROM policy_version WHERE tenant_id=? AND scope_type=? AND memory_type=?",
        (tenant_id, scope_type, memory_type),
    ).fetchone()["v"]
    version = (previous or 0) + 1
    policy_id = str(uuid4())
    conn.execute(
        "UPDATE policy_version SET active=0 WHERE tenant_id=? AND scope_type=? AND memory_type=? AND active=1",
        (tenant_id, scope_type, memory_type),
    )
    conn.execute(
        "INSERT INTO policy_version (policy_id, tenant_id, scope_type, memory_type, params, version, "
        "active, created_by, created_at, comment) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
        (policy_id, tenant_id, scope_type, memory_type, json.dumps(params, ensure_ascii=False),
         version, created_by, utcnow_iso(), comment),
    )
    return policy_id


def rollback_policy(conn, policy_id: str) -> None:
    target = conn.execute("SELECT * FROM policy_version WHERE policy_id=?", (policy_id,)).fetchone()
    if target is None:
        raise ValueError("policy not found")
    conn.execute(
        "UPDATE policy_version SET active=0 WHERE tenant_id=? AND scope_type=? AND memory_type=?",
        (target["tenant_id"], target["scope_type"], target["memory_type"]),
    )
    conn.execute("UPDATE policy_version SET active=1 WHERE policy_id=?", (policy_id,))


def insert_knowledge_package(conn, *, tenant_id, name, version, source, maintainer_id,
                             status, imported_by, details=None) -> str:
    package_id = str(uuid4())
    conn.execute(
        "INSERT INTO knowledge_package (package_id, tenant_id, name, version, source, maintainer_id, "
        "status, imported_by, imported_at, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (package_id, tenant_id, name, version, source, maintainer_id, status, imported_by,
         utcnow_iso(), json.dumps(details or {}, ensure_ascii=False)),
    )
    return package_id


def link_package_entry(conn, package_id: str, memory_id: str, entry_index: int) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO knowledge_package_entry (package_id, memory_id, entry_index) "
        "VALUES (?, ?, ?)",
        (package_id, memory_id, entry_index),
    )
