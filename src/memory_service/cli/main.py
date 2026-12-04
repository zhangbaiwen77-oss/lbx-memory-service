import typer
import uvicorn

from memory_service.api.app import create_app
from memory_service.config import Settings
from memory_service.service import MemoryService
from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations
from memory_service.worker import Worker

app = typer.Typer()


@app.command()
def serve(host: str | None = None, port: int | None = None):
    settings = Settings()
    uvicorn.run(create_app(settings), host=host or settings.host, port=port or settings.port)


@app.command()
def worker():
    settings = Settings()
    if not settings.llm_configured:
        typer.secho(
            "No extraction model configured (MEMORY_LLM_*); extraction worker will not "
            "start and distill events would stay pending. Set MEMORY_LLM_MODE=fake or "
            "MEMORY_LLM_BASE_URL / MEMORY_LLM_API_KEY / MEMORY_LLM_MODEL.",
            err=True,
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=1)
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id, settings.project_id_list, settings.org_domain
        )
    service = MemoryService(db, settings)
    worker_thread = Worker(service, settings)
    worker_thread.start()
    try:
        worker_thread.join()
    except KeyboardInterrupt:
        worker_thread.stop()


def main():
    app()
