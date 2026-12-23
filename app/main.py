"""Edwards Technology & Operations: public website and inquiry management."""

import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(value, minimum)


BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("DATABASE_PATH", "/data/agency.db"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
BUSINESS_EMAIL = os.getenv("BUSINESS_EMAIL", "hello@example.com")
BUSINESS_NAME = os.getenv("BUSINESS_NAME", "Edwards Technology & Operations")

RATE_LIMIT_WINDOW_SECONDS = _env_int("RATE_LIMIT_WINDOW_SECONDS", 60)
RATE_LIMIT_INQUIRY_MAX = _env_int("RATE_LIMIT_INQUIRY_MAX", 10)
RATE_LIMIT_ADMIN_FAIL_MAX = _env_int("RATE_LIMIT_ADMIN_FAIL_MAX", 10)
MAX_INQUIRY_BODY_BYTES = _env_int("MAX_INQUIRY_BODY_BYTES", 32768, minimum=1024)

ALLOWED_SERVICES = frozenset(
    {
        "Website Development",
        "Business Automation",
        "Linux & Cloud",
        "Operations Consulting",
        "Other",
    }
)
INSECURE_PASSWORD_PLACEHOLDERS = frozenset(
    {
        "",
        "replace_with_a_long_random_password",
        "changeme",
        "password",
        "admin",
        "secret",
    }
)
# Exclude query/fragment/quote characters so mailto links cannot carry extra parameters.
EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SINGLELINE_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

CSP_POLICY = (
    "default-src 'none'; "
    "style-src 'self'; "
    "img-src 'self'; "
    "font-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)


def _configure_logger() -> logging.Logger:
    log = logging.getLogger("eto.app")
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        log.addHandler(handler)
    log.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    log.propagate = False
    return log


logger = _configure_logger()


class SlidingWindowLimiter:
    """Thread-safe in-memory per-key sliding-window counter."""

    def __init__(self, max_events: int, window_seconds: int, max_keys: int = 2048) -> None:
        self.max_events = max_events
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune_key(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _prune_stale_buckets(self, cutoff: float) -> None:
        stale = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for k in stale:
            del self._buckets[k]
        if len(self._buckets) >= self.max_keys:
            oldest_key = min(self._buckets, key=lambda k: self._buckets[k][-1])
            del self._buckets[oldest_key]

    def allow_and_record(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    self._prune_stale_buckets(cutoff)
                bucket = deque()
                self._buckets[key] = bucket
            self._prune_key(bucket, cutoff)
            if len(bucket) >= self.max_events:
                retry_after = max(1, int(bucket[0] - cutoff) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def is_blocked(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return False, 0
            self._prune_key(bucket, cutoff)
            if not bucket:
                del self._buckets[key]
                return False, 0
            if len(bucket) >= self.max_events:
                retry_after = max(1, int(bucket[0] - cutoff) + 1)
                return True, retry_after
            return False, 0

    def record(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    self._prune_stale_buckets(cutoff)
                bucket = deque()
                self._buckets[key] = bucket
            self._prune_key(bucket, cutoff)
            bucket.append(now)

    def clear(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._buckets.clear()
            else:
                self._buckets.pop(key, None)


inquiry_limiter = SlidingWindowLimiter(RATE_LIMIT_INQUIRY_MAX, RATE_LIMIT_WINDOW_SECONDS)
admin_fail_limiter = SlidingWindowLimiter(RATE_LIMIT_ADMIN_FAIL_MAX, RATE_LIMIT_WINDOW_SECONDS)


def reset_rate_limiters() -> None:
    """Clear in-memory rate-limit counters (useful in test suites)."""
    inquiry_limiter.clear()
    admin_fail_limiter.clear()


def _is_admin_configured() -> bool:
    username = (ADMIN_USERNAME or "").strip()
    password = (ADMIN_PASSWORD or "").strip()
    return bool(username) and password.lower() not in INSECURE_PASSWORD_PLACEHOLDERS


def _connect_db(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=10.0)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 5000")
    return db


def init_db() -> None:
    """Initialize SQLite storage and WAL journaling."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = _connect_db(DB_PATH)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = NORMAL")
        db.execute(
            """CREATE TABLE IF NOT EXISTS inquiries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                company TEXT NOT NULL,
                service TEXT NOT NULL,
                message TEXT NOT NULL
            )"""
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_inquiries_created_at "
            "ON inquiries (created_at DESC)"
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def database():
    """Yield a transactional SQLite connection and always close it."""
    db = _connect_db(DB_PATH)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def check_db_health() -> None:
    """Verify SQLite connectivity and schema availability."""
    db = _connect_db(DB_PATH)
    try:
        db.execute("SELECT 1 FROM inquiries LIMIT 1").fetchone()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize database on startup and log lifecycle transitions."""
    init_db()
    if not _is_admin_configured():
        logger.warning(
            "event=startup_warning detail='ADMIN_PASSWORD is unset or placeholder; /admin disabled'"
        )
    elif len(ADMIN_PASSWORD) < 12:
        logger.warning(
            "event=startup_warning detail='ADMIN_PASSWORD is shorter than 12 characters'"
        )
    logger.info("event=startup status=ok db_path=%s", DB_PATH)
    try:
        yield
    finally:
        logger.info("event=shutdown status=ok")


security = HTTPBasic(auto_error=False)
app = FastAPI(title=BUSINESS_NAME, docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


def context(request: Request, **extra: object) -> dict[str, object]:
    """Build shared Jinja template context."""
    return {
        "request": request,
        "business_name": BUSINESS_NAME,
        "business_email": BUSINESS_EMAIL,
        **extra,
    }


def _client_ip(request: Request) -> str:
    return request.client.host if request.client and request.client.host else "unknown"


def _wants_html(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    return "text/html" in accept and "application/json" not in accept


def _apply_security_headers(request: Request, response) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), interest-cohort=()",
    )
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", CSP_POLICY)
    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    if request.url.scheme == "https" or forwarded_proto == "https":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    if request.url.path.startswith("/admin") or request.url.path == "/inquiry":
        response.headers.setdefault(
            "Cache-Control", "no-store, no-cache, must-revalidate, private"
        )
        response.headers.setdefault("Pragma", "no-cache")
    if request.url.path.startswith("/admin"):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    """Attach baseline HTTP security and caching headers to every response."""
    response = await call_next(request)
    _apply_security_headers(request, response)
    return response


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Return structured JSON or friendly HTML for HTTP errors while preserving auth headers."""
    if exc.status_code == status.HTTP_401_UNAUTHORIZED or not _wants_html(request):
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=exc.headers,
        )
    response = templates.TemplateResponse(
        request,
        "error.html",
        context(request, status_code=exc.status_code, message=str(exc.detail)),
        status_code=exc.status_code,
        headers=exc.headers,
    )
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Log unhandled errors server-side and return generic 500 without stack traces."""
    logger.exception("event=unhandled_error path=%s error=%s", request.url.path, type(exc).__name__)
    if _wants_html(request):
        return templates.TemplateResponse(
            request,
            "error.html",
            context(
                request,
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                message="An unexpected error occurred. Please try again later.",
            ),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    return JSONResponse(
        {"detail": "Internal server error"},
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def _clean_singleline(value: str, field_name: str, *, min_len: int, max_len: int) -> str:
    if SINGLELINE_CONTROL_RE.search(value):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} contains invalid control characters.",
        )
    cleaned = value.strip()
    if len(cleaned) < min_len or len(cleaned) > max_len:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} must be between {min_len} and {max_len} characters.",
        )
    return cleaned


def _clean_email(value: str) -> str:
    if SINGLELINE_CONTROL_RE.search(value):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please enter a valid email address.",
        )
    cleaned = value.strip().lower()
    if len(cleaned) > 150 or not EMAIL_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please enter a valid email address.",
        )
    local_part = cleaned.split("@", 1)[0]
    if local_part.startswith(".") or local_part.endswith(".") or ".." in local_part:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please enter a valid email address.",
        )
    return cleaned


def _clean_message(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    if CONTROL_CHAR_RE.search(normalized):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Message contains invalid control characters.",
        )
    cleaned = normalized.strip()
    if len(cleaned) < 10 or len(cleaned) > 2000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Message must be between 10 and 2000 characters.",
        )
    return cleaned


async def _parse_bounded_form(request: Request) -> dict[str, str]:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            ) from exc
        if declared_size < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            )
        if declared_size > MAX_INQUIRY_BODY_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Request payload is too large.",
            )

    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > MAX_INQUIRY_BODY_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Request payload is too large.",
            )
        if chunk:
            chunks.append(chunk)
    request._body = b"".join(chunks)

    form = await request.form(max_fields=20, max_part_size=MAX_INQUIRY_BODY_BYTES)
    parsed: dict[str, str] = {}
    for field_name in ("name", "email", "company", "service", "message", "website"):
        raw_value = form.get(field_name)
        if raw_value is None:
            parsed[field_name] = ""
        elif isinstance(raw_value, str):
            parsed[field_name] = raw_value
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid form field type for {field_name}.",
            )
    return parsed


