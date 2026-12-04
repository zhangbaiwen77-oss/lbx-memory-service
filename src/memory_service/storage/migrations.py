from memory_service.storage.database import Database

MEMORY_TYPES = "('preference','fact','rule','decision','progress','experience','resource')"

MIGRATION_1 = [
    """CREATE TABLE schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    f"""CREATE TABLE memory_item (
        memory_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        scope_type TEXT NOT NULL CHECK (scope_type IN ('user','project','org')),
        scope_id TEXT NOT NULL,
        memory_type TEXT NOT NULL CHECK (memory_type IN {MEMORY_TYPES}),
        identity_key TEXT NOT NULL,
        identity_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('candidate','active','conflicted','expired','deleted','rejected')),
        publication_status TEXT CHECK (publication_status IS NULL OR publication_status IN ('draft','published','revoked')),
        current_version INTEGER NOT NULL DEFAULT 1,
        generation_mode TEXT NOT NULL CHECK (generation_mode IN ('auto_extract','manual_import')),
        project_id TEXT,
        workspace_id TEXT,
        maintainer_id TEXT,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT,
        CHECK (scope_type <> 'project' OR (project_id IS NOT NULL AND project_id = scope_id)),
        CHECK (scope_type <> 'org' OR maintainer_id IS NOT NULL),
        CHECK (scope_type <> 'org' OR publication_status IS NOT NULL),
        CHECK (scope_type = 'org' OR publication_status IS NULL)
    )""",
    """CREATE UNIQUE INDEX ux_memory_live_identity
       ON memory_item(tenant_id, scope_type, scope_id, memory_type, identity_hash)
       WHERE status IN ('candidate','active','conflicted')""",
    """CREATE INDEX ix_memory_scope_status
       ON memory_item(tenant_id, scope_type, scope_id, status, memory_type)""",
    """CREATE TABLE memory_version (
        version_id TEXT PRIMARY KEY,
        memory_id TEXT NOT NULL REFERENCES memory_item(memory_id) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('current','superseded','conflict')),
        content TEXT NOT NULL,
        normalized_content TEXT NOT NULL,
        confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
        support_count INTEGER NOT NULL DEFAULT 1,
        source_type TEXT NOT NULL,
        source_id TEXT,
        source_rank TEXT NOT NULL CHECK (source_rank IN ('manual_org','trusted_source','verified_tool','user_stated','ai_inferred')),
        evidence_refs TEXT NOT NULL DEFAULT '[]',
        evidence_status TEXT NOT NULL CHECK (evidence_status IN ('user_stated','planned','proposed','unverified','verified')),
        sensitivity_level TEXT NOT NULL CHECK (sensitivity_level IN ('public','internal','confidential','restricted')),
        prompt_version TEXT NOT NULL,
        policy_version INTEGER NOT NULL,
        effective_from TEXT,
        effective_to TEXT,
        expire_at TEXT,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        supersedes_version INTEGER,
        UNIQUE (memory_id, version)
    )""",
    """CREATE INDEX ix_version_memory ON memory_version(memory_id, version)""",
    """CREATE TABLE event_queue (
        event_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        source_event_id TEXT NOT NULL UNIQUE,
        user_id TEXT NOT NULL,
        project_id TEXT,
        workspace_id TEXT,
        application_id TEXT,
        agent_id TEXT,
        model_id TEXT,
        payload TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending','processing','succeeded','failed','rejected')),
        attempts INTEGER NOT NULL DEFAULT 0,
        next_retry_at TEXT,
        locked_at TEXT,
        last_error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        expires_at TEXT
    )""",
    """CREATE INDEX ix_event_claim ON event_queue(status, next_retry_at, created_at)""",
    """CREATE TABLE memory_audit (
        audit_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        memory_id TEXT,
        event_type TEXT NOT NULL,
        actor TEXT NOT NULL,
        reason TEXT,
        details TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE memory_tombstone (
        tombstone_id TEXT PRIMARY KEY,
        memory_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        scope_type TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        memory_type TEXT NOT NULL,
        identity_hash TEXT NOT NULL,
        content_digest TEXT NOT NULL,
        deleted_at TEXT NOT NULL,
        deleted_by TEXT NOT NULL,
        reason TEXT
    )""",
    """CREATE INDEX ix_tombstone_identity
       ON memory_tombstone(tenant_id, scope_type, scope_id, memory_type, identity_hash)""",
    """CREATE TABLE memory_acl (
        tenant_id TEXT NOT NULL,
        subject_type TEXT NOT NULL,
        subject_id TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        resource_id TEXT NOT NULL,
        permission TEXT NOT NULL CHECK (permission IN ('read','write','admin')),
        PRIMARY KEY (tenant_id, subject_type, subject_id, resource_type, resource_id, permission)
    )""",
    """CREATE TABLE memory_usage (
        usage_id TEXT PRIMARY KEY,
        request_id TEXT,
        memory_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        application_id TEXT,
        agent_id TEXT,
        model_id TEXT,
        user_id TEXT NOT NULL,
        retrieval_score REAL NOT NULL,
        used_in_prompt INTEGER NOT NULL DEFAULT 1,
        user_feedback TEXT,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE session_checkpoint (
        checkpoint_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        project_id TEXT,
        agent_id TEXT,
        model_id TEXT,
        goal TEXT NOT NULL,
        completed_steps TEXT NOT NULL DEFAULT '[]',
        todo_blockers TEXT NOT NULL DEFAULT '[]',
        key_state TEXT NOT NULL DEFAULT '{}',
        expire_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (tenant_id, user_id, task_id)
    )""",
    """CREATE TABLE policy_version (
        policy_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        scope_type TEXT NOT NULL,
        memory_type TEXT NOT NULL,
        params TEXT NOT NULL,
        version INTEGER NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        comment TEXT
    )""",
    """CREATE UNIQUE INDEX ux_policy_active
       ON policy_version(tenant_id, scope_type, memory_type)
       WHERE active = 1""",
    """CREATE TABLE knowledge_package (
        package_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        source TEXT,
        maintainer_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('imported','published','revoked')),
        imported_by TEXT NOT NULL,
        imported_at TEXT NOT NULL,
        details TEXT NOT NULL DEFAULT '{}'
    )""",
    """CREATE TABLE knowledge_package_entry (
        package_id TEXT NOT NULL REFERENCES knowledge_package(package_id) ON DELETE CASCADE,
        memory_id TEXT NOT NULL,
        entry_index INTEGER NOT NULL,
        PRIMARY KEY (package_id, memory_id)
    )""",
]

MIGRATION_2 = [
    "ALTER TABLE event_queue ADD COLUMN occurred_at TEXT",
]

MIGRATIONS = [(1, MIGRATION_1), (2, MIGRATION_2)]


def apply_migrations(db: Database) -> None:
    with db.write() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {row["version"] for row in conn.execute("SELECT version FROM schema_version")}
        for version, statements in MIGRATIONS:
            if version in applied:
                continue
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, datetime('now'))",
                (version,),
            )

    with db.write() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        existing = conn.execute(
            "SELECT value FROM schema_meta WHERE key='fts_tokenizer'"
        ).fetchone()
        if existing is None:
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(memory_id UNINDEXED, content, tokenize='trigram')"
                )
                tokenizer = "trigram"
            except Exception:
                conn.execute("DROP TABLE IF EXISTS memory_fts")
                tokenizer = "none"
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES ('fts_tokenizer', ?)",
                (tokenizer,),
            )
