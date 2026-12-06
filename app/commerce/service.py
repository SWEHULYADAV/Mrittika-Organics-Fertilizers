from __future__ import annotations

import re
import secrets
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.catalog.models import ProductVariant
from app.commerce.models import (
    Cart,
    CartItem,
    InventoryBatch,
    InventoryMovement,
    InventoryReservation,
    Order,
    OrderItem,
    OrderStatusHistory,
    PaymentEvent,
)
from app.core.config import get_settings
from app.notifications.service import enqueue_notification
from app.pricing.service import included_tax_minor
from app.shipping.service import ShippingEstimate

VALID_TRANSITIONS = {
    "confirmed": {"processing", "cancelled", "on_hold"},
    "processing": {"packed", "cancelled", "on_hold"},
    "packed": {"shipped", "cancelled"},
    "shipped": {"out_for_delivery", "delivered"},
    "out_for_delivery": {"delivered"},
    "delivered": {"return_requested"},
    "return_requested": {"returned", "delivered"},
    "returned": {"refund_pending"},
    "refund_pending": {"refunded"},
    "on_hold": {"confirmed", "processing", "cancelled"},
}


def get_or_create_cart(db: Session, token: str | None) -> Cart:
    cart = db.scalar(select(Cart).options(selectinload(Cart.items)).where(Cart.token == token)) if token else None
    if cart:
        return cart
    cart = Cart(token=secrets.token_urlsafe(24))
    db.add(cart)
    db.flush()
    return cart


def _locked_batch(db: Session, batch_id: int) -> InventoryBatch | None:
    """Re-read a batch row with FOR UPDATE so concurrent reservations serialise."""
    return db.scalar(select(InventoryBatch).where(InventoryBatch.id == batch_id).with_for_update())


def add_to_cart(db: Session, cart: Cart, variant_id: int, quantity: int) -> None:
    if quantity < 1 or quantity > 999:
        raise ValueError("Quantity must be between 1 and 999")
    variant = db.get(ProductVariant, variant_id)
    if not variant or not variant.is_active or variant.product.status != "published":
        raise ValueError("Variant is unavailable")
    item = db.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant_id))
    new_quantity = quantity + (item.quantity if item else 0)
    minimum = max(int(variant.minimum_order_quantity or 1), 1)
    if new_quantity > variant.maximum_order_quantity:
        raise ValueError(f"Maximum order quantity is {variant.maximum_order_quantity}")
    if new_quantity < minimum:
        raise ValueError(f"Minimum order quantity is {minimum}")
    if item:
        item.quantity = new_quantity
    else:
        db.add(CartItem(cart_id=cart.id, variant_id=variant_id, quantity=quantity))
    db.flush()


def update_cart_item(db: Session, cart: Cart, item_id: int, quantity: int) -> None:
    item = db.scalar(select(CartItem).where(CartItem.id == item_id, CartItem.cart_id == cart.id))
    if not item:
        raise ValueError("Cart item was not found")
    if quantity <= 0:
        db.delete(item)
        db.flush()
        return
    variant = db.get(ProductVariant, item.variant_id)
    if not variant or not variant.is_active:
        raise ValueError("Variant is unavailable")
    minimum = max(int(variant.minimum_order_quantity or 1), 1)
    if quantity > variant.maximum_order_quantity:
        raise ValueError(f"Maximum order quantity is {variant.maximum_order_quantity}")
    if quantity < minimum:
        raise ValueError(f"Minimum order quantity is {minimum}")
    item.quantity = quantity
    db.flush()


def cart_details(db: Session, cart: Cart) -> tuple[list[dict[str, object]], int]:
    rows: list[dict[str, object]] = []
    subtotal = 0
    items = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id).order_by(CartItem.id)).all()
    for item in items:
        variant = db.scalar(
            select(ProductVariant)
            .options(selectinload(ProductVariant.product))
            .where(ProductVariant.id == item.variant_id)
        )
        if not variant or not variant.is_active or variant.product.status != "published":
            continue
        line = variant.retail_price_minor * item.quantity
        subtotal += line
        rows.append(
            {
                "item": item,
                "variant": variant,
                "product": variant.product,
                "line_total_minor": line,
            }
        )
    return rows, subtotal


