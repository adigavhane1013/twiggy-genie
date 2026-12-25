"""Bound PostgreSQL resource use; fail early on unsafe production configuration."""
from collections.abc import Mapping
from dataclasses import dataclass

import httpx
from sqlalchemy.engine import URL, make_url


def integer(env, name, default, low, high):
    try:
        value = int(env.get(name, default))
    except (ValueError, TypeError):
        raise ValueError(f"{name} must be an integer between {low} and {high}") from None
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def production(env: Mapping[str, str]) -> bool:
    mode = env.get("TWIGGY_ENV", "local")
    if mode not in {"local", "production"}:
        raise ValueError("TWIGGY_ENV must be local or production")
    return mode == "production"


@dataclass(frozen=True)
class DatabaseConfig:
    url: URL
    pool_size: int
    max_overflow: int
    pool_timeout: int
    pool_recycle: int
    connect_timeout: int
    statement_timeout_ms: int
    lock_timeout_ms: int
    idle_timeout_ms: int

    @classmethod
    def from_env(cls, env):
        try:
            url = make_url(env.get("DATABASE_URL", ""))
        except Exception:
            # Never include a supplied connection string in the error.
            raise ValueError("Set a valid DATABASE_URL") from None
        if url.get_backend_name() != "postgresql":
            raise ValueError("DATABASE_URL must point to PostgreSQL")
        if production(env) and url.query.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
            raise ValueError("Production PostgreSQL requires sslmode=require or stronger")
        return cls(
            url.set(drivername="postgresql+psycopg"),
            integer(env, "DB_POOL_SIZE", 5, 1, 30),
            integer(env, "DB_MAX_OVERFLOW", 5, 0, 30),
            integer(env, "DB_POOL_TIMEOUT_SECONDS", 5, 1, 30),
            integer(env, "DB_POOL_RECYCLE_SECONDS", 300, 30, 3600),
            integer(env, "DB_CONNECT_TIMEOUT_SECONDS", 5, 2, 30),
            integer(env, "DB_STATEMENT_TIMEOUT_MS", 30000, 1000, 120000),
            integer(env, "DB_LOCK_TIMEOUT_MS", 5000, 100, 30000),
            integer(env, "DB_IDLE_TRANSACTION_TIMEOUT_MS", 30000, 1000, 120000),
        )

    def engine_options(self):
        return dict(
            pool_pre_ping=True, pool_size=self.pool_size,
            max_overflow=self.max_overflow, pool_timeout=self.pool_timeout,
            pool_recycle=self.pool_recycle, hide_parameters=True,
            connect_args={
                "connect_timeout": self.connect_timeout,
                "options": (
                    f"-c statement_timeout={self.statement_timeout_ms} "
                    f"-c lock_timeout={self.lock_timeout_ms} "
                    f"-c idle_in_transaction_session_timeout={self.idle_timeout_ms}"
                ),
            },
        )


def validate_production(env):
    """Validate config presence only; no network calls or secret logging."""
    if not production(env):
        return
    DatabaseConfig.from_env(env)
    secret = env.get("JWT_SECRET", "")
    if len(secret) < 32 or secret.strip() != secret or len(set(secret)) < 8:
        raise ValueError("Set a strong, private JWT_SECRET for production")
    if env.get("TWIGGY_RATE_LIMITS", "on").lower() != "on":
        raise ValueError("Production requires TWIGGY_RATE_LIMITS=on")
    if not env.get("GROQ_API_KEY", "").strip():
        raise ValueError("Production requires GROQ_API_KEY")
    if not env.get("GROQ_MODEL", "openai/gpt-oss-20b").strip():
        raise ValueError("GROQ_MODEL cannot be empty")
    try:
        url = httpx.URL(env.get("TWIGGY_MCP_URL", "http://127.0.0.1:8000/mcp"))
    except (httpx.InvalidURL, ValueError):
        raise ValueError("Set a valid TWIGGY_MCP_URL") from None
    if (url.path != "/mcp" or url.username or url.password or url.query or url.fragment
            or not url.host or not (url.scheme == "https"
                or (url.scheme == "http" and url.host in {"127.0.0.1", "localhost", "::1"}))):
        raise ValueError("TWIGGY_MCP_URL must be an HTTPS /mcp URL or loopback HTTP")
