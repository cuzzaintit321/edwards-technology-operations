# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Security
- Upgraded `fastapi` (`0.168.4`), `uvicorn` (`0.58.0`), and `python-multipart` (`0.0.37`), resolving all 26 reported CVEs across `starlette` and `python-multipart`.
- Added HTTP security headers middleware (`Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, conditional `Strict-Transport-Security`), plus `Cache-Control: no-store` and `X-Robots-Tag: noindex, nofollow` on sensitive routes.
- Hardened `/admin` authentication to reject placeholder passwords and throttle repeated failed login attempts (`429 Too Many Requests`).
- Added per-IP sliding-window rate limiting and bounded request payload size enforcement (`413`) on `POST /inquiry`.
- Hardened form input validation to reject control characters, whitespace-only values, and `mailto:` parameter-injection characters in email addresses.
- Added `.dockerignore` and hardened `docker-compose.yml` (`read_only: true`, `cap_drop: ALL`, `noexec,nosuid` `/tmp` tmpfs, `pids_limit`, `mem_limit`, optional `.env` file).

### Reliability & Ops
- Fixed SQLite connection lifecycle so connections always close explicitly, and enabled `WAL` journaling, `foreign_keys`, and `busy_timeout`.
- Replaced deprecated `@app.on_event("startup")` and legacy `TemplateResponse` signature with FastAPI `lifespan` management and modern Starlette `TemplateResponse(request, ...)`.
- Updated `/health` to probe SQLite (`SELECT 1 FROM inquiries LIMIT 1`) and return HTTP `503` if the database is unavailable.
- Added structured server-side logging (without PII or secrets) and global exception handlers that return safe responses without leaking stack traces.
- Added container `HEALTHCHECK` and explicit non-root file ownership in `Dockerfile`.

### Documentation, Accessibility & CI
- Added `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/ARCHITECTURE.md`, and `pyproject.toml`.
- Added keyboard `:focus-visible` styles, skip-to-content link, `/robots.txt`, and SVG favicon (`/static/favicon.svg`).
- Expanded automated test coverage to 29 regression, reliability, and security test cases and added `ruff`, `bandit`, `pip-audit`, and `docker compose config` checks to `.github/workflows/tests.yml`.
- Removed unused pre-launch template/CSS backup files and sanitized host-specific documentation references.

## [0.1.0] - 2026-12-14

### Added
- Initial public website, inquiry intake form with honeypot, SQLite inquiry persistence, read-only HTTP Basic `/admin` view, Dockerfile, Docker Compose configuration, business launch templates, and GitHub Actions regression test workflow.
