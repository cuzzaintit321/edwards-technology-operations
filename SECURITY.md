# Security Policy

## Supported Versions

Security fixes are applied to the active `main` branch.

| Version / Branch | Supported |
| ---------------- | --------- |
| `main`           | Yes       |

## Reporting a Vulnerability

Please report suspected security vulnerabilities **privately** rather than opening a public GitHub issue:

- **GitHub Security Advisories:** Submit a private vulnerability report via the repository's Security tab (`https://github.com/cuzzaintit321/edwards-technology-operations/security/advisories/new`).
- **Owner Contact:** Reach out via [jasonpauledwards.com](https://jasonpauledwards.com/) with details, reproduction steps, and potential impact.

Please allow reasonable time to investigate and remediate the issue before public disclosure.

## Built-In Application Controls

- **Fail-Closed Admin Authentication:** `/admin` uses HTTP Basic authentication with `secrets.compare_digest` and refuses access when `ADMIN_PASSWORD` is empty or matches common placeholders (including the `.env.example` placeholder).
- **Rate Limiting & Payload Caps:** In-memory per-IP sliding-window limiters throttle repeated `POST /inquiry` submissions and repeated failed `/admin` login attempts (`429 Too Many Requests` with `Retry-After`). `POST /inquiry` enforces a bounded payload limit (`MAX_INQUIRY_BODY_BYTES`, default `32768` bytes).
- **Input Validation & Escaping:** Form fields are normalized, checked for control characters, validated for length after trimming, matched against an allowlist for `service`, and strictly validated for `email` format (disallowing `mailto:` query/fragment delimiters). Jinja2 HTML autoescaping protects all template outputs.
- **Database Safety:** All SQLite queries use parameterized placeholders (`?`), `WAL` journaling, `busy_timeout`, and guaranteed connection closure.
- **Security Headers & Caching:** Responses include `Content-Security-Policy` (`script-src` omitted / `default-src 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, and `Cross-Origin-Opener-Policy`. `/admin` and `/inquiry` responses send `Cache-Control: no-store`, and `/admin` sets `X-Robots-Tag: noindex, nofollow`. `Strict-Transport-Security` is added when served over HTTPS.
- **Container Hardening:** The container runs as non-root user `agency` (`10001:10001`) with a read-only root filesystem, `cap_drop: ALL`, `no-new-privileges:true`, `/tmp` mounted `noexec,nosuid`, and localhost-only port binding (`127.0.0.1:8120:8000`).

## Operator Deployment Requirements

- **HTTPS Required for `/admin`:** HTTP Basic credentials are Base64-encoded on each request; never expose `/admin` over plaintext HTTP.
- **Network Restriction:** Place `/admin` behind a VPN, WireGuard/SSH tunnel, or identity-aware proxy before public deployment.
- **Reverse Proxy Controls:** Enforce TLS termination, edge rate limiting, and request-size limits at the reverse proxy (`Caddy`, `Nginx`, etc.).
- **Data Privacy & Backups:** Treat `/data/agency.db` as sensitive customer PII, establish retention/deletion policies, and test offsite encrypted backups regularly.
