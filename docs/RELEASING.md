# Releasing / publishing

This repository is prepared for a clean public history: the current `main`
branch is a single initial commit (`v0.1.0`). The public remote can be created
after the first push.

## 1. Create the remote repository

### Option A: GitHub UI

1. New repository → name `lbx-memory-service`.
2. Choose **Public**.
3. Do **not** initialize with a README, license, or `.gitignore` (the local
   repository already has them; an initialized remote causes a merge conflict).
4. Copy the repository URL.

### Option B: GitHub CLI

```bash
gh auth login          # choose GitHub.com, HTTPS or SSH, browser login
gh repo create lbx-memory-service --public --source=. --remote=origin
git push -u origin main
git push origin v0.1.0
```

If the repository already exists, use `git remote add` instead:

```bash
# SSH
git remote add origin git@github.com:<account-or-org>/lbx-memory-service.git
# or HTTPS
git remote add origin https://github.com/<account-or-org>/lbx-memory-service.git

git push -u origin main
git push origin v0.1.0
```

## 2. Update the real URLs

After the remote exists, replace the placeholders:

- `README.md`: `<repo-url>` in the quick start.
- `pyproject.toml`: add

  ```toml
  [project.urls]
  Homepage = "https://github.com/<account-or-org>/lbx-memory-service"
  Repository = "https://github.com/<account-or-org>/lbx-memory-service"
  Issues = "https://github.com/<account-or-org>/lbx-memory-service/issues"
  ```

Then commit and push that metadata update.

## 3. First push checklist

- [ ] `uv run pytest`
- [ ] `uv run ruff check .`
- [ ] `uv build` and inspect the wheel
- [ ] `gitleaks detect --source . --redact` (or rely on the CI secret-scan job;
      run locally before the first push so a secret never reaches GitHub)
- [ ] `git status` is clean; `internal/`, `data/`, `.env`, `*.db`, `.venv`,
      `.worktrees` are not tracked
- [ ] `LICENSE`, `NOTICE`, `README.md`, `SECURITY.md` are present
- [ ] `v0.1.0` tag points at the initial commit

## 4. Repository settings after the first push

- Enable **Private vulnerability reporting** (Security → Advisories).
- Enable **Dependabot alerts** and **secret scanning** if available.
- Protect `main`: require pull requests and the CI check before merge.
- Configure the `gitleaks` workflow: public personal repositories are free; if
  the organization requires a license, replace the action with the gitleaks
  CLI or add `GITLEAKS_LICENSE`.
- Create the GitHub Release from the `v0.1.0` tag and paste the
  `CHANGELOG.md` section.

## 5. If `gh` is not authenticated

`gh auth login` is interactive and needs a browser or a personal access token.
You can also create the repository in the GitHub UI and add the remote
manually; no `gh` login is required for `git push` over SSH/HTTPS.

## 6. Note on history

The pre-reset history is intentionally not part of the public repository. The
local backup (if present) is kept under `internal/`, which is gitignored and
must not be published.
