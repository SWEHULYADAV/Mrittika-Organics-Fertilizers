from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.shipping.models import ShippingPincode, ShippingZone


@dataclass(frozen=True, slots=True)
class ShippingEstimate:
    serviceable: bool
    pincode: str
    zone_id: int | None = None
    zone_name: str = ""
    shipping_minor: int = 0
    cod_enabled: bool = False
    local_pickup_enabled: bool = False
    estimated_days_min: int = 0
    estimated_days_max: int = 0
    message: str = ""


def normalize_pincode(value: str) -> str:
    clean = re.sub(r"\D", "", value)
    if not re.fullmatch(r"\d{6}", clean):
        raise ValueError("Pincode must contain exactly 6 digits")
    return clean


def estimate_shipping(db: Session, *, pincode: str, subtotal_minor: int) -> ShippingEstimate:
    clean = normalize_pincode(pincode)
    row = db.scalar(
        select(ShippingPincode)
        .options(selectinload(ShippingPincode.zone))
        .where(ShippingPincode.pincode == clean, ShippingPincode.is_active.is_(True))
    )
    if not row or not row.zone or not row.zone.is_active:
        return ShippingEstimate(
            serviceable=False,
            pincode=clean,
            message="Online delivery is not configured for this pincode. Request a transport quote or contact support.",
        )
    zone = row.zone
    shipping_minor = max(zone.flat_rate_minor, 0)
    if zone.free_shipping_threshold_minor > 0 and subtotal_minor >= zone.free_shipping_threshold_minor:
        shipping_minor = 0
    return ShippingEstimate(
        serviceable=True,
        pincode=clean,
        zone_id=zone.id,
        zone_name=zone.name,
        shipping_minor=shipping_minor,
        cod_enabled=zone.cod_enabled,
        local_pickup_enabled=zone.local_pickup_enabled,
        estimated_days_min=max(zone.estimated_days_min, 1),
        estimated_days_max=max(zone.estimated_days_max, zone.estimated_days_min, 1),
        message=f"Delivery is normally estimated in {max(zone.estimated_days_min, 1)}–{max(zone.estimated_days_max, zone.estimated_days_min, 1)} business days.",
    )


def upsert_zone(
    db: Session,
    *,
    name: str,
    pincodes: list[str],
    flat_rate_minor: int,
    free_shipping_threshold_minor: int,
    cod_enabled: bool,
    local_pickup_enabled: bool,
    estimated_days_min: int,
    estimated_days_max: int,
    zone_id: int | None = None,
) -> ShippingZone:
    clean_name = name.strip()
    if len(clean_name) < 2:
        raise ValueError("Shipping zone name is required")
    if flat_rate_minor < 0 or free_shipping_threshold_minor < 0:
        raise ValueError("Shipping amounts cannot be negative")
    if estimated_days_min < 1 or estimated_days_max < estimated_days_min or estimated_days_max > 60:
        raise ValueError("Delivery-day range is invalid")
    normalized = sorted({normalize_pincode(value) for value in pincodes if value.strip()})
    if not normalized:
        raise ValueError("Add at least one serviceable pincode")
    conflicting = list(
        db.scalars(
            select(ShippingPincode).where(
                ShippingPincode.pincode.in_(normalized),
                ShippingPincode.zone_id != (zone_id or -1),
            )
        )
    )
    if conflicting:
        raise ValueError(f"Pincode {conflicting[0].pincode} already belongs to another zone")
    zone = db.get(ShippingZone, zone_id) if zone_id else None
    if not zone:
        zone = ShippingZone(name=clean_name)
        db.add(zone)
        db.flush()
    zone.name = clean_name
    zone.flat_rate_minor = flat_rate_minor
    zone.free_shipping_threshold_minor = free_shipping_threshold_minor
    zone.cod_enabled = cod_enabled
    zone.local_pickup_enabled = local_pickup_enabled
    zone.estimated_days_min = estimated_days_min
    zone.estimated_days_max = estimated_days_max
    existing = {entry.pincode: entry for entry in zone.pincodes}
    for pincode, entry in existing.items():
        if pincode not in normalized:
            zone.pincodes.remove(entry)
    for pincode in normalized:
        if pincode not in existing:
            zone.pincodes.append(ShippingPincode(pincode=pincode))
    db.flush()
    return zone
