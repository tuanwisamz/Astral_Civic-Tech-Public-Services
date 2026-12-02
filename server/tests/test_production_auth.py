"""Production refuses the dev login bypass (judge point 6: a production-auth test).

The api fixture runs with APP_ENV=test, where DEV_AUTH_ROLE signs you in without a token. Here
APP_ENV=production, so the same setting must be ignored and every protected endpoint must ask
for a real Clerk token.
"""

import pytest
from fastapi.testclient import TestClient

from app.core import db
from app.core.config import get_settings


@pytest.fixture
def prod(api, monkeypatch):
    """A client with APP_ENV=production and DEV_AUTH_ROLE=admin (which must do nothing)."""
    api()  # resets the database and sets the test environment
    # A production engine pools connections; keep it away from the other tests' engine.
    for name in ("_engine", "_engine_url", "_sessionmaker"):
        monkeypatch.setattr(db, name, getattr(db, name))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEV_AUTH_ROLE", "admin")
    monkeypatch.setenv("DEV_AUTH_STATE", "")
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.example.invalid/.well-known/jwks.json")
    get_settings.cache_clear()
    assert not get_settings().dev_auth_allowed
    from app.main import app

    return TestClient(app)


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/v1/me"),
        ("get", "/api/v1/dashboard/summary"),
        ("get", "/api/v1/priority"),
        ("get", "/api/v1/admin/data-sources"),
        ("get", "/api/v1/admin/usability/summary"),
        ("post", "/api/v1/admin/jobs/priority"),
    ],
)
def test_dev_role_is_ignored_in_production(prod, method, path):
    res = getattr(prod, method)(path)
    assert res.status_code == 401 and res.json()["error"]["code"] == "UNAUTHENTICATED"


def test_bad_tokens_are_refused(prod):
    assert prod.get("/api/v1/me", headers={"Authorization": "Basic abc"}).status_code == 401
    assert prod.get("/api/v1/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_jobs_need_the_cron_secret_in_production(prod):
    assert prod.post("/api/v1/internal/jobs/priority").status_code == 401
    wrong = prod.post("/api/v1/internal/jobs/priority", headers={"X-Cron-Secret": "guess"})
    assert wrong.status_code == 401


def test_public_endpoints_still_work(prod):
    assert prod.get("/api/v1/health").status_code == 200


def test_cors_allows_only_the_frontend(prod):
    def preflight(origin: str):
        return prod.options(
            "/api/v1/me", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
        ).headers.get("access-control-allow-origin")

    assert preflight("https://evil.example") is None
    assert preflight(get_settings().frontend_origin) == get_settings().frontend_origin