def reserve_inventory(
    db: Session,
    variant_id: int,
    quantity: int,
    order: Order,
    reference: str,
) -> None:
    batches = db.scalars(
        select(InventoryBatch)
        .where(
            InventoryBatch.variant_id == variant_id,
            InventoryBatch.state == "available",
            or_(InventoryBatch.expiry_date == "", InventoryBatch.expiry_date >= date.today().isoformat()),
        )
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .with_for_update()
    ).all()
    remaining = quantity
    for batch in batches:
        usable = max(batch.available_quantity - batch.reserved_quantity, 0)
        take = min(usable, remaining)
        if take:
            batch.reserved_quantity += take
            db.add(
                InventoryReservation(
                    order_id=order.id,
                    batch_id=batch.id,
                    variant_id=variant_id,
                    quantity=take,
                    state="reserved",
                )
            )
            db.add(
                InventoryMovement(
                    batch_id=batch.id,
                    movement_type="reservation",
                    delta=-take,
                    reference=reference,
                )
            )
            remaining -= take
        if remaining == 0:
            break
    if remaining:
        raise ValueError("Insufficient inventory for the selected quantity")


def release_order_reservations(db: Session, order: Order, *, reason: str) -> None:
    now = datetime.now(UTC)
    reservations = db.scalars(
        select(InventoryReservation)
        .where(InventoryReservation.order_id == order.id, InventoryReservation.state == "reserved")
        .with_for_update()
    ).all()
    for reservation in reservations:
        batch = _locked_batch(db, reservation.batch_id)
        if not batch:
            continue
        batch.reserved_quantity = max(batch.reserved_quantity - reservation.quantity, 0)
        reservation.state = "released"
        reservation.released_at = now
        db.add(
            InventoryMovement(
                batch_id=batch.id,
                movement_type="reservation_release",
                delta=reservation.quantity,
                reference=f"{order.order_number}: {reason}"[:200],
            )
        )


def commit_order_reservations(db: Session, order: Order) -> None:
    now = datetime.now(UTC)
    reservations = db.scalars(
        select(InventoryReservation)
        .where(InventoryReservation.order_id == order.id, InventoryReservation.state == "reserved")
        .with_for_update()
    ).all()
    for reservation in reservations:
        batch = _locked_batch(db, reservation.batch_id)
        if not batch:
            continue
        if batch.reserved_quantity < reservation.quantity or batch.available_quantity < reservation.quantity:
            raise ValueError("Inventory reservation is inconsistent")
        batch.reserved_quantity -= reservation.quantity
        batch.available_quantity -= reservation.quantity
        reservation.state = "committed"
        reservation.committed_at = now
        db.add(
            InventoryMovement(
                batch_id=batch.id,
                movement_type="sale_commit",
                delta=-reservation.quantity,
                reference=order.order_number,
            )
        )


def restore_committed_inventory(db: Session, order: Order, *, reason: str) -> None:
    now = datetime.now(UTC)
    reservations = db.scalars(
        select(InventoryReservation)
        .where(InventoryReservation.order_id == order.id, InventoryReservation.state == "committed")
        .with_for_update()
    ).all()
    for reservation in reservations:
        batch = _locked_batch(db, reservation.batch_id)
        if not batch:
            continue
        batch.available_quantity += reservation.quantity
        reservation.state = "restored"
        reservation.released_at = now
        db.add(
            InventoryMovement(
                batch_id=batch.id,
                movement_type="sale_restore",
                delta=reservation.quantity,
                reference=f"{order.order_number}: {reason}"[:200],
            )
        )


