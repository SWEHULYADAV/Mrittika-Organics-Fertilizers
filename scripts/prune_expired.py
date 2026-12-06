"""Prune expired web sessions and old admin login attempts.

Run periodically (daily cron / scheduled task), or let scripts/worker.py do it
automatically on its housekeeping interval:

    python scripts/prune_expired.py

Audit logs are intentionally retained for compliance.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import get_settings


def main() -> None:
    from app.database.session import SessionLocal
    from app.housekeeping import prune_expired_sessions, prune_login_attempts

    get_settings()
    with SessionLocal() as db:
        sessions = prune_expired_sessions(db)
        attempts = prune_login_attempts(db)
        db.commit()
    print(f"Pruned expired web sessions: {sessions}")
    print(f"Pruned admin login attempts older than 90 days: {attempts}")


if __name__ == "__main__":
    main()
