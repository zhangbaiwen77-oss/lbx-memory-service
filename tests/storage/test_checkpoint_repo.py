from memory_service.storage import checkpoint_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def test_checkpoint_upsert_and_expiry(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        checkpoint_repo.upsert_checkpoint(
            conn,
            tenant_id="local",
            task_id="task-1",
            user_id="local-user",
            goal="完成设计",
            completed_steps=["初稿"],
            todo_blockers=["评审"],
            key_state={"phase": "design"},
            expire_at="2030-01-01T00:00:00+00:00",
        )
        checkpoint_repo.upsert_checkpoint(
            conn,
            tenant_id="local",
            task_id="task-1",
            user_id="local-user",
            goal="完成设计并实现",
            completed_steps=["初稿", "评审"],
            todo_blockers=[],
            key_state={"phase": "build"},
            expire_at="2030-01-01T00:00:00+00:00",
        )
        row = checkpoint_repo.get_checkpoint(conn, "local", "local-user", "task-1")
        assert row["goal"] == "完成设计并实现"
        assert checkpoint_repo.delete_expired(conn, "2031-01-01T00:00:00+00:00") == 1
    db.close()