def _validate_checkout(
    *,
    customer_name: str,
    phone: str,
    address: str,
    city: str,
    district: str,
    pincode: str,
    state: str = "Karnataka",
) -> None:
    if len(customer_name.strip()) < 2:
        raise ValueError("Enter the customer's full name")
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 10 or len(digits) > 13:
        raise ValueError("Enter a valid mobile number")
    if len(address.strip()) < 10:
        raise ValueError("Enter a complete delivery address")
    if len(city.strip()) < 2 or len(district.strip()) < 2:
        raise ValueError("Enter city and district")
    if not re.fullmatch(r"\d{6}", pincode.strip()):
        raise ValueError("Pincode must contain exactly 6 digits")


def _digits_only(value: str) -> str:
    return re.sub(r"\D", "", value)


def create_retail_order(
    db: Session,
    cart: Cart,
    *,
    customer_name: str,
    phone: str,
    alternate_phone: str | None,
    email: str | None,
    address: str,
    city: str,
    district: str,
    pincode: str,
    delivery_notes: str,
    payment_method: str,
    state: str = "Karnataka",
    customer_gstin: str = "",
    payment_reference: str | None = None,
    shipping: ShippingEstimate | None = None,
    notification_recipient: str = "",
) -> Order:
    if payment_method not in {"cod", "manual_upi"}:
        raise ValueError("Unsupported payment method")
    normalized_customer_gstin = customer_gstin.strip().upper()
    if normalized_customer_gstin and not re.fullmatch(
        r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", normalized_customer_gstin
    ):
        raise ValueError("Customer GSTIN must be a valid 15-character Indian GSTIN")
    _validate_checkout(
        customer_name=customer_name,
        phone=phone,
        address=address,
        city=city,
        district=district,
        pincode=pincode,
    )
    rows, subtotal = cart_details(db, cart)
    if not rows:
        raise ValueError("Cart is empty")
    for row in rows:
        variant = row["variant"]
        quantity = int(row["item"].quantity)
        minimum = max(int(variant.minimum_order_quantity or 1), 1)
        if quantity < minimum or quantity > variant.maximum_order_quantity:
            raise ValueError(
                f"Quantity for {variant.product.name} ({variant.label}) must be between "
                f"{minimum} and {variant.maximum_order_quantity}"
            )
    if shipping:
        if not shipping.serviceable or shipping.pincode != pincode.strip():
            raise ValueError("Shipping estimate does not match the delivery address")
        if shipping.shipping_minor < 0:
            raise ValueError("Shipping amount cannot be negative")
        if payment_method == "cod" and not shipping.cod_enabled:
            raise ValueError("Cash on delivery is unavailable for this pincode")
    now = datetime.now(UTC)
    order_number = f"ORD-{now:%Y%m%d}-{secrets.token_hex(3).upper()}"
    order = Order(
        order_number=order_number,
        tracking_token=secrets.token_urlsafe(24),
        customer_name=customer_name.strip(),
        phone=phone.strip(),
        phone_digits=_digits_only(phone)[:20],
        alternate_phone=(alternate_phone or "").strip() or None,
        email=(email or "").strip().lower() or None,
        customer_gstin=normalized_customer_gstin,
        address=address.strip(),
        city=city.strip(),
        district=district.strip(),
        state=state.strip(),
        pincode=pincode.strip(),
        delivery_notes=delivery_notes.strip()[:500],
        payment_method=payment_method,
        payment_status="pending",
        payment_reference=(payment_reference or "").strip()[:120] or None,
        status="confirmed" if payment_method == "cod" else "on_hold",
        subtotal_minor=subtotal,
        shipping_minor=shipping.shipping_minor if shipping else 0,
        tax_minor=0,
        shipping_zone_id=shipping.zone_id if shipping else None,
        estimated_delivery_min=shipping.estimated_days_min if shipping else None,
        estimated_delivery_max=shipping.estimated_days_max if shipping else None,
        total_minor=subtotal + (shipping.shipping_minor if shipping else 0),
        consent_at=now,
    )
    db.add(order)
    db.flush()
    for row in rows:
        variant = row["variant"]
        item = row["item"]
        reserve_inventory(db, variant.id, item.quantity, order, order.order_number)
        line_total = variant.retail_price_minor * item.quantity
        rate = max(int(variant.product.gst_rate_basis_points or 0), 0)
        included_tax = included_tax_minor(line_total, rate)
        order.tax_minor += included_tax
        order.items.append(
            OrderItem(
                variant_id=variant.id,
                product_name=variant.product.name,
                sku=variant.sku,
                variant_label=variant.label,
                quantity=item.quantity,
                unit_price_minor=variant.retail_price_minor,
                line_total_minor=line_total,
                hsn_code=variant.product.hsn_code,
                tax_rate_basis_points=rate,
                tax_minor=included_tax,
            )
        )
    initial_status = "confirmed" if payment_method == "cod" else "on_hold"
    order.histories.append(
        OrderStatusHistory(
            from_status="checkout",
            to_status=initial_status,
            note="COD order placed" if payment_method == "cod" else "Awaiting manual UPI verification",
        )
    )
    if payment_method == "manual_upi":
        order.payment_events.append(
            PaymentEvent(
                event_type="manual_upi_submitted",
                reference=order.payment_reference or "",
                amount_minor=order.total_minor,
                is_verified=False,
            )
        )
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    enqueue_notification(
        db,
        event_type="order_placed",
        recipient=(email or notification_recipient or "admin"),
        channel="email" if email else "admin",
        payload={
            "order_number": order.order_number,
            "total_minor": order.total_minor,
            "payment_method": payment_method,
        },
    )
    db.flush()
    return order


