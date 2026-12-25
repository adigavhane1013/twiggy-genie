import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError, TimeoutError

from app.config import DatabaseConfig, validate_production
from app.db import config, database_unavailable, engine, session
from app.main import app


def local_env(**extra):
    return {"DATABASE_URL": "postgresql://test:secret@localhost/twiggy", **extra}


def production_env(**extra):
    return {
        "TWIGGY_ENV": "production",
        "DATABASE_URL": "postgresql://user:password@db.example.test/twiggy?sslmode=require",
        "JWT_SECRET": "a1234567890b1234567890c1234567890d",
        "GROQ_API_KEY": "test-placeholder",
        **extra,
    }


@pytest.mark.parametrize("name,value", [
    ("DB_POOL_SIZE", "0"),
    ("DB_MAX_OVERFLOW", "-1"),
    ("DB_POOL_TIMEOUT_SECONDS", "not-a-number"),
    ("DB_POOL_RECYCLE_SECONDS", "0"),
    ("DB_CONNECT_TIMEOUT_SECONDS", "0"),
    ("DB_STATEMENT_TIMEOUT_MS", "1000000"),
    ("DB_LOCK_TIMEOUT_MS", "0"),
    ("DB_IDLE_TRANSACTION_TIMEOUT_MS", "0"),
])
def test_database_config_bounds(name, value):
    with pytest.raises(ValueError, match=name):
        DatabaseConfig.from_env(local_env(**{name: value}))


@pytest.mark.parametrize("overrides", [
    {"DATABASE_URL": "postgresql://user:password@db.example.test/twiggy"},
    {"JWT_SECRET": "short"},
    {"JWT_SECRET": "a" * 32},
    {"GROQ_API_KEY": ""},
    {"GROQ_MODEL": ""},
    {"TWIGGY_RATE_LIMITS": "off"},
    {"TWIGGY_MCP_URL": "http://remote.example.test/mcp"},
    {"TWIGGY_MCP_URL": "http://127.0.0.1:8000/not-mcp"},
])
def test_production_rejects_bad_config(overrides):
    with pytest.raises(ValueError):
        validate_production(production_env(**overrides))


def test_production_accepts_secure_config():
    validate_production(production_env())
    validate_production(production_env(TWIGGY_MCP_URL="https://example.test/mcp"))
    validate_production(local_env())


def test_database_defaults_enforced_in_postgres():
    assert engine.pool.size() == config.pool_size
    assert engine.pool.timeout() == config.pool_timeout
    with engine.connect() as conn:
        expected = {
            "statement_timeout": config.statement_timeout_ms,
            "lock_timeout": config.lock_timeout_ms,
            "idle_in_transaction_session_timeout": config.idle_timeout_ms,
        }
        for key, value in expected.items():
            # pg_settings displays the raw value with the unit separately.
            row = conn.execute(text("SELECT setting, unit FROM pg_settings WHERE name=:key"),
                               {"key": key}).one()
            assert row.unit == "ms"
            assert int(row.setting) == value


def test_statement_timeout_rolls_back_and_connection_recovers():
    with pytest.raises(OperationalError) as error:
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '50ms'"))
            conn.execute(text("SELECT pg_sleep(1)"))
    assert database_unavailable(error.value)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT 1")) == 1


def test_profile_lock_timeout_rolls_back():
    # Advisory locks avoid changing any actual account rows.
    with engine.begin() as holder:
        holder.execute(text("SELECT pg_advisory_xact_lock(123456789)"))
        with pytest.raises(OperationalError) as error:
            with engine.begin() as blocked:
                blocked.execute(text("SET LOCAL lock_timeout = '50ms'"))
                blocked.execute(text("SELECT pg_advisory_xact_lock(123456789)"))
        assert database_unavailable(error.value)
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT pg_try_advisory_xact_lock(123456789)"))


def test_pool_exhaustion_and_stale_socket():
    cfg = DatabaseConfig.from_env({**os.environ, "DB_POOL_SIZE": "1",
                                   "DB_MAX_OVERFLOW": "0", "DB_POOL_TIMEOUT_SECONDS": "1"})
    pool = create_engine(cfg.url, **cfg.engine_options())
    try:
        with pool.connect() as conn:
            pid = conn.scalar(text("SELECT pg_backend_pid()"))
            with pytest.raises(TimeoutError):
                with pool.connect():
                    pytest.fail("Pool should not exceed its configured capacity")
        # Kill only this test's own idle backend and verify checkout reconnects.
        with engine.begin() as admin:
            assert admin.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        with pool.connect() as conn:
            assert conn.scalar(text("SELECT 1")) == 1
            assert conn.scalar(text("SELECT pg_backend_pid()")) != pid
    finally:
        pool.dispose()


def test_health_probes_and_safe_db_failure():
    client = TestClient(app)
    assert client.get("/health/live").json() == {"status": "alive"}
    assert client.get("/health/ready").json() == {"status": "ready"}

    def unavailable():
        raise OperationalError("private sql", {"token": "private token"},
                               Exception("private connection string"))

    app.dependency_overrides[session] = unavailable
    try:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert "private" not in response.text
        assert response.headers["Cache-Control"] == "no-store"
    finally:
        app.dependency_overrides.pop(session, None)
    assert client.get("/health/ready").status_code == 200
