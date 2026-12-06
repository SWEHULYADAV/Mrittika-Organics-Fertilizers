from __future__ import annotations

import os
import secrets
import string
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
LOCAL_CREDENTIALS_FILE = ROOT / ".local-admin-credentials.txt"


def _alembic_config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def cleanup_stale_sqlite_batch_tables() -> list[str]:
    """Remove safe leftovers from an interrupted local Alembic batch migration.

    SQLite schema changes use temporary ``_alembic_tmp_*`` tables. A killed or
    failed local upgrade may leave one behind and block every later startup. We
    only remove a temporary table when the original table still exists; if the
    original is missing, automatic recovery would risk data loss and startup
    stops with a clear error instead. Production databases are never modified by
    this recovery helper.
    """
    from app.core.config import get_settings
    from app.database.session import engine

    settings = get_settings()
    if settings.app_env == "production" or not settings.database_url.startswith("sqlite"):
        return []

    removed: list[str] = []
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        for temporary in sorted(name for name in tables if name.startswith("_alembic_tmp_")):
            original = temporary.removeprefix("_alembic_tmp_")
            if original not in tables:
                raise RuntimeError(
                    f"Interrupted SQLite migration left {temporary}, but {original} is missing. "
                    "Restore the database backup or inspect both tables before retrying."
                )
            escaped = temporary.replace('"', '""')
            connection.exec_driver_sql(f'DROP TABLE "{escaped}"')
            removed.append(temporary)
    return removed


def run_migrations() -> None:
    """Upgrade the configured database to the latest schema."""
    removed = cleanup_stale_sqlite_batch_tables()
    if removed:
        print(f"Recovered interrupted local migration tables: {', '.join(removed)}")
    command.upgrade(_alembic_config(), "head")


def _random_password(length: int = 22) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%*+-_"
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(char.islower() for char in password)
            and any(char.isupper() for char in password)
            and any(char.isdigit() for char in password)
            and any(char in "!@#$%*+-_" for char in password)
        ):
            return password


def seed_defaults_and_demo(*, include_demo: bool) -> bool:
    """Seed public defaults and optionally the clearly labelled demo catalogue.

    Returns True when demo catalogue data was inserted.
    """
    from scripts.seed_demo import seed_database

    return seed_database(include_demo=include_demo)


def ensure_local_admin() -> tuple[str, str] | None:
    """Create a local first-run administrator only when no admin exists.

    Production never gets an automatically generated administrator.
    """
    from app.auth.models import AdminUser
    from app.core.config import get_settings
    from app.core.security import hash_password
    from app.database.session import SessionLocal

    settings = get_settings()
    with SessionLocal() as db:
        if db.scalar(select(AdminUser.id).limit(1)):
            # Recovery path: an admin exists but its password is lost. Only
            # when explicitly armed via env, reset that one account and stop.
            if settings.app_env == "production" and settings.bootstrap_admin_reset.strip().lower() in {
                "1",
                "true",
                "yes",
            }:
                bootstrap_email = settings.bootstrap_admin_email.strip().lower()
                bootstrap_password = settings.bootstrap_admin_password
                account = (
                    db.scalar(select(AdminUser).where(AdminUser.email == bootstrap_email))
                    if bootstrap_email and bootstrap_password
                    else None
                )
                if account is None:
                    print(
                        "BOOTSTRAP_ADMIN_RESET is armed but no admin matches "
                        "BOOTSTRAP_ADMIN_EMAIL; nothing reset.",
                        file=sys.stderr,
                    )
                    return None
                account.password_hash = hash_password(bootstrap_password)
                db.commit()
                print(
                    f"Reset admin password for: {bootstrap_email} "
                    "(blank BOOTSTRAP_ADMIN_RESET now).",
                    file=sys.stderr,
                )
            return None
        if settings.app_env == "production":
            bootstrap_email = settings.bootstrap_admin_email.strip().lower()
            bootstrap_password = settings.bootstrap_admin_password
            if bootstrap_email and bootstrap_password:
                # One-time escape hatch for hosts without shell access. Runs only
                # while the admin table is empty; afterwards these vars are inert.
                db.add(
                    AdminUser(
                        email=bootstrap_email,
                        password_hash=hash_password(bootstrap_password),
                        role="super_admin",
                        display_name="Business Owner",
                    )
                )
                db.commit()
                print(
                    f"Bootstrapped first admin: {bootstrap_email} "
                    "(remove BOOTSTRAP_ADMIN_* vars now).",
                    file=sys.stderr,
                )
                return None
            raise RuntimeError(
                "No administrator exists. Create one with scripts/create_admin.py before starting production."
            )

        email = (settings.first_run_admin_email or "admin").strip().lower()
        configured_password = settings.first_run_admin_password.strip()
        password = configured_password if configured_password else _random_password()
        db.add(
            AdminUser(
                email=email,
                password_hash=hash_password(password),
                role="super_admin",
                display_name="Business Owner",
            )
        )
        db.commit()

    content = (
        "LOCAL DEVELOPMENT ADMINISTRATOR\n"
        "=================================\n"
        f"Email: {email}\n"
        f"Password: {password}\n\n"
        "Start with `python main.py` and use the Admin URL printed in the terminal.\n"
        "Change this password immediately from Admin > My account.\n"
        "Delete this file after saving the credentials securely.\n"
    )
    LOCAL_CREDENTIALS_FILE.write_text(content, encoding="utf-8")
    if os.name == "posix":
        try:
            LOCAL_CREDENTIALS_FILE.chmod(0o600)
        except OSError as exc:
            print(f"Warning: could not restrict local credentials file permissions: {exc}", file=sys.stderr)
    else:
        print(
            "Warning: keep this machine private; credential file permissions cannot be restricted on this OS.",
            file=sys.stderr,
        )
    return email, password