def create_cod_order(
    db: Session,
    cart: Cart,
    *,
    customer_name: str,
    phone: str,
    email: str | None,
    address: str,
    pincode: str,
) -> Order:
    """Backward-compatible wrapper retained for existing integrations and tests."""
    return create_retail_order(
        db,
        cart,
        customer_name=customer_name,
        phone=phone,
        alternate_phone=None,
        email=email,
        address=address,
        city="Local",
        district="Karnataka",
        pincode=pincode,
        delivery_notes="",
        payment_method="cod",
    )


MANUALLY_VERIFIED_PAYMENT_METHODS = {"manual_upi", "bank_transfer"}


def verify_manual_payment(
    db: Session,
    order: Order,
    *,
    actor_id: int | None,
    reference: str,
) -> None:
    if order.payment_method not in MANUALLY_VERIFIED_PAYMENT_METHODS:
        raise ValueError("Order does not use a manually verified payment method")
    if order.payment_status == "paid":
        raise ValueError("Payment is already verified")
    normalized_reference = reference.strip().upper()[:120]
    if len(normalized_reference) < 4:
        raise ValueError("A payment reference is required")
    duplicate_order_id = db.scalar(
        select(PaymentEvent.order_id).where(
            PaymentEvent.is_verified.is_(True),
            func.lower(PaymentEvent.reference) == normalized_reference.lower(),
            PaymentEvent.order_id != order.id,
        )
    )
    if duplicate_order_id is not None:
        raise ValueError("This payment reference is already verified for another order")
    now = datetime.now(UTC)
    order.payment_status = "paid"
    order.payment_reference = normalized_reference
    order.payment_verified_at = now
    order.payment_verified_by = actor_id
    order.payment_events.append(
        PaymentEvent(
            event_type=f"{order.payment_method}_verified",
            reference=order.payment_reference,
            amount_minor=order.total_minor,
            actor_id=actor_id,
            is_verified=True,
        )
    )
    if order.status == "on_hold":
        transition_order(db, order, "confirmed", "Manual UPI payment verified")


