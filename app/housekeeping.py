"""Background housekeeping jobs shared by the worker process and CLI scripts.

Keeping these as pure session-taking functions lets the same logic run from
`scripts/worker.py` (long-lived process) and one-shot cron scripts without
duplicating SQL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.auth.models import AdminLoginAttempt, WebSession
from app.commerce.service import cancel_stale_unpaid_orders


def prune_expired_sessions(db: Session, *, older_than_days: int = 7) -> int:
    """Delete web sessions that expired more than a week ago."""
    cutoff = datetime.now(UTC) - timedelta(days=older_than_days)
    return db.execute(delete(WebSession).where(WebSession.expires_at < cutoff)).rowcount or 0


def prune_login_attempts(db: Session, *, older_than_days: int = 90) -> int:
    """Delete admin login-attempt rows past the retention window (audit logs are kept)."""
    cutoff = datetime.now(UTC) - timedelta(days=older_than_days)
    return db.execute(delete(AdminLoginAttempt).where(AdminLoginAttempt.created_at < cutoff)).rowcount or 0


def run_housekeeping(db: Session) -> dict[str, int]:
    """One full housekeeping cycle; caller owns commit."""
    return {
        "sessions_pruned": prune_expired_sessions(db),
        "login_attempts_pruned": prune_login_attempts(db),
        "stale_holds_cancelled": cancel_stale_unpaid_orders(db, older_than_hours=48),
    }
