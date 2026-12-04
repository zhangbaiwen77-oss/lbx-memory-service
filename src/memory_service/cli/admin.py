import json
from pathlib import Path

import typer

from memory_service.config import Settings
from memory_service.policies.matrix import validate_policy_params
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations

app = typer.Typer()
knowledge_app = typer.Typer()
app.add_typer(knowledge_app, name="knowledge")


def _service() -> MemoryService:
    settings = Settings()
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id, settings.project_id_list, settings.org_domain
        )
    return MemoryService(db, settings)


def _ctx(service: MemoryService) -> RequestContext:
    return RequestContext(
        tenant_id=service.settings.tenant_id,
        user_id=service.settings.user_id,
        role="admin",
    )


@knowledge_app.command("import")
def import_package(path: str):
    package = json.loads(Path(path).read_text(encoding="utf-8"))
    service = _service()
    result = service.import_package(_ctx(service), package)
    typer.echo(f"imported {len(result['memories'])} entries (package {result['package_id']})")


@knowledge_app.command("publish")
def publish(memory_id: str):
    service = _service()
    result = service.publish_knowledge(_ctx(service), memory_id)
    typer.echo(json.dumps(result, ensure_ascii=False))


@knowledge_app.command("revoke")
def revoke(memory_id: str):
    service = _service()
    result = service.revoke_knowledge(_ctx(service), memory_id)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("memory")
def memory_cmd(action: str, memory_id: str = ""):
    service = _service()
    ctx = _ctx(service)
    if action == "list":
        typer.echo(json.dumps(service.list_memories(ctx), ensure_ascii=False))
    elif action == "delete":
        typer.echo(json.dumps(service.admin_delete(ctx, memory_id), ensure_ascii=False))
    else:
        raise typer.BadParameter("action must be list or delete")


@app.command("policy")
def policy_cmd(action: str, scope_type: str = "", memory_type: str = "",
               policy_id: str = "", params: str = "{}"):
    service = _service()
    if action == "set":
        try:
            validated = validate_policy_params(json.loads(params))
        except (json.JSONDecodeError, ValueError) as exc:
            raise typer.BadParameter(f"invalid policy params: {exc}")
        with service.db.write() as conn:
            pid = admin_repo.insert_policy_version(
                conn, service.settings.tenant_id, scope_type, memory_type,
                validated, service.settings.user_id, "cli",
            )
        typer.echo(pid)
    elif action == "get":
        with service.db.read() as conn:
            row = admin_repo.get_active_policy(
                conn, service.settings.tenant_id, scope_type, memory_type
            )
        typer.echo(json.dumps(dict(row) if row else {}, ensure_ascii=False))
    elif action == "rollback":
        with service.db.write() as conn:
            admin_repo.rollback_policy(conn, policy_id)
        typer.echo("rolled back")
    else:
        raise typer.BadParameter("action must be set/get/rollback")


@app.command("stats")
def stats_cmd():
    service = _service()
    typer.echo(json.dumps(service.stats(_ctx(service)), ensure_ascii=False))


def main():
    app()
