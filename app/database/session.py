from collections.abc import Generator
from sys import stderr

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings

settings = get_settings()


def _normalize_database_url(url: str) -> str:
    """Accept Render/Heroku-style URLs.

    Managed providers hand out ``postgres://...`` without a driver, but this
    project standardises on psycopg 3, so rewrite bare schemes to
    ``postgresql+psycopg://``. URLs that already name a driver pass through.
    Surrounding whitespace/quotes from dashboard copy-paste are stripped.
    """
    cleaned = url.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in "\"'":
        cleaned = cleaned[1:-1].strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def _redacted_url_for_log(url: str) -> str:
    """Describe the configured URL shape without ever leaking credentials."""
    try:
        from sqlalchemy.engine.url import make_url

        parsed = make_url(url)
        return f"{parsed.drivername}://***@{parsed.host or '?'}/{parsed.database or '?'}"
    except Exception:
        return f"unparseable (length={len(url)}, starts_with={url[:12]!r})"


DATABASE_URL = _normalize_database_url(settings.database_url.strip())
print(f"Database: {_redacted_url_for_log(DATABASE_URL)}", file=stderr)
is_sqlite = DATABASE_URL.startswith("sqlite")
is_postgres = DATABASE_URL.startswith(("postgresql", "postgres"))
connect_args: dict[str, object] = {"check_same_thread": False, "timeout": 30} if is_sqlite else {}
if is_postgres and settings.database_ssl_require:
    connect_args["sslmode"] = "require"
if is_postgres and ":6543/" in DATABASE_URL:
    connect_args["prepare_threshold"] = None
engine_kwargs: dict[str, object] = {"pool_pre_ping": True, "connect_args": connect_args}
if is_postgres:
    engine_kwargs.update(
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout,
        pool_recycle=1800,
    )
if DATABASE_URL.endswith(":memory:"):
    engine_kwargs["poolclass"] = StaticPool
engine = create_engine(DATABASE_URL, **engine_kwargs)

if is_sqlite:

    @event.listens_for(engine, "connect")
    def configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        if not DATABASE_URL.endswith(":memory:"):
            cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    # Deliberate choice: SQLite keeps deferred (read-then-write) transactions.
    # Forcing BEGIN IMMEDIATE globally deadlocks the request cycle — the route's
    # read transaction overlaps the session-middleware write inside
    # BaseHTTPMiddleware and both contend for the single writer lock. Concurrent
    # inventory correctness is guaranteed in production by PostgreSQL row locks
    # (`SELECT ... FOR UPDATE`); local SQLite is a single-user development target.


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
