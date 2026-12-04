import json
from uuid import uuid4

from memory_service.core.time import utcnow_iso


def append_audit(conn, tenant_id, memory_id, event_type, actor, reason=None, details=None):
    conn.execute(
        "INSERT INTO memory_audit (audit_id, tenant_id, memory_id, event_type, actor, reason, details, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            str(uuid4()),
            tenant_id,
            memory_id,
            event_type,
            actor,
            reason,
            json.dumps(details or {}, ensure_ascii=False),
            utcnow_iso(),
        ),
    )


def list_audit(conn, tenant_id, limit=100):
    return conn.execute(
        "SELECT * FROM memory_audit WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
        (tenant_id, limit),
    ).fetchall()
