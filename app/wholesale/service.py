from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.catalog.models import ProductVariant
from app.commerce.models import Order, OrderItem, OrderStatusHistory
from app.commerce.service import reserve_inventory
from app.core.security import hash_password, verify_password
from app.wholesale.models import (
    WholesaleAccount,
    WholesaleApplication,
    WholesaleQuote,
    WholesaleQuoteItem,
    WholesaleSetupToken,
)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def approve_application(db: Session, application: WholesaleApplication) -> str:
    if application.approved:
        raise ValueError("Application is already approved")
    if not application.email:
        raise ValueError("A verified email is required before approval")
    existing = db.scalar(select(WholesaleAccount).where(WholesaleAccount.email == application.email.lower()))
    if existing:
        raise ValueError("A wholesale account already uses this email")

    account = WholesaleAccount(
        application_id=application.id,
        business_name=application.business_name,
        contact_name=application.contact_name,
        email=application.email.lower(),
        phone=application.phone,
        status="setup_pending",
    )
    db.add(account)
    db.flush()

    raw_token = secrets.token_urlsafe(48)
    db.add(
        WholesaleSetupToken(
            account_id=account.id,
            token_hash=_token_hash(raw_token),
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
    )
    application.approved = True
    application.status = "approved"
    return raw_token


def set_initial_password(db: Session, raw_token: str, password: str) -> WholesaleAccount:
    now = datetime.now(UTC)
    token = db.scalar(
        select(WholesaleSetupToken).where(
            WholesaleSetupToken.token_hash == _token_hash(raw_token),
            WholesaleSetupToken.used_at.is_(None),
            WholesaleSetupToken.expires_at > now,
        )
    )
    if not token:
        raise ValueError("Setup link is invalid or expired")
    account = db.get(WholesaleAccount, token.account_id)
    if not account or not account.is_active:
        raise ValueError("Wholesale account is unavailable")
    account.password_hash = hash_password(password)
    account.status = "active"
    token.used_at = now
    return account


def authenticate_wholesale(db: Session, email: str, password: str) -> WholesaleAccount | None:
    account = db.scalar(select(WholesaleAccount).where(WholesaleAccount.email == email.lower().strip()))
    if (
        not account
        or not account.is_active
        or account.status != "active"
        or not account.password_hash
        or not verify_password(account.password_hash, password)
    ):
        return None
    return account


def require_wholesale(request: Request, db: Session) -> WholesaleAccount:
    account_id = request.session.get("wholesale_account_id")
    if not account_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wholesale login required")
    account = db.get(WholesaleAccount, int(account_id))
    if not account or not account.is_active or account.status != "active":
        request.session.pop("wholesale_account_id", None)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wholesale login required")
    return account


def create_quote(
    db: Session,
    account: WholesaleAccount,
    *,
    variant_id: int,
    quantity: int,
    notes: str = "",
) -> WholesaleQuote:
    if quantity < 1 or quantity > 100_000:
        raise ValueError("Invalid wholesale quantity")
    variant = db.scalar(
        select(ProductVariant)
        .options(selectinload(ProductVariant.product))
        .where(ProductVariant.id == variant_id, ProductVariant.is_active.is_(True))
    )
    if not variant or variant.wholesale_price_minor is None:
        raise ValueError("This variant is not enabled for wholesale")
    if quantity < variant.minimum_order_quantity:
        raise ValueError(f"Minimum order quantity is {variant.minimum_order_quantity}")

    quote_number = f"Q-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(3).upper()}"
    line_total = variant.wholesale_price_minor * quantity
    quote = WholesaleQuote(
        quote_number=quote_number,
        account_id=account.id,
        status="submitted",
        subtotal_minor=line_total,
        notes=notes.strip(),
        expires_at=datetime.now(UTC) + timedelta(days=14),
    )
    quote.items.append(
        WholesaleQuoteItem(
            variant_id=variant.id,
            product_name=variant.product.name,
            sku=variant.sku,
            variant_label=variant.label,
            quantity=quantity,
            unit_price_minor=variant.wholesale_price_minor,
            line_total_minor=line_total,
        )
    )
    db.add(quote)
    db.flush()
    return quote


def convert_quote_to_order(db: Session, quote: WholesaleQuote) -> Order:
    if quote.status != "submitted" or quote.converted_order_id:
        raise ValueError("Quote cannot be converted")
    if quote.expires_at:
        now = datetime.now(UTC)
        if quote.expires_at.tzinfo is None:
            now = now.replace(tzinfo=None)
        if quote.expires_at < now:
            raise ValueError("Quote has expired")

    account = db.get(WholesaleAccount, quote.account_id)
    if not account or not account.is_active:
        raise ValueError("Wholesale account is unavailable")

    order_number = f"WORD-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(3).upper()}"
    order = Order(
        order_number=order_number,
        tracking_token=secrets.token_urlsafe(24),
        customer_name=account.business_name,
        phone=account.phone,
        phone_digits=re.sub(r"\D", "", account.phone)[:20],
        email=account.email,
        address="Wholesale delivery address pending confirmation",
        pincode="000000",
        payment_method="bank_transfer",
        payment_status="pending",
        status="on_hold",
        subtotal_minor=quote.subtotal_minor,
        shipping_minor=0,
        total_minor=quote.subtotal_minor,
        channel="wholesale",
        wholesale_account_id=account.id,
    )
    db.add(order)
    db.flush()

    for item in quote.items:
        reserve_inventory(db, item.variant_id, item.quantity, order, order.order_number)
        order.items.append(
            OrderItem(
                variant_id=item.variant_id,
                product_name=item.product_name,
                sku=item.sku,
                variant_label=item.variant_label,
                quantity=item.quantity,
                unit_price_minor=item.unit_price_minor,
                line_total_minor=item.line_total_minor,
            )
        )
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status="quote",
            to_status="on_hold",
            note=f"Converted from {quote.quote_number}; delivery and freight require confirmation",
        )
    )
    quote.status = "converted"
    quote.converted_order_id = order.id
    db.flush()
    return order
