import json

from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations


def test_seed_acl_and_permission(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(conn, "local", "local-user", ["proj-a"], "local-org")
        admin_repo.seed_acl(conn, "local", "local-user", ["proj-a"], "local-org")
        assert admin_repo.has_permission(conn, "local", "local-user", "project", "proj-a", "read")
        assert admin_repo.has_permission(conn, "local", "local-user", "org_domain", "local-org", "read")
        assert not admin_repo.has_permission(conn, "local", "local-user", "project", "proj-b", "read")
    db.close()


def test_policy_versions_and_rollback(tmp_path):
    db = Database(tmp_path / "m.db")
    apply_migrations(db)
    with db.write() as conn:
        p1 = admin_repo.insert_policy_version(
            conn, "local", "project", "rule", {"confidence_threshold": 0.6}, "tester", "v1"
        )
        p2 = admin_repo.insert_policy_version(
            conn, "local", "project", "rule", {"confidence_threshold": 0.8}, "tester", "v2"
        )
        active = admin_repo.get_active_policy(conn, "local", "project", "rule")
        assert json.loads(active["params"])["confidence_threshold"] == 0.8
        admin_repo.rollback_policy(conn, p1)
        active = admin_repo.get_active_policy(conn, "local", "project", "rule")
        assert json.loads(active["params"])["confidence_threshold"] == 0.6
        assert p2
    db.close()
