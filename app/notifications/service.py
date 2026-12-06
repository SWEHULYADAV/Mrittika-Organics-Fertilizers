from __future__ import annotations

from sqlalchemy.orm import Session

from app.notifications.models import NotificationOutbox


def enqueue_notification(
    db: Session,
    *,
    event_type: str,
    recipient: str,
    payload: dict[str, object],
    channel: str = "email",
) -> NotificationOutbox:
    if channel not in {"email", "sms", "whatsapp", "admin"}:
        raise ValueError("Unsupported notification channel")
    row = NotificationOutbox(
        event_type=event_type[:80],
        channel=channel,
        recipient=recipient.strip()[:320],
        payload=payload,
        state="pending",
    )
    db.add(row)
    db.flush()
    return row
