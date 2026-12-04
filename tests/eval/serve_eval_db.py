"""Serve a persisted eval SQLite DB with the memory admin page.

Usage:
    uv run python tests/eval/serve_eval_db.py --db docs/eval-dbs/C3-auto.db
    # open http://127.0.0.1:18738/admin, token: eval-admin
"""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from memory_service.api.app import create_app
from memory_service.config import Settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, help="SQLite DB produced by --keep-db")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18738)
    args = parser.parse_args()

    db_path = Path(args.db).expanduser().resolve()
    if not db_path.exists():
        print(f"database not found: {db_path}")
        return 2

    settings = Settings(
        _env_file=None,
        db_path=db_path,
        runtime_token="eval-runtime",
        admin_token="eval-admin",
        tenant_id="local",
        user_id="local-user",
        project_ids="local-project",
        org_domain="local-org",
        llm_mode="fake",
    )
    app = create_app(settings, start_worker=False)
    print(f"eval admin: http://{args.host}:{args.port}/admin")
    print("admin token: eval-admin")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
