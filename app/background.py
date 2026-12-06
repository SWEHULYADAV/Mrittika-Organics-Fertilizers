"""In-process outbox delivery and housekeeping for single-service deployments.

The transactional outbox is normally drained by `scripts/worker.py`, but a
Render Blueprint deploy provisions only the web service, so that worker never
runs there. Without a drainer every order confirmation sits in the outbox
forever and unverified UPI holds never release their stock.

This runs the same two jobs from the web process on a timer. It is safe with
several Uvicorn workers: `deliver_pending_notifications` selects rows with
``FOR UPDATE SKIP LOCKED``, so each row is claimed by exactly one process on
PostgreSQL. Set ``RUN_BACKGROUND_JOBS=false`` when you do run a dedicated
worker or cron, to keep the web process purely serving requests.
"""

from __future__ import annotations

import asyncio
import logging
import os

logger = logging.getLogger("app.background")

EMAIL_INTERVAL_SECONDS = 60
HOUSEKEEPING_INTERVAL_SECONDS = 3600


def background_jobs_enabled() -> bool:
    from app.core.config import get_settings

    override = os.environ.get("RUN_BACKGROUND_JOBS", "").strip().lower()
    if override in {"0", "false", "no"}:
        return False
    if override in {"1", "true", "yes"}:
        return True
    # Tests drive these jobs explicitly; a timer would race their assertions.
    return get_settings().app_env != "test"


def _deliver_once() -> None:
    from app.database.session import SessionLocal
    from app.notifications.delivery import deliver_pending_notifications

    with SessionLocal() as db:
        result = deliver_pending_notifications(db)
    if result["sent"] or result["failed"]:
        logger.info("Outbox delivery: %s", result)


def _housekeeping_once() -> None:
    from app.database.session import SessionLocal
    from app.housekeeping import run_housekeeping

    with SessionLocal() as db:
        counts = run_housekeeping(db)
        db.commit()
    if any(counts.values()):
        logger.info("Housekeeping: %s", counts)


async def run_background_jobs() -> None:
    """Loop until cancelled at shutdown. A failing job must never kill the loop."""
    logger.info(
        "Background jobs started in-process (outbox every %ss, housekeeping every %ss)",
        EMAIL_INTERVAL_SECONDS,
        HOUSEKEEPING_INTERVAL_SECONDS,
    )
    since_housekeeping = HOUSEKEEPING_INTERVAL_SECONDS  # run once shortly after boot
    while True:
        try:
            await asyncio.sleep(EMAIL_INTERVAL_SECONDS)
            # Blocking DB/SMTP work belongs off the event loop.
            await asyncio.to_thread(_deliver_once)
            since_housekeeping += EMAIL_INTERVAL_SECONDS
            if since_housekeeping >= HOUSEKEEPING_INTERVAL_SECONDS:
                since_housekeeping = 0
                await asyncio.to_thread(_housekeeping_once)
        except asyncio.CancelledError:
            logger.info("Background jobs stopped")
            raise
        except Exception:
            logger.exception("Background job cycle failed; continuing")