def transition_order(db: Session, order: Order, to_status: str, note: str = "") -> None:
    allowed = VALID_TRANSITIONS.get(order.status, set())
    if to_status not in allowed:
        raise ValueError(f"Invalid transition from {order.status} to {to_status}")
    before = order.status
    if to_status == "packed":
        commit_order_reservations(db, order)
    elif to_status == "cancelled":
        reserved = any(r.state == "reserved" for r in order.reservations)
        committed = any(r.state == "committed" for r in order.reservations)
        if reserved:
            release_order_reservations(db, order, reason=note or "Order cancelled")
        if committed:
            restore_committed_inventory(db, order, reason=note or "Order cancelled after packing")
    order.status = to_status
    if to_status == "delivered" and order.payment_method == "cod" and order.payment_status != "paid":
        # Cash is collected at the doorstep; reflect collection on the money trail.
        now = datetime.now(UTC)
        order.payment_status = "paid"
        order.payment_verified_at = now
        order.payment_events.append(
            PaymentEvent(
                event_type="cod_collected",
                reference=order.order_number,
                amount_minor=order.total_minor,
                is_verified=True,
            )
        )
    if to_status == "refunded" and order.payment_status == "paid":
        # Closing the loop on returns: mark the money side as settled.
        order.payment_status = "refunded"
        order.payment_events.append(
            PaymentEvent(
                event_type="refund_issued",
                reference=order.order_number,
                amount_minor=order.total_minor,
                is_verified=True,
            )
        )
    order.histories.append(OrderStatusHistory(from_status=before, to_status=to_status, note=note.strip()[:500]))
    if order.email:
        enqueue_notification(
            db,
            event_type="order_status_updated",
            recipient=order.email,
            channel="email",
            payload={"order_number": order.order_number, "status": to_status, "note": note.strip()[:500]},
        )


def update_shipment_tracking(
    db: Session,
    order: Order,
    *,
    carrier_name: str,
    tracking_number: str,
    tracking_url: str,
) -> None:
    carrier = carrier_name.strip()
    number = tracking_number.strip().upper()
    url = tracking_url.strip()
    if len(carrier) < 2 or len(carrier) > 120:
        raise ValueError("Enter a valid courier or carrier name")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{2,159}", number):
        raise ValueError("Tracking number contains unsupported characters")
    if url:
        parsed = urlparse(url)
        allowed_schemes = {"https"} if get_settings().app_env == "production" else {"https", "http"}
        if parsed.scheme not in allowed_schemes or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("Tracking URL must be a complete public HTTP or HTTPS URL")
    order.carrier_name = carrier[:120]
    order.tracking_number = number[:160]
    order.tracking_url = url[:1000]
    if order.email:
        enqueue_notification(
            db,
            event_type="shipment_tracking_added",
            recipient=order.email,
            channel="email",
            payload={
                "order_number": order.order_number,
                "carrier_name": order.carrier_name,
                "tracking_number": order.tracking_number,
                "tracking_url": order.tracking_url,
            },
        )


def cancel_stale_unpaid_orders(db: Session, *, older_than_hours: int = 48) -> int:
    """Auto-cancel long-pending manual-UPI holds so their stock returns to the pool.

    Only orders still awaiting payment verification (on_hold, payment pending)
    are touched; COD and verified orders are never affected. Returns the count
    of cancelled orders; caller is responsible for commit.
    """
    cutoff = datetime.now(UTC) - timedelta(hours=max(1, older_than_hours))
    stale = db.scalars(
        select(Order)
        .options(selectinload(Order.reservations), selectinload(Order.histories))
        .where(
            Order.status == "on_hold",
            Order.payment_status == "pending",
            Order.created_at < cutoff,
        )
        .limit(200)
    ).all()
    cancelled = 0
    for order in stale:
        try:
            transition_order(db, order, "cancelled", "Auto-cancelled: payment not verified within the holding window")
        except ValueError:
            continue
        cancelled += 1
    return cancelled
