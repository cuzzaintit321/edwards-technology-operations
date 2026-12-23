# Architecture Overview

## System Components

Edwards Technology & Operations is a single-service FastAPI web application backed by local SQLite storage and packaged as a hardened Docker container.

```text
Visitor / Admin Browser
        │  HTTPS (via Reverse Proxy / VPN)
        ▼
  127.0.0.1:8120  ──▶  Container Port 8000 (Uvicorn ASGI + FastAPI)
                             ├── GET  /             -> app/templates/index.html + app/static/*
                             ├── POST /inquiry      -> bounded form parser + validator + rate limiter
                             ├── GET  /admin        -> HTTP Basic auth + fail limiter -> admin.html
                             ├── GET  /health       -> SQLite connectivity & schema probe
                             ├── GET  /robots.txt   -> crawler directives (Disallow: /admin)
                             └── GET  /favicon.ico  -> 307 -> /static/favicon.svg
                                       │
                                       ▼
                             /data/agency.db (SQLite WAL on persistent Docker volume)
```

## Application Layers (`app/main.py`)

1. **Lifespan & Database Initialization (`lifespan`, `init_db`)**
   - Creates `DB_PATH.parent` if missing, opens SQLite with `WAL` journaling (`PRAGMA journal_mode = WAL`), `PRAGMA synchronous = NORMAL`, `PRAGMA foreign_keys = ON`, and `PRAGMA busy_timeout = 5000`.
   - Creates the `inquiries` table and `idx_inquiries_created_at` index idempotently.
   - Emits startup warnings if `ADMIN_PASSWORD` is unset, uses a known placeholder, or is shorter than 12 characters.

2. **HTTP Security Middleware & Error Handlers**
   - Attaches `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, and conditional `Strict-Transport-Security` (when `https` scheme or `X-Forwarded-Proto: https` is detected).
   - Enforces `Cache-Control: no-store, no-cache, must-revalidate, private` on `/admin` and `/inquiry`, and `X-Robots-Tag: noindex, nofollow` on `/admin`.
   - Catches unhandled exceptions via `unhandled_exception_handler`, logging details server-side while returning generic HTTP `500` responses without stack traces.

3. **Rate Limiting & Input Validation**
   - `SlidingWindowLimiter` enforces per-IP limits on `POST /inquiry` (`RATE_LIMIT_INQUIRY_MAX` per `RATE_LIMIT_WINDOW_SECONDS`) and failed `/admin` Basic auth attempts (`RATE_LIMIT_ADMIN_FAIL_MAX`).
   - `_parse_bounded_form` verifies `Content-Length` and streams request bodies up to `MAX_INQUIRY_BODY_BYTES` (default 32 KiB) before parsing at most 20 form fields.
   - Validators reject ASCII control characters, enforce trimmed field lengths, restrict `service` to `ALLOWED_SERVICES`, and enforce strict `EMAIL_RE` validation to block `mailto:` query parameter injection.

4. **Templates & Static Assets**
   - `app/templates/index.html`: public marketing site, service overview, and contact form with honeypot field (`website`).
   - `app/templates/thanks.html`: inquiry confirmation page.
   - `app/templates/admin.html`: read-only inquiry table (`LIMIT 500`), protected by Jinja2 autoescaping and HTTP Basic auth.
   - `app/templates/error.html`: user-friendly error view for HTML browser requests.
   - `app/static/style.css`, `app/static/favicon.svg`, `app/static/images/*.webp`: static assets served via Starlette `StaticFiles`.

## Database Schema

```sql
CREATE TABLE IF NOT EXISTS inquiries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    company TEXT NOT NULL,
    service TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inquiries_created_at
    ON inquiries (created_at DESC);
```

Every request opens a short-lived transactional connection through `database()` (`_connect_db`) which commits on success, rolls back on error, and always closes the connection in `finally`.

## Container & Runtime Hardening

- **Image (`Dockerfile`):** `python:3.12-slim`, non-root user `agency` (`10001`), built-in `HEALTHCHECK` probing `/health`, `--proxy-headers --forwarded-allow-ips 127.0.0.1`.
- **Compose (`docker-compose.yml`):** binds strictly to `127.0.0.1:8120:8000`, mounts persistent volume `agency_data:/data`, runs with `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `/tmp` `tmpfs` (`noexec,nosuid`), `init: true`, `pids_limit: 128`, and `mem_limit: 256m`.

## Backup and Recovery

Because SQLite runs in WAL mode, create consistent hot backups using SQLite's `.backup` API rather than copying `.db` files directly while writes occur:

```bash
# Create a consistent backup from the running container volume
docker compose exec agency python -c \
  "import sqlite3; src=sqlite3.connect('/data/agency.db'); dst=sqlite3.connect('/tmp/agency-backup.db'); src.backup(dst); dst.close(); src.close()"
docker compose cp agency:/tmp/agency-backup.db ./agency-backup-$(date +%F).db
docker compose exec agency rm -f /tmp/agency-backup.db
```

The `/tmp` tmpfs is writable for temporary backup creation (`noexec,nosuid`). To restore from a backup file, stop the service first (`docker compose stop agency`), copy the verified backup to `/data/agency.db` (removing stale `-wal` and `-shm` files), verify ownership (`10001:10001`), and restart (`docker compose up -d`).
