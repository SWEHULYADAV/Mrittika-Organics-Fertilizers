from __future__ import annotations

import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.commerce.models import Order
from app.commerce.pdf_service import render_invoice_pdf
from app.core.config import Settings, get_settings
from app.notifications.models import NotificationOutbox

MAX_DELIVERY_ATTEMPTS = 5


def _email_content(row: NotificationOutbox, settings: Settings) -> tuple[str, str]:
    payload = dict(row.payload or {})
    order_number = str(payload.get("order_number") or "your order")
    order_url = f"{settings.public_base_url.rstrip('/')}/en/orders/track"
    if row.event_type == "order_placed":
        subject = f"Order received: {order_number}"
        body = f"We received {order_number}. Payment and fulfilment updates will follow.\n\nTrack: {order_url}"
    elif row.event_type == "order_status_updated":
        status = str(payload.get("status") or "updated").replace("_", " ").title()
        note = str(payload.get("note") or "").strip()
        subject = f"Order update: {order_number} is {status}"
        body = f"{order_number} is now {status}."
        if note:
            body += f"\n\nUpdate: {note}"
        body += f"\n\nTrack: {order_url}"
    elif row.event_type == "shipment_tracking_added":
        carrier = str(payload.get("carrier_name") or "Courier")
        number = str(payload.get("tracking_number") or "")
        tracking_url = str(payload.get("tracking_url") or "").strip()
        subject = f"Shipment tracking: {order_number}"
        body = f"Courier: {carrier}\nTracking number: {number}"
        if tracking_url:
            body += f"\nTrack with courier: {tracking_url}"
        body += f"\n\nOrder lookup: {order_url}"
    else:
        subject = f"Order notification: {order_number}"
        body = f"There is an update for {order_number}.\n\nTrack: {order_url}"
    return subject, body


def _send_email(db: Session, row: NotificationOutbox, settings: Settings) -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL must be configured")
    if "\n" in row.recipient or "\r" in row.recipient or "@" not in row.recipient:
        raise ValueError("Notification recipient is not a valid email address")
    subject, body = _email_content(row, settings)
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = f"{settings.smtp_from_name} <{settings.smtp_from_email}>"
    message["To"] = row.recipient
    message.set_content(body)
    if row.event_type == "order_placed":
        order_number = str((row.payload or {}).get("order_number") or "")
        order = db.scalar(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.invoice))
            .where(Order.order_number == order_number)
        )
        if order and order.invoice:
            pdf = render_invoice_pdf(order, order.invoice)
            filename = f"{order.invoice.document_number.replace('/', '-')}.pdf"
            message.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    smtp_class = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
    context = ssl.create_default_context()
    with smtp_class(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
        if settings.smtp_use_tls:
            smtp.starttls(context=context)
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)


def deliver_pending_notifications(db: Session, *, limit: int = 50, settings: Settings | None = None) -> dict[str, int]:
    config = settings or get_settings()
    now = datetime.now(UTC)
    rows = list(
        db.scalars(
            select(NotificationOutbox)
            .where(
                NotificationOutbox.state.in_(["pending", "retry"]),
                NotificationOutbox.attempts < MAX_DELIVERY_ATTEMPTS,
                or_(NotificationOutbox.next_attempt_at.is_(None), NotificationOutbox.next_attempt_at <= now),
            )
            .order_by(NotificationOutbox.id)
            .limit(max(1, min(limit, 500)))
            .with_for_update(skip_locked=True)
        )
    )
    sent = failed = skipped = 0
    for row in rows:
        if row.channel != "email":
            skipped += 1
            continue
        row.attempts += 1
        try:
            _send_email(db, row, config)
        except (OSError, RuntimeError, ValueError, smtplib.SMTPException) as exc:
            row.last_error = str(exc)[:1000]
            if row.attempts >= MAX_DELIVERY_ATTEMPTS:
                row.state = "failed"
                row.next_attempt_at = None
            else:
                row.state = "retry"
                row.next_attempt_at = now + timedelta(minutes=min(2**row.attempts, 60))
            failed += 1
        else:
            row.state = "sent"
            row.sent_at = now
            row.next_attempt_at = None
            row.last_error = ""
            sent += 1
    db.commit()
    return {"selected": len(rows), "sent": sent, "failed": failed, "skipped": skipped}
