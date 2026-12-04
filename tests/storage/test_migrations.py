from memory_service.storage.database import Database
from memory_service.storage.migrations import MIGRATION_1, apply_migrations


def test_migrations_are_idempotent(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    apply_migrations(db)
    with db.read() as conn:
        versions = [r["version"] for r in conn.execute("SELECT version FROM schema_version")]
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        fts = conn.execute(
            "SELECT value FROM schema_meta WHERE key='fts_tokenizer'"
        ).fetchone()["value"]
    assert versions == [1, 2]
    assert {"memory_item", "memory_version", "event_queue", "memory_audit"} <= tables
    assert fts in {"trigram", "none"}
    db.close()


def test_v1_database_upgrades_to_v2(tmp_path):
    """I10.7: an existing v1 database (pre-occurred_at) upgrades in place."""
    db = Database(tmp_path / "m.db")
    # Build a v1 schema by hand: MIGRATION_1 only, schema_version=1, and one
    # v1-era event row that predates the occurred_at column.
    with db.write() as conn:
        conn.execute(
            "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for statement in MIGRATION_1:
            conn.execute(statement)
        conn.execute("INSERT INTO schema_version VALUES (1, datetime('now'))")
        conn.execute(
            "INSERT INTO event_queue (event_id, tenant_id, event_type, source_event_id, user_id, "
            "payload, status, attempts, created_at, updated_at) "
            "VALUES ('evt-v1', 'local', 'explicit_remember', 'src-v1', 'local-user', "
            "'{\"text\": \"旧事件\"}', 'pending', 0, '2026-01-01T00:00:00+00:00', "
            "'2026-01-01T00:00:00+00:00')"
        )
    apply_migrations(db)

    with db.read() as conn:
        versions = [r["version"] for r in conn.execute("SELECT version FROM schema_version")]
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(event_queue)")}
        legacy = conn.execute("SELECT occurred_at FROM event_queue WHERE event_id='evt-v1'").fetchone()
        tokenizer = conn.execute(
            "SELECT value FROM schema_meta WHERE key='fts_tokenizer'"
        ).fetchone()["value"]
    assert versions == [1, 2]
    assert "occurred_at" in columns
    assert legacy["occurred_at"] is None
    # FTS bootstrap also ran for the upgraded database.
    assert tokenizer in {"trigram", "none"}

    # A migrated database stays idempotent and accepts v2-era writes.
    apply_migrations(db)
    from memory_service.storage import event_repo

    with db.write() as conn:
        event_repo.insert_event(
            conn, tenant_id="local", event_type="explicit_remember",
            source_event_id="src-v2", user_id="local-user",
            payload={"text": "新事件"}, occurred_at="2026-12-02T09:00:00+00:00",
        )
    with db.read() as conn:
        migrated = conn.execute(
            "SELECT occurred_at FROM event_queue WHERE source_event_id='src-v2'"
        ).fetchone()
    assert migrated["occurred_at"] == "2026-12-02T09:00:00+00:00"
    db.close()