@app.get("/health")
def health():
    """Verify application and SQLite database health."""
    try:
        check_db_health()
    except sqlite3.Error as exc:
        logger.error("event=healthcheck_failed error=%s", type(exc).__name__)
        return JSONResponse(
            {"status": "error", "detail": "database unavailable"},
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return {"status": "ok"}


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt():
    """Instruct search crawlers to index public pages and skip admin routes."""
    return "User-agent: *\nAllow: /\nDisallow: /admin\n"


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Redirect legacy favicon path to the SVG icon."""
    return RedirectResponse(
        url="/static/favicon.svg",
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )


@app.get("/", response_class=HTMLResponse)
def homepage(request: Request):
    """Render the public agency homepage."""
    return templates.TemplateResponse(request, "index.html", context(request))


@app.post("/inquiry", response_class=HTMLResponse)
async def inquiry(request: Request):
    """Validate, rate-limit, and store a client inquiry submission."""
    client_ip = _client_ip(request)
    allowed, retry_after = inquiry_limiter.allow_and_record(client_ip)
    if not allowed:
        logger.warning("event=inquiry_rate_limited ip=%s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many submissions. Please wait a minute and try again.",
            headers={"Retry-After": str(retry_after)},
        )

    fields = await _parse_bounded_form(request)

    # Honeypot field: silently accept bot submissions without writing to storage.
    if fields["website"].strip():
        logger.info("event=inquiry_honeypot_dropped ip=%s", client_ip)
        return templates.TemplateResponse(request, "thanks.html", context(request))

    name = _clean_singleline(fields["name"], "Name", min_len=2, max_len=100)
    email = _clean_email(fields["email"])
    company = _clean_singleline(fields["company"], "Company", min_len=0, max_len=120)
    service = _clean_singleline(
        fields["service"] or "Other", "Service", min_len=1, max_len=80
    )
    if service not in ALLOWED_SERVICES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid service.",
        )
    message = _clean_message(fields["message"])

    with database() as db:
        cursor = db.execute(
            "INSERT INTO inquiries (created_at, name, email, company, service, message) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (datetime.now(UTC).isoformat(), name, email, company, service, message),
        )
        inquiry_id = cursor.lastrowid
    logger.info("event=inquiry_created id=%s service=%s", inquiry_id, service)
    return templates.TemplateResponse(request, "thanks.html", context(request))


def authenticate(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(security)] = None,
) -> None:
    """Enforce fail-closed HTTP Basic authentication with failure rate limiting."""
    client_ip = _client_ip(request)
    blocked, retry_after = admin_fail_limiter.is_blocked(client_ip)
    if blocked:
        logger.warning("event=admin_rate_limited ip=%s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed authentication attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    if not _is_admin_configured() or credentials is None:
        if credentials is not None:
            admin_fail_limiter.record(client_ip)
            logger.warning("event=admin_auth_rejected_unconfigured ip=%s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="Agency Admin"'},
        )

    valid_user = secrets.compare_digest(
        credentials.username.encode("utf-8"), ADMIN_USERNAME.encode("utf-8")
    )
    valid_pass = secrets.compare_digest(
        credentials.password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")
    )
    if not (valid_user and valid_pass):
        admin_fail_limiter.record(client_ip)
        logger.warning("event=admin_auth_failed ip=%s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="Agency Admin"'},
        )

    admin_fail_limiter.clear(client_ip)


@app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(authenticate)])
def admin(request: Request):
    """Render read-only private inquiry dashboard."""
    with database() as db:
        items = db.execute(
            "SELECT id, created_at, name, email, company, service, message "
            "FROM inquiries ORDER BY id DESC LIMIT 500"
        ).fetchall()
    return templates.TemplateResponse(request, "admin.html", context(request, inquiries=items))
