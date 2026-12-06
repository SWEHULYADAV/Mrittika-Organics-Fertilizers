from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.commerce.models import Invoice, InvoiceCounter, Order
from app.settings.service import invoice_configuration_ready

_IST = timezone(timedelta(hours=5, minutes=30))

GST_STATE_CODES = {
    "jammu and kashmir": "01",
    "himachal pradesh": "02",
    "punjab": "03",
    "chandigarh": "04",
    "uttarakhand": "05",
    "haryana": "06",
    "delhi": "07",
    "rajasthan": "08",
    "uttar pradesh": "09",
    "bihar": "10",
    "sikkim": "11",
    "arunachal pradesh": "12",
    "nagaland": "13",
    "manipur": "14",
    "mizoram": "15",
    "tripura": "16",
    "meghalaya": "17",
    "assam": "18",
    "west bengal": "19",
    "jharkhand": "20",
    "odisha": "21",
    "chhattisgarh": "22",
    "madhya pradesh": "23",
    "gujarat": "24",
    "dadra and nagar haveli and daman and diu": "26",
    "maharashtra": "27",
    "andhra pradesh": "37",
    "karnataka": "29",
    "goa": "30",
    "lakshadweep": "31",
    "kerala": "32",
    "tamil nadu": "33",
    "puducherry": "34",
    "andaman and nicobar islands": "35",
    "telangana": "36",
    "ladakh": "38",
}


def _financial_year(value: datetime | None) -> str:
    current = value or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    local = current.astimezone(_IST)
    start = local.year if local.month >= 4 else local.year - 1
    return f"{str(start)[-2:]}-{str(start + 1)[-2:]}"


def _allocate_tax_invoice_number(db: Session, order: Order, site: dict[str, object]) -> str:
    """Allocate a gap-free per-FY sequential number under a row lock on the counter row."""
    prefix = str(site.get("invoice_prefix") or "INV").strip().upper()
    series_key = f"{prefix}/{_financial_year(order.created_at)}"[:30]

    def _locked_counter() -> InvoiceCounter | None:
        return db.scalar(select(InvoiceCounter).where(InvoiceCounter.series_key == series_key).with_for_update())

    counter = _locked_counter()
    if counter is None:
        # Two transactions can race to create a brand-new FY counter row. Lose
        # the race inside a SAVEPOINT: rolling back only the counter insert
        # keeps the caller's outer transaction (the freshly written order!)
        # intact, unlike a full session rollback.
        try:
            with db.begin_nested():
                db.add(InvoiceCounter(series_key=series_key, last_number=0))
                db.flush()
        except IntegrityError:
            # Another transaction created the row first; lock theirs instead
            # via the re-select below.
            counter = None
        counter = counter or _locked_counter()
        if counter is None:
            raise RuntimeError(f"Invoice counter row for {series_key} could not be created or found")
    counter.last_number += 1
    return f"{series_key}/{counter.last_number:05d}"


def _tax_snapshot(order: Order, *, seller_code: str, recipient_code: str) -> dict[str, object]:
    interstate = seller_code != recipient_code
    lines: list[dict[str, object]] = []
    cgst = sgst = igst = 0
    taxable_total = 0
    for item in order.items:
        taxable = item.line_total_minor - item.tax_minor
        taxable_total += taxable
        line_igst = item.tax_minor if interstate else 0
        line_cgst = 0 if interstate else item.tax_minor // 2
        line_sgst = 0 if interstate else item.tax_minor - line_cgst
        cgst += line_cgst
        sgst += line_sgst
        igst += line_igst
        lines.append(
            {
                "description": item.product_name,
                "variant": item.variant_label,
                "sku": item.sku,
                "hsn_code": item.hsn_code,
                "quantity": item.quantity,
                "unit": "Nos",
                "unit_price_minor": item.unit_price_minor,
                "gross_minor": item.line_total_minor,
                "taxable_minor": taxable,
                "tax_rate_basis_points": item.tax_rate_basis_points,
                "cgst_minor": line_cgst,
                "sgst_minor": line_sgst,
                "igst_minor": line_igst,
            }
        )
    return {
        "supply_type": "interstate" if interstate else "intrastate",
        "taxable_minor": taxable_total,
        "cgst_minor": cgst,
        "sgst_minor": sgst,
        "igst_minor": igst,
        "lines": lines,
    }


def create_order_document(
    db: Session, order: Order, *, site: dict[str, object], document_type: str | None = None
) -> Invoice:
    existing = db.scalar(select(Invoice).where(Invoice.order_id == order.id))
    if existing:
        return existing
    recipient_state = (order.state or "").strip()
    recipient_code = GST_STATE_CODES.get(recipient_state.casefold(), "")
    seller_code = str(site.get("supplier_state_code") or "").strip()
    tax_invoice_ready = invoice_configuration_ready(site) and bool(recipient_code)
    resolved_type = document_type or ("tax_invoice" if tax_invoice_ready else "order_summary")
    document_number = (
        _allocate_tax_invoice_number(db, order, site)
        if resolved_type == "tax_invoice"
        else f"ORDOC-{order.order_number.removeprefix('ORD-')}"[:50]
    )
    seller = {
        key: site.get(key, "")
        for key in (
            "brand_name",
            "legal_business_name",
            "business_address",
            "city",
            "district",
            "state",
            "pincode",
            "supplier_state_code",
            "primary_email",
            "primary_phone",
            "gstin",
            "invoice_logo_url",
            "authorized_signatory",
            "invoice_terms",
            "bank_details",
            "reverse_charge_applicable",
        )
    }
    customer = {
        "name": order.customer_name,
        "phone": order.phone,
        "email": order.email or "",
        "gstin": order.customer_gstin,
        "address": order.address,
        "city": order.city,
        "district": order.district,
        "state": recipient_state,
        "state_code": recipient_code,
        "pincode": order.pincode,
    }
    tax = _tax_snapshot(order, seller_code=seller_code, recipient_code=recipient_code or seller_code)
    totals = {
        "subtotal_minor": order.subtotal_minor,
        "tax_minor": order.tax_minor,
        "shipping_minor": order.shipping_minor,
        "total_minor": order.total_minor,
        "prices_include_tax": True,
        **tax,
    }
    row = Invoice(
        order_id=order.id,
        document_number=document_number,
        document_type=resolved_type,
        seller_snapshot=seller,
        customer_snapshot=customer,
        totals_snapshot=totals,
    )
    db.add(row)
    db.flush()
    return row


def get_or_create_order_document(
    db: Session, order: Order, *, site: dict[str, object], document_type: str | None = None
) -> Invoice:
    """Race-safe lazy allocation for read-only public views.

    Checkout normally allocates the document inside the order transaction; this
    wrapper only serves legacy/wholesale orders and survives two concurrent
    first-views without a unique-constraint 500.
    """
    existing = db.scalar(select(Invoice).where(Invoice.order_id == order.id))
    if existing:
        return existing
    try:
        row = create_order_document(db, order, site=site, document_type=document_type)
        db.commit()
        return row
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Invoice).where(Invoice.order_id == order.id))
        if existing:
            return existing
        raise
