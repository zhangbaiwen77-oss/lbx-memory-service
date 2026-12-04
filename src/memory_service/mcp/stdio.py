from memory_service.config import Settings
from memory_service.mcp.server import create_mcp_server
from memory_service.service import MemoryService
from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations
from memory_service.worker import Worker


def main() -> None:
    settings = Settings()
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id, settings.project_id_list, settings.org_domain
        )
    service = MemoryService(db, settings)
    worker = Worker(service, settings)
    worker.start()
    try:
        create_mcp_server(service, settings, role="runtime").run(transport="stdio")
    finally:
        worker.stop()
        worker.join(timeout=5)


if __name__ == "__main__":
    main()
