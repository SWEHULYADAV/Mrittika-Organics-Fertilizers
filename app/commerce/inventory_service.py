import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import ProductVariant
from app.commerce.models import InventoryBatch, InventoryMovement

SELLABLE_STATES = {"available"}
ALLOWED_STATES = {"available", "quarantined", "lab_hold", "recalled", "expired", "damaged"}


def _parse_optional_date(value: str, label: str) -> date | None:
    if not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{label} must be a valid date") from exc


def create_inventory_batch(
    db: Session,
    *,
    variant_id: int,
    batch_code: str,
    opening_quantity: int,
    manufacturing_date: str = "",
    expiry_date: str = "",
    reference: str,
) -> InventoryBatch:
    code = batch_code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{2,99}", code):
        raise ValueError("Batch code must be 3 to 100 letters, numbers, dots, slashes, underscores or hyphens")
    if opening_quantity < 0 or opening_quantity > 1_000_000_000:
        raise ValueError("Opening quantity is outside the supported range")
    if not db.get(ProductVariant, variant_id):
        raise ValueError("Variant was not found")
    if db.scalar(select(InventoryBatch.id).where(InventoryBatch.batch_code == code)):
        raise ValueError("Batch code already exists")
    manufactured = _parse_optional_date(manufacturing_date, "Manufacturing date")
    expires = _parse_optional_date(expiry_date, "Expiry date")
    if manufactured and expires and expires < manufactured:
        raise ValueError("Expiry date cannot be before manufacturing date")
    if manufactured and manufactured > date.today():
        raise ValueError("Manufacturing date cannot be in the future")
    if expires and expires < date.today():
        raise ValueError("An already expired batch cannot be added as available stock")
    batch = InventoryBatch(
        variant_id=variant_id,
        batch_code=code,
        available_quantity=opening_quantity,
        state="available",
        manufacturing_date=manufactured.isoformat() if manufactured else "",
        expiry_date=expires.isoformat() if expires else "",
    )
    db.add(batch)
    db.flush()
    db.add(
        InventoryMovement(
            batch_id=batch.id,
            movement_type="opening_stock",
            delta=opening_quantity,
            reference=reference[:200],
        )
    )
    return batch


def adjust_inventory(
    db: Session,
    batch: InventoryBatch,
    *,
    delta: int,
    reason: str,
    reference: str,
) -> None:
    if delta == 0:
        raise ValueError("Adjustment cannot be zero")
    if not reason.strip():
        raise ValueError("A reason is required")
    # Re-read under row lock so adjustments serialise against reserve/commit/release.
    locked = db.scalar(select(InventoryBatch).where(InventoryBatch.id == batch.id).with_for_update())
    if locked is None:
        raise ValueError("Batch was not found")
    new_total = locked.available_quantity + delta
    if new_total < 0:
        raise ValueError("Inventory cannot become negative")
    if new_total < locked.reserved_quantity:
        raise ValueError("Adjustment would reduce physical stock below reserved quantity")
    locked.available_quantity = new_total
    batch.available_quantity = locked.available_quantity
    db.add(
        InventoryMovement(
            batch_id=locked.id,
            movement_type="adjustment",
            delta=delta,
            reference=f"{reference}: {reason.strip()}"[:200],
        )
    )


def set_batch_state(
    db: Session,
    batch: InventoryBatch,
    *,
    state: str,
    reason: str,
    reference: str,
) -> None:
    if state not in ALLOWED_STATES:
        raise ValueError("Unsupported batch state")
    if not reason.strip():
        raise ValueError("A reason is required")
    before = batch.state
    if before == state:
        raise ValueError("Batch is already in this state")
    if state != "available" and batch.reserved_quantity > 0:
        raise ValueError("Release or fulfil reserved orders before blocking this batch")
    if state == "available" and batch.expiry_date:
        expiry = _parse_optional_date(batch.expiry_date, "Expiry date")
        if expiry and expiry < date.today():
            raise ValueError("Expired inventory cannot be made available")
    batch.state = state
    db.add(
        InventoryMovement(
            batch_id=batch.id,
            movement_type="state_change",
            delta=0,
            reference=f"{reference}: {before}->{state}; {reason.strip()}"[:200],
        )
    )
