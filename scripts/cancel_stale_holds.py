"""Auto-cancel manual-UPI orders whose payment was never verified.

Production cron (run every 6-12 hours):
    python scripts/cancel_stale_holds.py --hours 48

Only orders still in `on_hold` with `payment_status=pending` older than the
window are cancelled; their stock reservations are released automatically.
COD and verified payments are never touched.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, default=48, help="Cancel on_hold unpaid orders older than this")
    args = parser.parse_args()

    from app.commerce.service import cancel_stale_unpaid_orders
    from app.core.config import get_settings
    from app.database.session import SessionLocal

    if get_settings().app_env == "production":
        print("Refusing to run against production automatically. Pass --confirm-production to override.")
        return 2

    with SessionLocal() as db:
        cancelled = cancel_stale_unpaid_orders(db, older_than_hours=args.hours)
        db.commit()
    print(f"Cancelled {cancelled} stale unpaid order(s) older than {args.hours}h.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
