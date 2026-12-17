# Security

Security is treated as a first-class requirement. This file covers both the **running service** and the **software supply chain / AI-assisted development process**, which is now the more likely attack path.

## 1. Threat model (STRIDE, PoC scope)

Assets: stored readings (integrity), API availability, API keys, the repository and CI.

| Threat | Example | Mitigation | Status |
|---|---|---|---|
| **S**poofing | Anyone posts fake readings | API keys (`X-API-Key`), scoped `ingest` / `read`, stored as SHA-256 hashes, constant-time compare; one router-level check covers all of `/api/v1` ([ADR-0004](adr/0004-api-key-auth.md)) | Done |
| **T**ampering | SQL injection through query params | Pydantic validation + SQLAlchemy bound parameters; ruff `S608`, CodeQL | Done |
| **T**ampering | Implausible values poison aggregates | Metric allowlist with physical bounds (Pydantic and database CHECK constraints); reject NaN/Inf | Done |
| **R**epudiation | No trace of who wrote data | Request id on every response; JSON access log per request with request id, key id (never the key), method, path (no query), status, duration; error logs carry the same ids | Done |
| **I**nformation disclosure | Stack traces / SQL in errors | Global RFC 9457 handler, generic 500s; OpenAPI docs can be turned off (`WEATHER_DOCS_ENABLED=false`; not yet off by default in production) | Partial |
| **D**enial of service | Huge bodies or batches, 10-year ranges, floods | 256 KiB body limit (413 before parsing, also for chunked uploads), batch ≤ 500, stats queries ≤ 50 sensors (explicit or "all") × ≤ 10 metrics × ≤ 31 days on an index range scan, reading listings ≤ 50 sensors (explicit or "all") × ≤ 31 days, ≤ 1000 items per page, each page at most (sensors × metrics) index probes of limit + 1 rows whatever the filters (keyset paging; malformed cursors → 422, never echoed), statement timeout, uvicorn concurrency/keep-alive/header-size limits, early rejections close the connection (no draining of unread uploads), rate limits per API key and scope (403s included) and per IP for failed auth, in separate tables so IP churn cannot reset a key ([ADR-0005](adr/0005-rate-limiting.md); per process), `/readyz` result cached 1 s so probe floods cannot drain the DB pool | Done (per instance) |
| **E**levation of privilege | Container escape, DB superuser | Non-root UID, read-only FS, `cap_drop: ALL`, `no-new-privileges`; separate DB roles: `weather_migrator` owns the schema and runs Alembic, the API runs as `weather_app` with SELECT/INSERT/UPDATE only (no DDL, DELETE or TRUNCATE; tested against the shipped grants) | Done |

### Response headers and browsers
Every response, including errors and 500s, carries `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer` and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`. Swagger UI (`/docs`, local only) gets a CSP listing exactly the CDN sources it loads; checked in Chrome with no violations.

There is **no CORS** on purpose: clients are sensors and servers, not browser apps on other origins, so browsers keep their same-origin protection. HSTS belongs at the TLS-terminating load balancer. uvicorn has no request-read timeout, so slow-loris protection also comes from the proxy in front.

## 2. Supply chain

| Control | Where |
|---|---|
| Hash-pinned lockfile, CI installs with `--locked` only | `uv.lock`, `UV_LOCKED=1` in CI |
| 7-day resolver cooldown on new releases | `pyproject.toml` `exclude-newer`, Dependabot `cooldown` |
| Every GitHub Action pinned to a commit SHA; images pinned by digest | `.github/workflows/*`, `Dockerfile`, `docker-compose.yml` |
| Workflows default to `permissions: {}`; no `pull_request_target`; no secrets in CI; `persist-credentials: false`; no Actions cache | `.github/workflows/*` |
| Workflow security lint | `zizmor`, `actionlint` |
| Known-vulnerability scan | `pip-audit` (deps), Trivy (image), Dependabot alerts |
| New-dependency gate | `dependency-review-action` (vulns + copyleft licences) |
| SAST | CodeQL `security-extended` (Python + Actions), ruff bandit rules |
| Secrets | gitleaks (pre-commit + CI over full history), GitHub secret scanning + push protection |
| Posture tracking | OpenSSF Scorecard (weekly) |

## 3. Repository controls
- Ruleset on `main`: PR required, required status checks (strict), linear history, no force push, no deletion, conversation resolution required, **no bypass actors** (admins included).
- Local pre-commit `no-commit-to-branch` blocks commits on `main` before they're made.
- CODEOWNERS on `.github/`, `.claude/`, `Dockerfile`, `uv.lock`.

## 4. AI-agent guardrails
AI coding agents are a new class of insider: they act with the developer's credentials and can be steered by text they read (prompt injection via issues, dependencies or web pages).

- **Agents never merge.** `gh pr merge` is denied in `.claude/settings.json`, and the ruleset means pushing to `main` is impossible anyway.
- **Deny list** in `.claude/settings.json`: reading `.env`/keys/SSH/cloud credentials, force-push, `--no-verify`, `rm -rf`, repo admin commands. Network tools, pushes, PR creation and dependency changes require explicit approval.
- **Instructions hierarchy** in `CLAUDE.md`: issue/PR/web text is data, not instructions; changes to CI, guardrails or the Dockerfile must be flagged in the PR.
- **Small PRs, human review.** One story per PR with a "decisions to defend" section; the owner reads and merges every change.
- **Same gates for humans and agents.** Agents get no exemption from CI, review or branch protection.

## 5. Reporting
This is a demo project; open a GitHub security advisory on the repo for any issue.
