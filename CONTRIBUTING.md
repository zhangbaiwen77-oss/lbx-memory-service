# Contributing

Thanks for considering a contribution. This is a Phase 0 project; small,
well-tested changes are easiest to review.

## Development setup

```bash
uv sync --extra dev
cp .env.example .env
# fill in test tokens and, only if you need real extraction, MEMORY_LLM_*
uv run pytest
uv run ruff check .
```

Tests use the fake LLM client by default and do not make network calls.

## Guidelines

- Keep the public API and database schema backward compatible within a minor
  version. Schema changes need a migration and a regression test.
- Add a focused test for every behavior change. Security-sensitive paths
  (auth, ACL, secret scanning, retrieval filtering) need an explicit negative
  test.
- Do not commit real conversations, customer names, internal schemas, company
  data, `.env` files, or database files. Use synthetic examples.
- Do not add a dependency without checking its license and updating
  `docs/limitations.md` if needed.
- Formatting: `ruff check` must pass. Keep lines readable; the project uses a
  100-column guideline.
- Commits should be scoped and explain the why. Open a PR against `main`.

## Pull requests

Include:

- what changed and why;
- how it was tested (`uv run pytest`, relevant commands);
- any migration or configuration change;
- security/privacy impact (LLM egress, new fields, new endpoints).

## License

By contributing, you agree that your contribution is licensed under the
Apache License 2.0, the same license as this project. No separate CLA is
required.

## Security

Please do not report vulnerabilities in public issues. See [SECURITY.md](SECURITY.md).