def database_has_schema() -> bool:
    from app.database.session import engine

    try:
        inspector = inspect(engine)
        required = {"site_settings", "feature_flags", "admin_users", "products", "orders"}
        return required.issubset(set(inspector.get_table_names()))
    except SQLAlchemyError:
        return False


def database_revision_is_current() -> bool:
    from app.database.session import engine

    try:
        script = ScriptDirectory.from_config(_alembic_config())
        expected = set(script.get_heads())
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
        return bool(current and current in expected)
    except (SQLAlchemyError, OSError):
        return False


def prepare_database(*, include_demo: bool = True, create_admin: bool = True) -> dict[str, object]:
    """Idempotently prepare the database for local use or deployment startup."""
    from app.core.config import get_settings

    settings = get_settings()
    result: dict[str, object] = {
        "migrated": False,
        "demo_seeded": False,
        "admin_created": False,
    }

    run_migrations()
    result["migrated"] = True

    include_demo = bool(include_demo and settings.app_env != "production")
    result["demo_seeded"] = seed_defaults_and_demo(include_demo=include_demo)

    if create_admin:
        credentials = ensure_local_admin()
        result["admin_created"] = credentials is not None
        if credentials:
            result["admin_email"] = credentials[0]
            result["admin_password"] = credentials[1]
    return result


def _warn_if_no_customer_login_is_available(settings) -> None:
    """Loud startup warning when production has no working customer sign-in.

    Email OTP is the only sign-in method that works in production: the Google
    and Microsoft panels are demo-mode forms and refuse outside it. So an
    unconfigured mailer means customers cannot sign in at all — a silent
    outage that only shows up when someone tries.
    """
    if settings.app_env != "production":
        return
    if (settings.smtp_host or settings.brevo_api_key) and settings.smtp_from_email:
        return
    print(
        "WARNING: No customer sign-in method is available. Email codes need\n"
        "         SMTP_HOST and SMTP_FROM_EMAIL, and Google/Microsoft sign-in is\n"
        "         demo-mode only, so every sign-in path currently fails.",
        file=sys.stderr,
    )


def _warn_if_deployment_looks_misconfigured(settings) -> None:
    """Loud startup warning when a real deployment forgot APP_ENV=production.

    Every production safeguard keys off APP_ENV; this catches the one
    misconfiguration that silently disables all of them.
    """
    _warn_if_no_customer_login_is_available(settings)
    if settings.app_env == "production":
        return
    base = (settings.public_base_url or "").lower()
    looks_deployed = base.startswith("https://") or not base.startswith(
        ("http://localhost", "http://127.0.0.1")
    )
    if looks_deployed:
        print(
            "WARNING: This instance is NOT running with APP_ENV=production, so production\n"
            "         safeguards (HSTS, demo-mode block, fail-closed startup) are disabled,\n"
            f"         yet PUBLIC_BASE_URL={settings.public_base_url} looks like a real deployment.\n"
            "         Set APP_ENV=production and review .env.example before going live.",
            file=sys.stderr,
        )


def prepare_database_once_for_app() -> None:
    """Startup guard used when Uvicorn is invoked directly.

    Development automatically migrates so missing tables produce a useful app,
    not a 500 page. Production requires explicit migrations.
    """
    from app.core.config import get_settings

    settings = get_settings()
    _warn_if_deployment_looks_misconfigured(settings)
    schema_ready = database_has_schema()
    revision_ready = database_revision_is_current()
    if schema_ready and revision_ready:
        return
    if settings.app_env == "production":
        state = "missing" if not schema_ready else "out of date"
        if state == "out of date":
            raise RuntimeError(
                f"Database schema is {state}. Run `python -m alembic upgrade head` before production startup."
            )
        # Schema is current: run the production admin step (first-boot create
        # from BOOTSTRAP_ADMIN_* vars, or an armed one-time password reset).
        # Without this call those vars are silently ignored on every boot.
        ensure_local_admin()
        return
    prepare_database(include_demo=True, create_admin=True)


def print_first_run_summary(result: dict[str, object], *, host: str = "127.0.0.1", port: int = 8000) -> None:
    print("\n" + "=" * 72)
    print("ORGANIC COMMERCE PLATFORM — LOCAL STARTUP")
    print("=" * 72)
    print("Database migrations: ready")
    print(f"Demo catalogue: {'inserted' if result.get('demo_seeded') else 'already available / skipped'}")
    if result.get("admin_created"):
        print("Local administrator created:")
        print(f"  Email: {result.get('admin_email')}")
        print(f"  Password: {result.get('admin_password')}")
        print(f"  Saved locally in: {LOCAL_CREDENTIALS_FILE.name}")
    elif LOCAL_CREDENTIALS_FILE.exists():
        print(f"Existing local credentials note: {LOCAL_CREDENTIALS_FILE.name}")
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    base_url = f"http://{display_host}:{port}"
    print(f"Storefront: {base_url}/en/")
    print(f"Admin:      {base_url}/en/admin")
    print("Stop server: Ctrl+C")
    print("=" * 72 + "\n")


def ensure_project_root_on_path() -> None:
    os.chdir(ROOT)
    root = str(ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
