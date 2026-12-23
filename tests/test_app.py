"""Regression, reliability, and security tests for Edwards Technology & Operations."""

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture(autouse=True)
def isolated_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate database path, auth config, and rate limiters for each test."""
    db_path = tmp_path / "leads.db"
    monkeypatch.setattr(main, "DB_PATH", db_path)
    monkeypatch.setattr(main, "ADMIN_USERNAME", "admin")
    monkeypatch.setattr(main, "ADMIN_PASSWORD", "")
    monkeypatch.setattr(main, "MAX_INQUIRY_BODY_BYTES", 32768)
    main.reset_rate_limiters()
    main.init_db()
    yield db_path
    main.reset_rate_limiters()


def _valid_inquiry(**overrides: str) -> dict[str, str]:
    payload = {
        "name": "Test Customer",
        "email": "Test.User+ops@Example.com",
        "company": "Example Operations LLC",
        "service": "Business Automation",
        "message": "Please automate our weekly reporting and client intake.",
    }
    payload.update(overrides)
    return payload


def test_homepage_assets_and_security_headers():
    with TestClient(main.app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "Less busywork" in response.text
        assert 'href="#main-content"' in response.text
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "script-src" not in response.headers["content-security-policy"]
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "strict-transport-security" not in response.headers

        https_response = client.get("/", headers={"X-Forwarded-Proto": "https"})
        assert https_response.status_code == 200
        assert "max-age=31536000" in https_response.headers["strict-transport-security"]

        assert client.get("/static/style.css").status_code == 200
        assert client.get("/static/favicon.svg").status_code == 200

        robots = client.get("/robots.txt")
        assert robots.status_code == 200
        assert "Disallow: /admin" in robots.text

        favicon = client.get("/favicon.ico", follow_redirects=False)
        assert favicon.status_code == 307
        assert favicon.headers["location"] == "/static/favicon.svg"


def test_health_and_wal_mode(isolated_app: Path, monkeypatch: pytest.MonkeyPatch):
    with main.database() as db:
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"

    with TestClient(main.app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        # Point DB_PATH to an uninitialized SQLite file without the inquiries table.
        empty_db = isolated_app.parent / "empty.db"
        sqlite3.connect(empty_db).close()
        monkeypatch.setattr(main, "DB_PATH", empty_db)
        broken = client.get("/health")
        assert broken.status_code == 503
        assert broken.json()["status"] == "error"


def test_inquiry_submission_normalization_and_honeypot():
    with TestClient(main.app) as client:
        resp = client.post(
            "/inquiry",
            data=_valid_inquiry(
                name="  Jane Doe  ",
                company="  Acme Co  ",
                message="  Line one\r\nLine two with details.  ",
            ),
        )
        assert resp.status_code == 200
        assert "Thanks for" in resp.text
        assert "no-store" in resp.headers["cache-control"]

        # Honeypot filled -> returns 200 confirmation without saving spam.
        bot_resp = client.post(
            "/inquiry",
            data=_valid_inquiry(website="https://spam.example.invalid"),
        )
        assert bot_resp.status_code == 200

    with main.database() as db:
        rows = db.execute("SELECT name, email, company, service, message FROM inquiries").fetchall()
        assert len(rows) == 1
        assert rows[0]["name"] == "Jane Doe"
        assert rows[0]["email"] == "test.user+ops@example.com"
        assert rows[0]["company"] == "Acme Co"
        assert rows[0]["message"] == "Line one\nLine two with details."


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "   "},
        {"name": "A"},
        {"name": "Bad\nName"},
        {"name": "Null\x00Byte"},
        {"email": "not-an-email"},
        {"email": "local@nodot"},
        {"email": "victim@example.com?subject=phish&body=evil"},
        {"email": ".leadingdot@example.com"},
        {"email": "double..dot@example.com"},
        {"service": "Arbitrary Unlisted Service"},
        {"message": "          "},
        {"message": "Too short"},
        {"message": "Bad\x00control chars inside message"},
    ],
)
def test_inquiry_rejects_invalid_inputs(overrides: dict[str, str]):
    with TestClient(main.app) as client:
        resp = client.post("/inquiry", data=_valid_inquiry(**overrides))
        assert resp.status_code == 422

    with main.database() as db:
        count = db.execute("SELECT count(*) FROM inquiries").fetchone()[0]
        assert count == 0


def test_inquiry_html_error_page_for_browser_accept():
    with TestClient(main.app) as client:
        resp = client.post(
            "/inquiry",
            data=_valid_inquiry(email="bad-email"),
            headers={"Accept": "text/html,application/xhtml+xml"},
        )
        assert resp.status_code == 422
        assert "Please enter a valid email address." in resp.text
        assert "<!doctype html>" in resp.text.lower()


def test_inquiry_rejects_oversized_payload(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main, "MAX_INQUIRY_BODY_BYTES", 1024)
    with TestClient(main.app) as client:
        oversized = _valid_inquiry(message="x" * 1800)
        resp = client.post("/inquiry", data=oversized)
        assert resp.status_code == 413


def test_database_connection_closes_on_success_and_error(
    isolated_app: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    closed = []
    real_connect = main._connect_db

    class TrackingConnection:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

        def close(self) -> None:
            closed.append(True)
            self._inner.close()

    monkeypatch.setattr(main, "_connect_db", lambda p: TrackingConnection(real_connect(p)))
    with main.database() as db:
        db.execute("SELECT 1").fetchone()
    assert len(closed) == 1

    with pytest.raises(RuntimeError), main.database():
        raise RuntimeError("rollback test")
    assert len(closed) == 2


def test_inquiry_rate_limiting(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        main,
        "inquiry_limiter",
        main.SlidingWindowLimiter(max_events=2, window_seconds=60),
    )
    with TestClient(main.app) as client:
        assert client.post("/inquiry", data=_valid_inquiry()).status_code == 200
        assert client.post("/inquiry", data=_valid_inquiry()).status_code == 200
        limited = client.post("/inquiry", data=_valid_inquiry())
        assert limited.status_code == 429
        assert "retry-after" in limited.headers


@pytest.mark.parametrize(
    "configured_password",
    ["", "   ", "REPLACE_WITH_A_LONG_RANDOM_PASSWORD", "changeme", "password", "admin"],
)
def test_admin_fails_closed_for_unset_or_placeholder_passwords(
    configured_password: str,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(main, "ADMIN_PASSWORD", configured_password)
    with TestClient(main.app) as client:
        resp = client.get("/admin", auth=("admin", configured_password or "anything"))
        assert resp.status_code == 401
        assert "Basic" in resp.headers["www-authenticate"]


def test_admin_auth_xss_escaping_and_cache_headers(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main, "ADMIN_PASSWORD", "correct-horse-battery-staple-99")
    xss_name = '<script>alert("xss")</script>'
    xss_company = '<img src=x onerror=alert(1)>'
    xss_message = 'Hello <b>world</b> & "quotes" test inquiry message'

    with TestClient(main.app) as client:
        assert client.post(
            "/inquiry",
            data=_valid_inquiry(name=xss_name, company=xss_company, message=xss_message),
        ).status_code == 200

        assert client.get("/admin").status_code == 401
        assert client.get("/admin", auth=("admin", "wrong-pass")).status_code == 401

        admin_resp = client.get("/admin", auth=("admin", "correct-horse-battery-staple-99"))
        assert admin_resp.status_code == 200
        assert "no-store" in admin_resp.headers["cache-control"]
        assert admin_resp.headers["x-robots-tag"] == "noindex, nofollow"
        assert '<script>alert("xss")</script>' not in admin_resp.text
        assert "&lt;script&gt;alert(&#34;xss&#34;)&lt;/script&gt;" in admin_resp.text
        assert "<img src=x onerror=alert(1)>" not in admin_resp.text
        assert "&lt;img src=x onerror=alert(1)&gt;" in admin_resp.text


def test_admin_auth_rate_limiting(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main, "ADMIN_PASSWORD", "very-strong-admin-secret-value")
    monkeypatch.setattr(
        main,
        "admin_fail_limiter",
        main.SlidingWindowLimiter(max_events=2, window_seconds=60),
    )
    with TestClient(main.app) as client:
        assert client.get("/admin", auth=("admin", "bad-1")).status_code == 401
        assert client.get("/admin", auth=("admin", "bad-2")).status_code == 401
        locked = client.get("/admin", auth=("admin", "very-strong-admin-secret-value"))
        assert locked.status_code == 429
        assert "retry-after" in locked.headers


def test_unhandled_exception_does_not_leak_traceback(monkeypatch: pytest.MonkeyPatch):
    def boom():
        raise RuntimeError("sensitive internal db path /var/private/secret.db")

    monkeypatch.setattr(main, "ADMIN_PASSWORD", "very-strong-admin-secret-value")
    monkeypatch.setattr(main, "database", boom)

    with TestClient(main.app, raise_server_exceptions=False) as client:
        resp = client.get("/admin", auth=("admin", "very-strong-admin-secret-value"))
        assert resp.status_code == 500
        assert resp.json() == {"detail": "Internal server error"}
        assert "Traceback" not in resp.text
        assert "/var/private/secret.db" not in resp.text
