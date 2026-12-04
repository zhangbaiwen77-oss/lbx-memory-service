from memory_service.storage import fts
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def test_fts_index_and_remove(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        if conn.execute(
            "SELECT value FROM schema_meta WHERE key='fts_tokenizer'"
        ).fetchone()["value"] == "none":
            return
        fts.index_memory(conn, "m1", "回答先给结论")
        hits = fts.search(conn, "先给结论", 5)
        assert hits and hits[0][0] == "m1"
        fts.remove_memory(conn, "m1")
        assert fts.search(conn, "先给结论", 5) == []
    db.close()
