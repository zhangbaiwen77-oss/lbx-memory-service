from memory_service.storage import event_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def test_event_enqueue_is_idempotent_by_source_event(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        first = event_repo.insert_event(
            conn,
            tenant_id="local",
            event_type="phase_completed",
            source_event_id="src-1",
            user_id="local-user",
            payload={"text": "设计完成"},
        )
        second = event_repo.insert_event(
            conn,
            tenant_id="local",
            event_type="phase_completed",
            source_event_id="src-1",
            user_id="local-user",
            payload={"text": "重复"},
        )
        assert first == second
        assert event_repo.get_by_source_event(conn, "src-1")["event_id"] == first
    db.close()


def test_claim_next_transitions_to_processing(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        event_id = event_repo.insert_event(
            conn,
            tenant_id="local",
            event_type="decision",
            source_event_id="src-2",
            user_id="local-user",
            payload={"text": "决定使用 SQLite"},
        )
        claimed = event_repo.claim_next(conn, "2026-12-02T00:00:00+00:00", "2026-12-01T23:00:00+00:00")
        assert claimed["event_id"] == event_id
        assert claimed["status"] == "processing"
        assert claimed["attempts"] == 1
    db.close()
