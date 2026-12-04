from memory_service.storage import audit_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def test_append_audit(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        audit_repo.append_audit(
            conn, "local", "m1", "created", "system", "auto_extract", {"version": 1}
        )
    with db.read() as conn:
        rows = audit_repo.list_audit(conn, "local", limit=10)
    assert rows[0]["event_type"] == "created"
    assert rows[0]["details"] == '{"version": 1}'
    db.close()
