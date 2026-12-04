# Third-party notices

This project is licensed under Apache-2.0. It depends on third-party packages
that retain their own licenses and copyright notices.

Direct runtime dependencies:

| Package | License |
|---|---|
| fastapi | MIT |
| uvicorn | BSD-3-Clause |
| pydantic / pydantic-settings | MIT |
| httpx | BSD-3-Clause |
| mcp (Python SDK) | MIT |
| typer | MIT |
| PyYAML | MIT |

Development dependencies include pytest, pytest-cov and ruff (MIT).

Transitive dependencies include, among others, `certifi` (MPL-2.0),
`cryptography` (Apache-2.0 OR BSD-3-Clause), `opentelemetry-api` (Apache-2.0)
and `Pygments` (BSD-2-Clause). These are compatible with distributing this
project under Apache-2.0; their own notice requirements still apply.

Generate the complete, version-pinned list with:

```bash
uv run --with pip-licenses pip-licenses --format=markdown
```

OpenClaw is a separate MIT-licensed project. This repository contains an
independent adapter; it does not redistribute OpenClaw.
