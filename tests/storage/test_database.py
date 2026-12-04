import pytest

from memory_service.storage.database import Database


def test_write_transaction_rolls_back(tmp_path):
    db = Database(tmp_path / "m.db")
    with db.write() as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        conn.execute("INSERT INTO t (v) VALUES ('a')")

    with pytest.raises(RuntimeError):
        with db.write() as conn:
            conn.execute("INSERT INTO t (v) VALUES ('b')")
            raise RuntimeError("boom")

    with db.read() as conn:
        rows = [r["v"] for r in conn.execute("SELECT v FROM t ORDER BY id")]
    assert rows == ["a"]
    db.close()


def test_wal_mode_enabled(tmp_path):
    db = Database(tmp_path / "m.db")
    with db.read() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
    db.close()
