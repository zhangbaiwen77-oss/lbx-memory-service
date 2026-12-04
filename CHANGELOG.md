# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-03

First public Phase 0 release.

### Added

- Event-driven memory distillation over an async queue and background worker.
- Seven memory types (preference / fact / rule / decision / progress /
  experience / resource) with fixed identity keys.
- User / project / org scopes; org knowledge is manual-import only.
- SQLite (WAL) storage with versions, tombstones, audit and FTS5 trigram index.
- REST and MCP (streamable HTTP) entry points with Bearer authentication.
- OpenClaw memory-bridge adapter and harness.
- Text retrieval baseline with ACL filtering, FTS shortlist and weighted
  text/source/evidence/recency scoring.
- Optional capture expansion (`MEMORY_DISTILL_TURN_EVIDENCE`), conversational
  experience activation, and `KNOWN_KEYS` reuse for cross-session dedup and
  revocation.
- Deterministic distillation evaluation harness with repeatable reports.

### Fixed

- Scope/type mismatches from the extractor are normalized instead of silently
  rejected.
- Conversation-derived experience can be stored as a candidate (or active by
  opt-in) instead of being rejected outright.
- Rules repeated across sessions merge via stable identity keys; revocation
  supersedes the old rule instead of leaving it active.
- Third-party requirements keep their subject instead of degrading to "该门店".
