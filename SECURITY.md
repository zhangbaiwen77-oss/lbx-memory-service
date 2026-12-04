# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x (Phase 0) | Yes, best effort |

## Reporting a vulnerability

Please do **not** open a public issue for a security problem. Use GitHub's
private **Security → Report a vulnerability** flow (Security Advisories) on the
public repository. If advisories are not enabled yet, contact the maintainers
through the repository's private contact channel before disclosing publicly.

Include:

- affected version / commit;
- a minimal reproduction;
- impact and any known preconditions;
- whether the issue involves credentials, cross-tenant data, or the LLM egress
  path.

We aim to acknowledge within 5 business days and to publish a coordinated fix
and advisory when appropriate.

## Threat model (Phase 0)

This project is a **single-user local pilot** unless you add your own identity
and multi-tenant controls.

- **Trust boundary**: the process and the local user. The runtime Bearer token
  maps to one configured user; it is not a per-user credential system.
- **Network**: the service binds `127.0.0.1` by default. HTTP MCP requires a
  Bearer token; stdio MCP is unauthenticated and must only be used inside the
  same-user local process boundary.
- **LLM egress**: event text is sent to the configured OpenAI-compatible
  endpoint for distillation. The serialized payload is pre-scanned for
  hard-blocked secrets, but sensitive business content can still leave the
  machine. Do not configure an endpoint you do not trust.
- **Data at rest**: the SQLite database contains conversation-derived memories.
  Protect the database, WAL/SHM files, and backups with filesystem permissions
  and encryption appropriate to your environment.
- **Prompt injection**: input text is treated as data in the extraction prompt,
  but LLM output is still untrusted. Candidates pass deterministic gates
  (type/scope, sensitivity, evidence quote, policy, identity) before storage.
- **Resource limits**: payload size, content length, recall top-k and token
  budget are bounded. There is no built-in per-client rate limiter; add one at
  the reverse proxy if the service is exposed beyond localhost.

## Secure deployment checklist

- Keep `MEMORY_HOST=127.0.0.1` unless you put the service behind an authenticated
  reverse proxy with TLS.
- Generate independent `MEMORY_RUNTIME_TOKEN` and `MEMORY_ADMIN_TOKEN`; never
  reuse the admin token for runtime clients.
- Do not commit `.env`, `data/`, `*.db`, or benchmark outputs that contain real
  conversations.
- Restrict the SQLite file and backups to the service account.
- Rotate tokens if they have ever appeared in logs, screenshots, or chat.
- Use a dedicated LLM credential for the memory service so extraction traffic
  can be audited and rate-limited separately from the main agent.
