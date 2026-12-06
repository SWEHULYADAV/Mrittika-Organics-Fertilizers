from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database.session import SessionLocal
from app.notifications.delivery import deliver_pending_notifications


def main() -> None:
    with SessionLocal() as db:
        result = deliver_pending_notifications(db)
    print(
        "Notification delivery complete: "
        f"selected={result['selected']} sent={result['sent']} failed={result['failed']} skipped={result['skipped']}"
    )


if __name__ == "__main__":
    main()
