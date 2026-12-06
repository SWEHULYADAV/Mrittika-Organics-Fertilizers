from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import secrets
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import httpx
from fastapi import Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import CustomerOtpCode
from app.commerce.models import Customer
from app.core.config import get_settings

CUSTOMER_SESSION_COOKIE = "customer_session_token"
CUSTOMER_SESSION_MAX_AGE = 60 * 60 * 24 * 30


def _customer_session_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="customer-session-v1")


def get_current_customer(request: Request, db: Session) -> Customer | None:
    session_token = request.cookies.get(CUSTOMER_SESSION_COOKIE)
    if not session_token:
        return None
    try:
        signature = session_token.rsplit(".", 1)[-1]
        padding = "=" * (-len(signature) % 4)
        canonical_signature = (
            base64.urlsafe_b64encode(base64.urlsafe_b64decode(signature + padding)).decode().rstrip("=")
        )
        if not secrets.compare_digest(signature, canonical_signature):
            return None
        payload = _customer_session_serializer().loads(
            session_token,
            max_age=CUSTOMER_SESSION_MAX_AGE,
        )
        customer_id = int(payload["customer_id"])
    except (BadSignature, SignatureExpired, KeyError, TypeError, ValueError, binascii.Error):
        return None
    customer = db.get(Customer, customer_id)
    return customer if customer and customer.is_verified else None


def set_customer_session(response: Response, customer: Customer) -> None:
    settings = get_settings()
    token = _customer_session_serializer().dumps({"customer_id": customer.id})
    response.set_cookie(
        CUSTOMER_SESSION_COOKIE,
        token,
        httponly=True,
        secure=settings.session_https_only,
        samesite="lax",
        max_age=CUSTOMER_SESSION_MAX_AGE,
        path="/",
    )


def clear_customer_session(response: Response) -> None:
    response.delete_cookie(CUSTOMER_SESSION_COOKIE, path="/")


_OTP_TTL_SECONDS = 5 * 60
_OTP_MAX_ATTEMPTS = 5
_OTP_RESEND_COOLDOWN_SECONDS = 45
_OTP_MAX_SENDS_PER_HOUR = 5


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _otp_hash(otp: str) -> str:
    material = f"{get_settings().secret_key}:{otp.strip()}".encode()
    return hashlib.sha256(material).hexdigest()


def _clean_email(email: str) -> str:
    cleaned = email.strip().lower()
    if "@" not in cleaned or " " in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise ValueError("Enter a valid email address")
    return cleaned


def generate_email_otp(db: Session, email: str) -> str:
    cleaned_email = _clean_email(email)
    now = datetime.now(UTC)
    record = db.get(CustomerOtpCode, cleaned_email)
    now_epoch = now.timestamp()
    stored_history = (record.send_history_json or []) if record else []
    send_history = [ts for ts in stored_history if now_epoch - float(ts) < 3600]
    if record and (now - _as_utc(record.last_sent_at)).total_seconds() < _OTP_RESEND_COOLDOWN_SECONDS:
        wait = int(_OTP_RESEND_COOLDOWN_SECONDS - (now - _as_utc(record.last_sent_at)).total_seconds())
        raise ValueError(f"Please wait {wait} seconds before requesting another code.")
    if len(send_history) >= _OTP_MAX_SENDS_PER_HOUR:
        raise ValueError("Too many codes requested for this email. Please try again later.")
    otp = "123456" if get_settings().local_demo_mode else f"{secrets.randbelow(900000) + 100000}"
    send_history.append(now_epoch)
    values: dict[str, object] = {
        "otp_hash": _otp_hash(otp),
        "expires_at": now + timedelta(seconds=_OTP_TTL_SECONDS),
        "attempts": 0,
        "last_sent_at": now,
        "send_history_json": send_history,
    }
    if record:
        for key, value in values.items():
            setattr(record, key, value)
    else:
        db.add(CustomerOtpCode(identifier=cleaned_email, **values))  # type: ignore[arg-type]
    db.commit()
    return otp


def _deliver_email_otp_via_brevo(email: str, otp: str) -> None:
    """Send the code through Brevo's HTTPS API (port-agnostic).

    Used when BREVO_API_KEY is set — e.g. on hosts that block outbound SMTP.
    Raises on transport trouble and on API rejections alike.
    """
    settings = get_settings()
    with httpx.Client(timeout=httpx.Timeout(15.0, connect=8.0)) as client:
        response = client.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={"api-key": settings.brevo_api_key, "Content-Type": "application/json"},
            json={
                "sender": {"email": settings.smtp_from_email, "name": settings.smtp_from_name},
                "to": [{"email": email}],
                "subject": "Your sign-in code",
                "textContent": (
                    f"Your sign-in code is {otp}. It expires in 5 minutes.\n\n"
                    "If you didn't request this, ignore this email."
                ),
            },
        )
    if response.status_code >= 400:
        raise ValueError(f"Brevo rejected the send (HTTP {response.status_code}).")


