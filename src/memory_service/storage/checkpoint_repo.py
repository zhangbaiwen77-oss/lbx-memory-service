import json
from uuid import uuid4

from memory_service.core.time import utcnow_iso


def upsert_checkpoint(conn, *, tenant_id, task_id, user_id, goal, completed_steps,
                      todo_blockers, key_state, expire_at, project_id=None,
                      agent_id=None, model_id=None) -> str:
    existing = conn.execute(
        "SELECT checkpoint_id FROM session_checkpoint WHERE tenant_id=? AND user_id=? AND task_id=?",
        (tenant_id, user_id, task_id),
    ).fetchone()
    now = utcnow_iso()
    if existing:
        checkpoint_id = existing["checkpoint_id"]
        conn.execute(
            "UPDATE session_checkpoint SET goal=?, completed_steps=?, todo_blockers=?, key_state=?, "
            "expire_at=?, project_id=?, agent_id=?, model_id=?, updated_at=? WHERE checkpoint_id=?",
            (goal, json.dumps(completed_steps, ensure_ascii=False),
             json.dumps(todo_blockers, ensure_ascii=False),
             json.dumps(key_state, ensure_ascii=False), expire_at, project_id, agent_id, model_id,
             now, checkpoint_id),
        )
        return checkpoint_id
    checkpoint_id = str(uuid4())
    conn.execute(
        "INSERT INTO session_checkpoint (checkpoint_id, tenant_id, task_id, user_id, project_id, "
        "agent_id, model_id, goal, completed_steps, todo_blockers, key_state, expire_at, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (checkpoint_id, tenant_id, task_id, user_id, project_id, agent_id, model_id, goal,
         json.dumps(completed_steps, ensure_ascii=False),
         json.dumps(todo_blockers, ensure_ascii=False),
         json.dumps(key_state, ensure_ascii=False), expire_at, now, now),
    )
    return checkpoint_id


def get_checkpoint(conn, tenant_id, user_id, task_id):
    return conn.execute(
        "SELECT * FROM session_checkpoint WHERE tenant_id=? AND user_id=? AND task_id=? "
        "AND expire_at > ?",
        (tenant_id, user_id, task_id, utcnow_iso()),
    ).fetchone()


def delete_expired(conn, now_iso: str) -> int:
    cursor = conn.execute("DELETE FROM session_checkpoint WHERE expire_at <= ?", (now_iso,))
    return cursor.rowcount
