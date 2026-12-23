![Edwards Technology & Operations](edwards-technology-cover.png)

# Edwards Technology & Operations

[![CI](https://github.com/cuzzaintit321/edwards-technology-operations/actions/workflows/tests.yml/badge.svg)](https://github.com/cuzzaintit321/edwards-technology-operations/actions/workflows/tests.yml)

A hardened FastAPI, Jinja2, SQLite, and Docker **starter** for a small-business technology and operations agency website and private inquiry intake dashboard. This repository provides software infrastructure and launch planning templates—**not** a registered legal entity or a finished operating business.

## Features

- Responsive public landing page with services, process, about, and accessible contact intake form
- Inquiry validation with honeypot field, control-character filtering, strict email checks, and bounded payload sizes
- Per-IP sliding-window rate limiting for inquiry submissions and failed admin login attempts
- Persistent SQLite inquiry records using WAL journaling and transactional connection cleanup
- Read-only private `/admin` inquiries dashboard (fail-closed HTTP Basic authentication, `Cache-Control: no-store`, `noindex`)
- Health check endpoint (`/health`) probing SQLite readiness and `/robots.txt` excluding `/admin`
- Security headers (`Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`)
- Hardened non-root Docker container (`read_only`, `cap_drop: ALL`, `no-new-privileges`) with no third-party tracking or payment collection

## Architecture & Endpoints

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for component layout, database schema, security boundaries, and backup procedures.

| Method & Path | Access | Purpose |
| ------------- | ------ | ------- |
| `GET /` | Public | Landing page and project inquiry form |
| `POST /inquiry` | Public (rate-limited) | Validate and store client inquiry |
| `GET /admin` | HTTP Basic Auth | Read-only view of up to 500 latest inquiries |
| `GET /health` | Public | Application + SQLite health probe (`200` / `503`) |
| `GET /robots.txt` | Public | Crawler policy disallowing `/admin` |
| `GET /favicon.ico` | Public | Redirects to `/static/favicon.svg` |

## Run with Docker

```bash
cp .env.example .env
# Edit .env: set BUSINESS_EMAIL and a unique 32+ character ADMIN_PASSWORD.
docker compose up -d --build
curl http://127.0.0.1:8120/health
```

Visit `http://localhost:8120/` on the host machine (Admin: `http://localhost:8120/admin`).

If deploying on a remote server and connecting from your desktop before configuring TLS, use an SSH tunnel:

```bash
ssh -L 8120:127.0.0.1:8120 <your-server>
```

## Local Development (Python)

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest httpx2 ruff bandit pip-audit
export DATABASE_PATH=./local-agency.db
export ADMIN_PASSWORD="change-this-to-a-long-local-test-secret"
uvicorn app.main:app --reload --port 8000
```

## Configuration

Copy `.env.example` to `.env` before deployment. Never commit `.env` or `.db` files.

| Variable | Default | Description |
| -------- | ------- | ----------- |
| `BUSINESS_NAME` | `Edwards Technology & Operations` | Brand name rendered in titles, header, and footer |
| `BUSINESS_EMAIL` | `hello@example.com` | Business contact email setting |
| `ADMIN_USERNAME` | `admin` | HTTP Basic username for `/admin` |
| `ADMIN_PASSWORD` | `""` (disabled) | HTTP Basic password for `/admin` (empty or placeholder values fail closed) |
| `DATABASE_PATH` | `/data/agency.db` | SQLite database file path |
| `LOG_LEVEL` | `INFO` | Application logging verbosity |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding window duration (seconds) |
| `RATE_LIMIT_INQUIRY_MAX` | `10` | Max `POST /inquiry` requests per IP per window |
| `RATE_LIMIT_ADMIN_FAIL_MAX` | `10` | Max failed `/admin` auth attempts per IP per window |
| `MAX_INQUIRY_BODY_BYTES` | `32768` | Maximum allowed `POST /inquiry` payload size (bytes) |

## Testing & Verification

```bash
ruff check app tests
bandit -r app
pip-audit -r requirements.txt
pytest -v tests
docker compose config --quiet
docker build -t local-ci-test .
```

## Deployment & Security Notes

- **Serve `/admin` over HTTPS only:** HTTP Basic authentication sends base64-encoded credentials on every request. Terminate TLS at a reverse proxy (`Caddy`, `Nginx`) and place `/admin` behind a VPN or identity-aware proxy before public exposure.
- **Reverse proxy hardening:** `docker-compose.yml` binds strictly to `127.0.0.1:8120`. Add edge rate limiting, request-size caps, and spam filtering at your public proxy; the built-in honeypot and per-worker rate limiter are baseline defenses.
- **Backups & privacy:** Treat inquiry records as confidential customer data, establish retention/deletion procedures, and run regular SQLite WAL-safe backups of the `agency_data` volume (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

## Project Documentation

- [Security Policy](SECURITY.md)
- [Architecture Overview](docs/ARCHITECTURE.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)
- Business planning templates: [Business Plan](business/BUSINESS_PLAN.md), [Launch Checklist](business/LAUNCH_CHECKLIST.md), [Proposal Template](business/PROPOSAL_TEMPLATE.md)

## Business Launch Checklist

- [ ] Decide brand name and check domain/trademark conflicts
- [ ] Confirm legal registration, local licensing, and tax requirements
- [ ] Obtain business insurance appropriate to the services you offer
- [ ] Get a dedicated business domain and email
- [ ] Establish client service agreement, scope of work, and privacy notice
- [ ] Set accurate service packages and proposal templates
- [ ] Test inquiry handling and set a routine for reviewing leads
- [ ] Obtain permission before displaying client logos/testimonials
- [ ] Find a first paying customer before expanding into a SaaS product

## License

Copyright (c) 2026 Jason Paul Edwards. All rights reserved. See [LICENSE](LICENSE).

## Commercial Licensing

Original proprietary material is reserved to Jason Paul Edwards. Commercial use, redistribution, resale, and white-label licensing require prior written authorization and agreed licensing fees, except where existing licenses, applicable law, or GitHub terms permit otherwise. Third-party materials retain their respective licenses.

For pricing and licensing inquiries, visit [jasonpauledwards.com](https://jasonpauledwards.com/). See [LICENSE](LICENSE) for applicable terms.
