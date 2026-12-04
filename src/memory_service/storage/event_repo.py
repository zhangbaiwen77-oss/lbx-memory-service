import json
from uuid import uuid4

from memory_service.core.time import utcnow_iso


def insert_event(
    conn,
    *,
    tenant_id,
    event_type,
    source_event_id,
    user_id,
    payload,
    project_id=None,
    workspace_id=None,
    application_id=None,
    agent_id=None,
    model_id=None,
    status="pending",
    expires_at=None,
    occurred_at=None,
) -> str:
    existing = get_by_source_event(conn, source_event_id)
    if existing is not None:
        return existing["event_id"]
    event_id = str(uuid4())
    now = utcnow_iso()
    conn.execute(
        "INSERT INTO event_queue (event_id, tenant_id, event_type, source_event_id, user_id, "
        "project_id, workspace_id, application_id, agent_id, model_id, payload, status, attempts, "
        "created_at, updated_at, expires_at, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
        (
            event_id,
            tenant_id,
            event_type,
            source_event_id,
            user_id,
            project_id,
            workspace_id,
            application_id,
            agent_id,
            model_id,
            json.dumps(payload, ensure_ascii=False),
            status,
            now,
            now,
            expires_at,
            occurred_at,
        ),
    )
    return event_id


def get_by_source_event(conn, source_event_id: str):
    return conn.execute(
        "SELECT * FROM event_queue WHERE source_event_id=?", (source_event_id,)
    ).fetchone()


def get_event(conn, event_id: str):
    return conn.execute("SELECT * FROM event_queue WHERE event_id=?", (event_id,)).fetchone()


def claim_next(conn, now_iso: str, lease_cutoff_iso: str):
    row = conn.execute(
        "SELECT * FROM event_queue WHERE status='pending' "
        "AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY created_at LIMIT 1",
        (now_iso,),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM event_queue WHERE status='processing' AND locked_at <= ? "
            "ORDER BY created_at LIMIT 1",
            (lease_cutoff_iso,),
        ).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE event_queue SET status='processing', locked_at=?, updated_at=?, attempts=attempts+1 "
        "WHERE event_id=?",
        (now_iso, now_iso, row["event_id"]),
    )
    return get_event(conn, row["event_id"])


def mark_succeeded(conn, event_id: str) -> None:
    now = utcnow_iso()
    conn.execute(
        "UPDATE event_queue SET status='succeeded', locked_at=NULL, updated_at=?, last_error=NULL "
        "WHERE event_id=?",
        (now, event_id),
    )


def mark_rejected(conn, event_id: str, error: str) -> None:
    now = utcnow_iso()
    conn.execute(
        "UPDATE event_queue SET status='rejected', locked_at=NULL, updated_at=?, last_error=? "
        "WHERE event_id=?",
        (now, error, event_id),
    )


def mark_failed(conn, event_id: str, error: str) -> None:
    now = utcnow_iso()
    conn.execute(
        "UPDATE event_queue SET status='failed', locked_at=NULL, updated_at=?, last_error=? "
        "WHERE event_id=?",
        (now, error, event_id),
    )


def reschedule(conn, event_id: str, next_retry_at: str, error: str) -> None:
    conn.execute(
        "UPDATE event_queue SET status='pending', next_retry_at=?, locked_at=NULL, updated_at=?, "
        "last_error=? WHERE event_id=?",
        (next_retry_at, utcnow_iso(), error, event_id),
    )


def park_unconfigured(conn, event_id: str, next_retry_at: str, error: str) -> None:
    """Park a claimed event back to pending without consuming an attempt.

    Used when no extraction model is configured: the claim incremented
    `attempts`, so undo that and set a bounded retry time so the event is
    processed as soon as the LLM becomes available.
    """
    conn.execute(
        "UPDATE event_queue SET status='pending', next_retry_at=?, locked_at=NULL, "
        "updated_at=?, attempts=MAX(attempts-1, 0), last_error=? WHERE event_id=?",
        (next_retry_at, utcnow_iso(), error, event_id),
    )


def list_events(conn, tenant_id: str, status: str | None = None, limit: int = 100):
    if status:
        return conn.execute(
            "SELECT * FROM event_queue WHERE tenant_id=? AND status=? ORDER BY created_at DESC LIMIT ?",
            (tenant_id, status, limit),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM event_queue WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
        (tenant_id, limit),
    ).fetchall()


def purge_expired_payloads(conn, now_iso: str) -> int:
    cursor = conn.execute(
        "UPDATE event_queue SET payload='{}' WHERE expires_at IS NOT NULL AND expires_at < ? "
        "AND payload <> '{}'",
        (now_iso,),
    )
    return cursor.rowcount