def _deliver_email_otp(email: str, otp: str) -> None:
    settings = get_settings()
    if settings.brevo_api_key:
        _deliver_email_otp_via_brevo(email, otp)
        return
    message = EmailMessage()
    message["Subject"] = "Your sign-in code"
    message["From"] = f"{settings.smtp_from_name} <{settings.smtp_from_email}>"
    message["To"] = email
    message.set_content(f"Your sign-in code is {otp}. It expires in 5 minutes.\n\nIf you didn't request this, ignore this email.")
    smtp_class = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
    context = ssl.create_default_context()
    with smtp_class(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        if settings.smtp_use_tls:
            smtp.starttls(context=context)
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)


def send_email_otp(db: Session, email: str) -> str:
    """Generate and deliver a sign-in code by SMTP.

    Demo mode deliberately skips the network and returns the fixed demo code.
    """
    settings = get_settings()
    cleaned_email = _clean_email(email)
    # Checked before issuing a code: an unconfigured mailer can never deliver,
    # so "try again later" would be a lie and the OTP row would be dead weight.
    # Brevo HTTPS delivery counts as configured even with SMTP fields blank.
    if not settings.local_demo_mode and not settings.brevo_api_key and (
        not settings.smtp_host or not settings.smtp_from_email
    ):
        logging.getLogger(__name__).error(
            "Email sign-in requested but SMTP is not configured (SMTP_HOST/SMTP_FROM_EMAIL empty)."
        )
        raise ValueError("Email sign-in is not available yet. Please use Google or Microsoft sign-in.")
    otp = generate_email_otp(db, cleaned_email)
    if settings.local_demo_mode:
        return otp
    try:
        _deliver_email_otp(cleaned_email, otp)
    except (OSError, smtplib.SMTPException, httpx.HTTPError, ValueError) as exc:
        # Log the real cause (host/auth/network) without any credentials so
        # Render logs show why delivery failed instead of a generic 503.
        logging.getLogger(__name__).warning(
            "OTP email to %s via %s failed: %s", cleaned_email, settings.smtp_host, exc
        )
        record = db.get(CustomerOtpCode, cleaned_email)
        if record:
            db.delete(record)
            db.commit()
        raise ValueError("Code could not be delivered. Please try again later.") from exc
    return otp


def verify_email_otp(db: Session, email: str, otp: str, full_name: str = "") -> Customer:
    cleaned_email = _clean_email(email)
    record = db.get(CustomerOtpCode, cleaned_email)
    now = datetime.now(UTC)
    if not record:
        raise ValueError("Request a new code before verification.")
    if now > _as_utc(record.expires_at):
        db.delete(record)
        db.commit()
        raise ValueError("Code has expired. Request a new code.")
    if record.attempts >= _OTP_MAX_ATTEMPTS:
        db.delete(record)
        db.commit()
        raise ValueError("Too many incorrect attempts. Request a new code.")
    if not secrets.compare_digest(record.otp_hash, _otp_hash(otp)):
        record.attempts += 1
        db.commit()
        raise ValueError("Invalid code. Please enter the correct 6-digit verification code.")
    db.delete(record)

    customer = db.scalar(select(Customer).where(Customer.email == cleaned_email))
    if not customer:
        customer = Customer(
            full_name=full_name.strip() or cleaned_email.split("@")[0].title(),
            phone="",
            email=cleaned_email,
            auth_provider="email_otp",
            is_verified=True,
        )
        db.add(customer)
    else:
        customer.is_verified = True
        if full_name.strip() and customer.full_name.startswith("User-"):
            customer.full_name = full_name.strip()

    db.commit()
    db.refresh(customer)
    return customer


def authenticate_google_customer(db: Session, email: str, full_name: str, google_id: str) -> Customer:
    email_clean = email.strip().lower()
    customer = db.scalar(select(Customer).where((Customer.email == email_clean) | (Customer.google_id == google_id)))
    if not customer:
        customer = Customer(
            full_name=full_name.strip() or email_clean.split("@")[0].title(),
            phone="",
            email=email_clean,
            auth_provider="google",
            google_id=google_id,
            is_verified=True,
        )
        db.add(customer)
    else:
        customer.google_id = google_id
        if not customer.email:
            customer.email = email_clean
        customer.is_verified = True

    db.commit()
    db.refresh(customer)
    return customer


def authenticate_microsoft_customer(db: Session, email: str, full_name: str, microsoft_id: str) -> Customer:
    email_clean = email.strip().lower()
    customer = db.scalar(
        select(Customer).where((Customer.email == email_clean) | (Customer.microsoft_id == microsoft_id))
    )
    if not customer:
        customer = Customer(
            full_name=full_name.strip() or email_clean.split("@")[0].title(),
            phone="",
            email=email_clean,
            auth_provider="microsoft",
            microsoft_id=microsoft_id,
            is_verified=True,
        )
        db.add(customer)
    else:
        customer.microsoft_id = microsoft_id
        if not customer.email:
            customer.email = email_clean
        customer.is_verified = True

    db.commit()
    db.refresh(customer)
    return customer
