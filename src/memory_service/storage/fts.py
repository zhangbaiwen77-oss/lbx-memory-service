import sqlite3

from memory_service.storage.database import Database


def detect_fts5(db: Database) -> bool:
    with db.read() as conn:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='fts_tokenizer'"
        ).fetchone()
    return bool(row and row["value"] == "trigram")


def _fts_enabled(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key='fts_tokenizer'"
    ).fetchone()
    return bool(row and row["value"] == "trigram")


def index_memory(conn: sqlite3.Connection, memory_id: str, content: str) -> None:
    if not _fts_enabled(conn):
        return
    conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
    conn.execute(
        "INSERT INTO memory_fts (memory_id, content) VALUES (?, ?)",
        (memory_id, content),
    )


def remove_memory(conn: sqlite3.Connection, memory_id: str) -> None:
    if not _fts_enabled(conn):
        return
    conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))


def search(conn: sqlite3.Connection, query: str, limit: int) -> list[tuple[str, float]]:
    if not _fts_enabled(conn):
        return []
    escaped = '"' + query.replace('"', '""') + '"'
    rows = conn.execute(
        "SELECT memory_id, bm25(memory_fts) AS rank FROM memory_fts "
        "WHERE memory_fts MATCH ? ORDER BY rank LIMIT ?",
        (escaped, limit),
    ).fetchall()
    return [(row["memory_id"], float(row["rank"])) for row in rows]
