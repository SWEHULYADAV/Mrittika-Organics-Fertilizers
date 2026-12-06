"""Long-running background worker: email outbox delivery + housekeeping.

Runs as a separate process/container from the web app so slow or failing SMTP
never sits inside an HTTP request cycle. The transactional outbox keeps the
contract: the web process only enqueues, this worker delivers.

Usage:
    python scripts/worker.py

Intervals are configurable via environment variables:
    WORKER_EMAIL_INTERVAL_SECONDS        (default 60)
    WORKER_HOUSEKEEPING_INTERVAL_SECONDS (default 3600)

Stop with Ctrl+C / SIGTERM; the current cycle finishes and exit is clean.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("app.worker")

_stop_requested = False


def _request_stop(signum, _frame) -> None:
    global _stop_requested
    _stop_requested = True
    logger.info("Stop requested (%s); finishing current cycle", signal.Signals(signum).name)


def _env_seconds(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value >= 5 else default


class _FailureLimiter:
    """Log a job's full traceback on first failure and every 10th, else one line."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def record(self, job: str) -> None:
        self.counts[job] = self.counts.get(job, 0) + 1
        count = self.counts[job]
        if count == 1 or count % 10 == 0:
            logger.exception("%s failed (consecutive failure #%d)", job, count)
        else:
            logger.warning("%s failed again (consecutive failure #%d)", job, count)

    def reset(self, job: str) -> None:
        self.counts.pop(job, None)


def main() -> int:
    global _stop_requested
    email_interval = _env_seconds("WORKER_EMAIL_INTERVAL_SECONDS", 60)
    housekeeping_interval = _env_seconds("WORKER_HOUSEKEEPING_INTERVAL_SECONDS", 3600)

    from app.database.session import SessionLocal
    from app.housekeeping import run_housekeeping
    from app.notifications.delivery import deliver_pending_notifications

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    if hasattr(signal, "SIGBREAK"):  # Windows Ctrl+Break
        signal.signal(signal.SIGBREAK, _request_stop)

    logger.info("Worker started: email every %ss, housekeeping every %ss", email_interval, housekeeping_interval)
    last_housekeeping = 0.0
    failures = _FailureLimiter()

    while not _stop_requested:
        cycle_started = time.monotonic()
        if cycle_started - last_housekeeping >= housekeeping_interval:
            try:
                with SessionLocal() as db:
                    counts = run_housekeeping(db)
                    db.commit()
                failures.reset("housekeeping")
                if any(counts.values()):
                    logger.info("Housekeeping: %s", counts)
                last_housekeeping = cycle_started
            except Exception:  # keep the worker alive; a failed DB must not kill the loop
                failures.record("housekeeping")

        try:
            with SessionLocal() as db:
                result = deliver_pending_notifications(db)
            failures.reset("outbox")
            if result["sent"] or result["failed"]:
                logger.info("Outbox delivery: %s", result)
        except Exception:  # survive SMTP/database outages
            failures.record("outbox")

        elapsed = time.monotonic() - cycle_started
        sleep_for = max(1.0, email_interval - elapsed)
        for _ in range(int(sleep_for * 4)):
            if _stop_requested:
                break
            time.sleep(0.25)

    logger.info("Worker stopped cleanly")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        # Ctrl+C on development machines; SIGTERM/SIGBREAK handled inside main().
        logger.info("Worker stopped cleanly")
        raise SystemExit(0) from None
