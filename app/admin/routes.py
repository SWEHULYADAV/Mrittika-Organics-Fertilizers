from __future__ import annotations

import json
import logging
import re
from csv import writer
from datetime import date, timedelta
from io import StringIO

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.ai.models import AIKnowledgeSource
from app.auth.mfa import (
    consume_recovery_code,
    decrypt_secret,
    encrypt_secret,
    generate_recovery_codes,
    generate_totp_secret,
    provisioning_uri,
    verify_totp,
)
from app.auth.models import AdminUser, AuditLog
from app.auth.service import (
    ROLE_PERMISSIONS,
    audit,
    authenticate,
    login_is_rate_limited,
    record_login_attempt,
    require_permission,
)
from app.catalog.models import Category, Product, ProductVariant
from app.catalog.service import (
    add_variant,
    create_category,
    create_product,
    list_categories,
    product_listing_issues,
    set_product_status,
    update_category,
    update_variant,
)
from app.commerce.inventory_service import adjust_inventory, create_inventory_batch, set_batch_state
from app.commerce.models import CartItem, InventoryBatch, InventoryMovement, Order, OrderItem
from app.commerce.service import (
    VALID_TRANSITIONS,
    cancel_stale_unpaid_orders,
    transition_order,
    update_shipment_tracking,
    verify_manual_payment,
)
from app.content.models import ContactEnquiry, ContentPage
from app.content.service import upsert_content_page
from app.core.config import get_settings
from app.core.security import ensure_csrf, ensure_session_csrf, hash_password, rotate_session, verify_password
from app.database.session import get_db
from app.lab.files import resolve_private_file, store_private_pdf
from app.lab.models import LabBatch, LabReport
from app.lab.service import add_report, create_batch, publish_report
from app.media.service import resolve_product_image, store_product_image_upload
from app.notifications.models import NotificationOutbox
from app.pricing.service import parse_rupees_to_minor
from app.routes import lab_gallery_from_site
from app.settings.service import (
    DEFAULT_FLAGS,
    feature_enabled,
    get_public_settings,
    set_feature_flag,
    set_setting,
    validate_gstin,
    validate_phone_list,
    validate_public_url,
    validate_theme_palette,
)
from app.shipping.models import ShippingZone
from app.shipping.service import upsert_zone
from app.web import template_context, templates
from app.wholesale.models import WholesaleAccount, WholesaleApplication, WholesaleQuote
from app.wholesale.service import approve_application, convert_quote_to_order

router = APIRouter(prefix="/admin", tags=["admin"])
logger = logging.getLogger(__name__)

_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: object) -> object:
    """Neutralise CSV/formula injection: a cell that opens a spreadsheet formula
    (=, +, -, @, or leading tab/CR) gets a leading apostrophe so Excel/Sheets
    treat it as text instead of executing it. Only applies to strings."""
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_TRIGGERS):
        return "'" + value
    return value


ADMIN_LIST_LIMIT = 500


def _parse_percentage_to_basis_points(value: str) -> int:
    from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

    clean = value.strip() or "0"
    try:
        percent = Decimal(clean)
    except InvalidOperation as exc:
        raise ValueError("Tax rate must be a valid percentage") from exc
    if percent < 0 or percent > 100:
        raise ValueError("Tax rate must be between 0 and 100")
    return int((percent * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trust_proxy_headers:
        # Right-most XFF hop is appended by our own proxy; left-most is client-controlled.
        forwarded = [hop.strip() for hop in request.headers.get("x-forwarded-for", "").split(",") if hop.strip()]
        if forwarded:
            return forwarded[-1][:64]
    return (request.client.host if request.client else "unknown")[:64]


def _flash(request: Request, message: str, level: str = "success") -> None:
    request.session["flash"] = {"message": message[:500], "level": level}


def _pop_flash(request: Request) -> dict[str, str] | None:
    value = request.session.pop("flash", None)
    return value if isinstance(value, dict) else None


def _dashboard_metrics(db: Session) -> tuple[dict[str, int], list[str], list[int], list[int]]:
    today = date.today()
    start = today - timedelta(days=6)
    labels = [(start + timedelta(days=index)).strftime("%d %b") for index in range(7)]
    revenue_condition = or_(Order.payment_status == "paid", Order.payment_method == "cod")
    daily_rows = db.execute(
        select(
            func.date(Order.created_at).label("day"),
            func.count(Order.id).label("orders"),
            func.sum(case((revenue_condition, Order.total_minor), else_=0)).label("revenue"),
        )
        .where(func.date(Order.created_at) >= start.isoformat())
        .group_by(func.date(Order.created_at))
    ).all()
    by_day: dict[str, tuple[int, int]] = {}
    for row in daily_rows:
        key = str(row.day)[:10]
        by_day[key] = (int(row.orders), int(row.revenue or 0))
    order_counts = [0] * 7
    revenue_minor = [0] * 7
    for index in range(7):
        counts = by_day.get((start + timedelta(days=index)).isoformat())
        if counts:
            order_counts[index], revenue_minor[index] = counts

    metrics = {
        "products": db.scalar(select(func.count(Product.id)).where(Product.status == "published")) or 0,
        "orders": db.scalar(select(func.count(Order.id))) or 0,
        "pending_orders": db.scalar(
            select(func.count(Order.id)).where(Order.status.in_(["confirmed", "processing", "packed", "on_hold"]))
        )
        or 0,
        "revenue_minor": db.scalar(select(func.sum(case((revenue_condition, Order.total_minor), else_=0)))) or 0,
        "wholesale": db.scalar(
            select(func.count(WholesaleApplication.id)).where(WholesaleApplication.status == "pending")
        )
        or 0,
        "lab_drafts": db.scalar(select(func.count(LabReport.id)).where(LabReport.is_published.is_(False))) or 0,
        "new_enquiries": db.scalar(select(func.count(ContactEnquiry.id)).where(ContactEnquiry.status == "new")) or 0,
        "pending_notifications": db.scalar(
            select(func.count(NotificationOutbox.id)).where(NotificationOutbox.state == "pending")
        )
        or 0,
        "low_stock": db.scalar(
            select(func.count(InventoryBatch.id)).where(
                InventoryBatch.state == "available",
                (InventoryBatch.available_quantity - InventoryBatch.reserved_quantity) <= 5,
            )
        )
        or 0,
    }
    return metrics, labels, order_counts, revenue_minor


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, db: Session = Depends(get_db)):
    if request.session.get("admin_user_id"):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(
        request,
        "admin/login.html",
        template_context(
            request,
            site=get_public_settings(db),
            csrf_token=ensure_session_csrf(request),
            error=request.session.pop("admin_auth_error", None),
        ),
    )


@router.post("/login")
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    ensure_csrf(request, csrf_token)
    ip_address = _client_ip(request)
    if login_is_rate_limited(db, email=email, ip_address=ip_address):
        # PRG: failed POSTs redirect so refresh never shows a resubmission dialog.
        request.session["admin_auth_error"] = "Too many failed attempts. Try again later."
        return RedirectResponse("/admin/login", status_code=303)
    user = authenticate(db, email, password)
    record_login_attempt(db, email=email, ip_address=ip_address, succeeded=bool(user))
    if not user:
        db.commit()
        request.session["admin_auth_error"] = "Invalid credentials"
        return RedirectResponse("/admin/login", status_code=303)
    request.session.clear()
    rotate_session(request)
    ensure_session_csrf(request)
    if user.mfa_enabled:
        request.session["pending_admin_user_id"] = user.id
        request.session["pending_mfa_attempts"] = 0
        audit(db, user.id, "password_verified", "admin_user", str(user.id), f"MFA pending; IP {ip_address}")
        db.commit()
        return RedirectResponse("/admin/mfa", status_code=303)
    request.session["admin_user_id"] = user.id
    audit(db, user.id, "login", "admin_user", str(user.id), f"IP {ip_address}")
    db.commit()
    return RedirectResponse("/admin", status_code=303)


@router.get("/mfa", response_class=HTMLResponse)
def mfa_challenge_form(request: Request, db: Session = Depends(get_db)):
    pending_id = request.session.get("pending_admin_user_id")
    user = db.get(AdminUser, int(pending_id)) if pending_id else None
    if not user or not user.is_active or not user.mfa_enabled:
        request.session.pop("pending_admin_user_id", None)
        return RedirectResponse("/admin/login", status_code=303)
    return templates.TemplateResponse(
        request,
        "admin/mfa.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            error=request.session.pop("admin_auth_error", None),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/mfa", response_class=HTMLResponse)
def mfa_challenge(
    request: Request,
    code: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    ensure_csrf(request, csrf_token)
    pending_id = request.session.get("pending_admin_user_id")
    try:
        user = db.get(AdminUser, int(pending_id)) if pending_id else None
    except (TypeError, ValueError):
        user = None
    if not user or not user.is_active or not user.mfa_enabled or not user.mfa_secret_encrypted:
        request.session.clear()
        return RedirectResponse("/admin/login", status_code=303)
    attempts = int(request.session.get("pending_mfa_attempts", 0) or 0)
    ip_address = _client_ip(request)
    # Persistent, server-side throttle: a stolen password cannot grind the
    # 10^6 TOTP space by dropping cookies and retrying.
    if attempts >= 6 or login_is_rate_limited(db, email=user.email, ip_address=ip_address):
        audit(db, user.id, "mfa_locked", "admin_user", str(user.id), f"IP {ip_address}")
        db.commit()
        request.session.clear()
        raise HTTPException(status_code=429, detail="Too many MFA attempts. Sign in again.")
    valid = verify_totp(decrypt_secret(user.mfa_secret_encrypted), code)
    if not valid:
        valid, remaining = consume_recovery_code(user.recovery_codes_json or [], code)
        if valid:
            user.recovery_codes_json = remaining
    if not valid:
        record_login_attempt(db, email=user.email, ip_address=ip_address, succeeded=False)
        audit(db, user.id, "mfa_failed", "admin_user", str(user.id), f"Attempt {attempts + 1}; IP {ip_address}")
        db.commit()
        request.session["pending_mfa_attempts"] = attempts + 1
        request.session["admin_auth_error"] = "Invalid authentication or recovery code"
        return RedirectResponse("/admin/mfa", status_code=303)
    request.session.clear()
    rotate_session(request)
    request.session["admin_user_id"] = user.id
    ensure_session_csrf(request)
    audit(db, user.id, "mfa_login", "admin_user", str(user.id), f"IP {_client_ip(request)}")
    db.commit()
    return RedirectResponse("/admin", status_code=303)


@router.post("/logout")
def logout(request: Request, csrf_token: str | None = Form(None), db: Session = Depends(get_db)):
    ensure_csrf(request, csrf_token)
    user_id = request.session.get("admin_user_id")
    try:
        actor_id = int(user_id)
    except (TypeError, ValueError):
        actor_id = None
    if actor_id is not None:
        audit(db, actor_id, "logout", "admin_user", str(actor_id), f"IP {_client_ip(request)}")
    request.session.clear()
    db.commit()
    return RedirectResponse("/admin/login", status_code=303)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "dashboard.read")
    metrics, labels, order_counts, revenue_minor = _dashboard_metrics(db)
    recent_orders = list(db.scalars(select(Order).order_by(Order.id.desc()).limit(6)).all())
    status_rows = db.execute(
        select(Order.status, func.count(Order.id)).group_by(Order.status).order_by(Order.status)
    ).all()
    status_labels = [str(row[0]).replace("_", " ").title() for row in status_rows]
    status_values = [int(row[1]) for row in status_rows]
    low_batches = list(
        db.scalars(
            select(InventoryBatch)
            .where(
                InventoryBatch.state == "available",
                (InventoryBatch.available_quantity - InventoryBatch.reserved_quantity) <= 5,
            )
            .order_by(InventoryBatch.available_quantity.asc())
            .limit(6)
        ).all()
    )
    return templates.TemplateResponse(
        request,
        "admin/dashboard.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            metrics=metrics,
            chart_labels=json.dumps(labels),
            chart_orders=json.dumps(order_counts),
            chart_revenue=json.dumps([round(value / 100, 2) for value in revenue_minor]),
            status_labels=json.dumps(status_labels),
            status_values=json.dumps(status_values),
            status_pairs=list(zip(status_labels, status_values, strict=True)),
            recent_orders=recent_orders,
            low_batches=low_batches,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "dashboard.read")
    setup_secret = None
    setup_uri = None
    if not user.mfa_enabled:
        setup_secret = str(request.session.get("mfa_setup_secret") or generate_totp_secret())
        request.session["mfa_setup_secret"] = setup_secret
        setup_uri = provisioning_uri(
            secret=setup_secret,
            email=user.email,
            issuer=str(get_public_settings(db).get("brand_name", "Organic Commerce")),
        )
    recovery_codes = request.session.pop("new_recovery_codes", None)
    return templates.TemplateResponse(
        request,
        "admin/account.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            setup_secret=setup_secret,
            setup_uri=setup_uri,
            recovery_codes=recovery_codes,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/account/password")
def account_password_update(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "dashboard.read")
    ensure_csrf(request, csrf_token)
    try:
        if not verify_password(user.password_hash, current_password):
            raise ValueError("Current password is incorrect")
        if new_password != confirm_password:
            raise ValueError("New password and confirmation do not match")
        if new_password == current_password:
            raise ValueError("Choose a password different from the current password")
        if (
            len(new_password) < 12
            or not any(ch.isupper() for ch in new_password)
            or not any(ch.islower() for ch in new_password)
            or not any(ch.isdigit() for ch in new_password)
        ):
            raise ValueError("Use at least 12 characters with uppercase, lowercase and a number")
        user.password_hash = hash_password(new_password)
        audit(db, user.id, "password_change", "admin_user", str(user.id), "Password changed by account owner")
        db.commit()
        request.session.clear()
        rotate_session(request)
        _flash(request, "Password changed. Sign in again with the new password.")
        return RedirectResponse("/admin/login", status_code=303)
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
        return RedirectResponse("/admin/account", status_code=303)


@router.post("/account/mfa/enable")
def account_mfa_enable(
    request: Request,
    current_password: str = Form(...),
    code: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "dashboard.read")
    ensure_csrf(request, csrf_token)
    secret = str(request.session.get("mfa_setup_secret") or "")
    try:
        if user.mfa_enabled:
            raise ValueError("MFA is already enabled")
        if not verify_password(user.password_hash, current_password):
            raise ValueError("Current password is incorrect")
        if not secret or not verify_totp(secret, code):
            raise ValueError("Authenticator code is invalid")
        raw_codes, stored_codes = generate_recovery_codes()
        user.mfa_secret_encrypted = encrypt_secret(secret)
        user.mfa_enabled = True
        user.recovery_codes_json = stored_codes
        request.session.pop("mfa_setup_secret", None)
        request.session["new_recovery_codes"] = raw_codes
        audit(db, user.id, "mfa_enable", "admin_user", str(user.id), "TOTP MFA enabled")
        db.commit()
        _flash(request, "Multi-factor authentication enabled. Save the recovery codes now.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/account", status_code=303)


@router.post("/account/mfa/disable")
def account_mfa_disable(
    request: Request,
    current_password: str = Form(...),
    code: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "dashboard.read")
    ensure_csrf(request, csrf_token)
    try:
        if not user.mfa_enabled or not user.mfa_secret_encrypted:
            raise ValueError("MFA is not enabled")
        if not verify_password(user.password_hash, current_password):
            raise ValueError("Current password is incorrect")
        if not verify_totp(decrypt_secret(user.mfa_secret_encrypted), code):
            raise ValueError("Authenticator code is invalid")
        user.mfa_enabled = False
        user.mfa_secret_encrypted = None
        user.recovery_codes_json = []
        audit(db, user.id, "mfa_disable", "admin_user", str(user.id), "TOTP MFA disabled")
        db.commit()
        _flash(request, "Multi-factor authentication disabled.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/account", status_code=303)


@router.get("/products", response_class=HTMLResponse)
def products(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "catalog.read")
    rows = list(
        db.scalars(
            select(Product)
            .options(selectinload(Product.variants), selectinload(Product.category))
            .order_by(Product.id.desc())
        ).unique()
    )
    return templates.TemplateResponse(
        request,
        "admin/products.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            products=rows,
            categories=list_categories(db),
            listing_issues={product.id: product_listing_issues(product) for product in rows},
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/products/bulk")
def products_bulk_update(
    request: Request,
    action: str = Form(...),
    product_ids: list[int] = Form(...),
    category_id: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    ids = list(dict.fromkeys(product_ids))
    if not ids or len(ids) > 200:
        raise HTTPException(status_code=422, detail="Select between 1 and 200 products")
    rows = list(db.scalars(select(Product).options(selectinload(Product.variants)).where(Product.id.in_(ids))).unique())
    if len(rows) != len(ids):
        raise HTTPException(status_code=404, detail="One or more products were not found")
    try:
        if action in {"draft", "published"}:
            for product in rows:
                set_product_status(product, action)
        elif action == "archived":
            for product in rows:
                product.status = "archived"
                for variant in product.variants:
                    variant.is_active = False
        elif action == "category":
            selected_category = int(category_id) if category_id.strip() else None
            if selected_category is not None and not db.get(Category, selected_category):
                raise ValueError("Selected category was not found")
            for product in rows:
                product.category_id = selected_category
        else:
            raise ValueError("Unsupported bulk action")
        audit(
            db, user.id, "bulk_update", "product", ",".join(map(str, ids)), f"action={action}; category={category_id}"
        )
        db.commit()
        _flash(request, f"Updated {len(rows)} products.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/products", status_code=303)


@router.post("/products")
async def product_create(
    request: Request,
    name: str = Form(...),
    description: str = Form(...),
    sku: str = Form(...),
    price_rupees: str = Form(...),
    mrp_rupees: str = Form(""),
    wholesale_price_rupees: str = Form(""),
    minimum_order_quantity: int = Form(1),
    maximum_order_quantity: int = Form(999),
    opening_stock: int = Form(0),
    quantity: str = Form("1"),
    unit: str = Form("kg"),
    audience: str = Form("both"),
    category_id: str = Form(""),
    thumbnail: UploadFile | None = File(None),
    image_url: str = Form(""),
    composition: str = Form("[REQUIRES VERIFIED LABEL DATA]"),
    benefits: str = Form("[REQUIRES VERIFIED BUSINESS DATA]"),
    application_method: str = Form("[REQUIRES VERIFIED LABEL DATA]"),
    manufacturer: str = Form(""),
    country_of_origin: str = Form("India"),
    hsn_code: str = Form(""),
    gst_rate_percent: str = Form("0"),
    compatible_crops: str = Form(""),
    farming_concerns: str = Form(""),
    regulatory_status: str = Form("Review required"),
    storage_instructions: str = Form(""),
    shelf_life: str = Form(""),
    image_alt: str = Form(""),
    create_status: str = Form("draft"),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    try:
        price_minor = parse_rupees_to_minor(price_rupees)
        mrp_minor = parse_rupees_to_minor(mrp_rupees) if mrp_rupees.strip() else price_minor
        if mrp_minor < price_minor:
            raise ValueError("MRP cannot be lower than the selling price")
        wholesale_minor = parse_rupees_to_minor(wholesale_price_rupees) if wholesale_price_rupees.strip() else None
        category_id_value = int(category_id) if category_id.strip() else None
        settings = get_settings()
        managed_image_url = ""
        if thumbnail is not None and thumbnail.filename:
            content = await thumbnail.read(settings.max_upload_bytes + 1)
            if len(content) > settings.max_upload_bytes:
                raise ValueError("Thumbnail exceeds the configured upload limit")
            managed_image_url = store_product_image_upload(
                content, media_dir=settings.media_dir, filename_prefix="product"
            )
        elif image_url.strip():
            managed_image_url = resolve_product_image(
                image_url,
                media_dir=settings.media_dir,
                max_bytes=settings.max_upload_bytes,
                filename_prefix="product-import",
            )
        product = create_product(
            db,
            name=name,
            description=description,
            price_minor=price_minor,
            stock_sku=sku,
            quantity=quantity,
            unit=unit,
            wholesale_price_minor=wholesale_minor,
            minimum_order_quantity=minimum_order_quantity,
            maximum_order_quantity=maximum_order_quantity,
            audience=audience,
            category_id=category_id_value,
            image_url=managed_image_url,
            composition=composition,
            benefits=benefits,
            application_method=application_method,
            manufacturer=manufacturer,
            country_of_origin=country_of_origin,
            hsn_code=hsn_code,
            gst_rate_basis_points=_parse_percentage_to_basis_points(gst_rate_percent),
            compatible_crops=compatible_crops,
            farming_concerns=farming_concerns,
            regulatory_status=regulatory_status,
            status="draft",
        )
        product.storage_instructions = storage_instructions.strip()
        product.shelf_life = shelf_life.strip()[:120]
        product.image_alt = image_alt.strip()[:300] or (f"{product.name} product package" if managed_image_url else "")
        product.variants[0].mrp_minor = mrp_minor
        db.flush()
        if opening_stock > 0:
            create_inventory_batch(
                db,
                variant_id=product.variants[0].id,
                batch_code=f"OPEN-{product.variants[0].sku}",
                opening_quantity=opening_stock,
                reference=f"admin:{user.id}",
            )
        set_product_status(product, create_status)
        audit(db, user.id, "create", "product", str(product.id), product.name)
        db.commit()
        issues = product_listing_issues(product)
        if product.status == "published":
            _flash(request, f"{product.name} created and published. It is now visible in the public shop.")
        else:
            detail = "; ".join(issues) if issues else "Use Publish product when you are ready."
            _flash(request, f"{product.name} saved as a private draft. It is not public yet. To publish: {detail}", "warning")
    except (ValueError, TypeError) as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/products", status_code=303)


@router.post("/products/{product_id}/edit")
async def product_edit(
    product_id: int,
    request: Request,
    name: str = Form(...),
    short_description: str = Form(...),
    description: str = Form(...),
    composition: str = Form(...),
    benefits: str = Form(...),
    application_method: str = Form(...),
    storage_instructions: str = Form(""),
    shelf_life: str = Form(""),
    manufacturer: str = Form(""),
    country_of_origin: str = Form("India"),
    hsn_code: str = Form(""),
    gst_rate_percent: str = Form("0"),
    compatible_crops: str = Form(""),
    farming_concerns: str = Form(""),
    regulatory_status: str = Form("Review required"),
    seo_title: str = Form(""),
    seo_description: str = Form(""),
    audience: str = Form("both"),
    category_id: str = Form(""),
    image_url: str = Form(""),
    image_alt: str = Form(""),
    thumbnail: UploadFile | None = File(None),
    is_featured: bool = Form(False),
    featured_order: int = Form(0),
    remove_image: bool = Form(False),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404)
    try:
        if audience not in {"farmers", "home_garden", "both"}:
            raise ValueError("Unsupported audience")
        category_id_value = int(category_id) if category_id.strip() else None
        if category_id_value is not None and not db.get(Category, category_id_value):
            raise ValueError("Selected category was not found")
        clean_name = name.strip()
        clean_short_description = short_description.strip()
        clean_description = description.strip()
        if len(clean_name) < 3:
            raise ValueError("Product name must contain at least 3 characters")
        if len(clean_short_description) < 4 or len(clean_description) < 4:
            raise ValueError("Product descriptions must contain at least 4 characters")
        product.category_id = category_id_value
        product.name = clean_name[:200]
        product.short_description = clean_short_description[:500]
        product.description = clean_description
        product.composition = composition.strip()
        product.benefits = benefits.strip()
        product.application_method = application_method.strip()
        product.storage_instructions = storage_instructions.strip()
        clean_hsn = hsn_code.strip()
        if clean_hsn and not re.fullmatch(r"[0-9]{4,8}", clean_hsn):
            raise ValueError("HSN must contain 4 to 8 digits")
        product.shelf_life = shelf_life.strip()[:120]
        product.manufacturer = manufacturer.strip()[:220]
        product.country_of_origin = country_of_origin.strip()[:120] or "India"
        product.hsn_code = clean_hsn
        product.gst_rate_basis_points = _parse_percentage_to_basis_points(gst_rate_percent)
        product.compatible_crops = compatible_crops.strip()
        product.farming_concerns = farming_concerns.strip()
        product.regulatory_status = regulatory_status.strip()[:120] or "Review required"
        product.seo_title = seo_title.strip()[:200] or product.name
        product.seo_description = seo_description.strip()[:320] or product.short_description[:320]
        product.audience = audience
        settings = get_settings()
        if remove_image:
            product.image_url = ""
        elif thumbnail is not None and thumbnail.filename:
            content = await thumbnail.read(settings.max_upload_bytes + 1)
            if len(content) > settings.max_upload_bytes:
                raise ValueError("Thumbnail exceeds the configured upload limit")
            product.image_url = store_product_image_upload(
                content, media_dir=settings.media_dir, filename_prefix=f"product-{product.id}"
            )
        elif image_url.strip():
            product.image_url = resolve_product_image(
                image_url,
                media_dir=settings.media_dir,
                max_bytes=settings.max_upload_bytes,
                filename_prefix=f"product-{product.id}-import",
            )
        product.image_alt = image_alt.strip()[:300]
        product.is_featured = is_featured
        product.featured_order = max(min(featured_order, 100_000), 0)
        if product.status == "published":
            issues = product_listing_issues(product)
            if issues:
                raise ValueError("Published product would become incomplete: " + "; ".join(issues))
        audit(db, user.id, "update", "product", str(product.id), product.name)
        db.commit()
        _flash(request, f"{product.name} updated.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)


@router.post("/products/{product_id}/variants")
def product_variant_create(
    product_id: int,
    request: Request,
    sku: str = Form(...),
    quantity: str = Form(...),
    unit: str = Form(...),
    retail_price_rupees: str = Form(...),
    mrp_rupees: str = Form(...),
    wholesale_price_rupees: str = Form(""),
    minimum_order_quantity: int = Form(1),
    maximum_order_quantity: int = Form(999),
    opening_stock: int = Form(0),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404)
    try:
        variant = add_variant(
            db,
            product,
            sku=sku,
            quantity=quantity,
            unit=unit,
            retail_price_minor=parse_rupees_to_minor(retail_price_rupees),
            mrp_minor=parse_rupees_to_minor(mrp_rupees),
            wholesale_price_minor=(
                parse_rupees_to_minor(wholesale_price_rupees) if wholesale_price_rupees.strip() else None
            ),
            minimum_order_quantity=minimum_order_quantity,
            maximum_order_quantity=maximum_order_quantity,
        )
        if opening_stock > 0:
            create_inventory_batch(
                db,
                variant_id=variant.id,
                batch_code=f"OPEN-{variant.sku}",
                opening_quantity=opening_stock,
                reference=f"admin:{user.id}",
            )
        audit(db, user.id, "create", "product_variant", str(variant.id), variant.sku)
        db.commit()
        _flash(request, f"Variant {variant.sku} added.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)


@router.post("/products/{product_id}/variants/{variant_id}/edit")
def product_variant_edit(
    product_id: int,
    variant_id: int,
    request: Request,
    retail_price_rupees: str = Form(...),
    mrp_rupees: str = Form(...),
    wholesale_price_rupees: str = Form(""),
    minimum_order_quantity: int = Form(1),
    maximum_order_quantity: int = Form(999),
    sku: str = Form(...),
    quantity: str = Form(...),
    unit: str = Form(...),
    is_active: bool = Form(False),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    variant = db.get(ProductVariant, variant_id)
    if not variant or variant.product_id != product_id:
        raise HTTPException(status_code=404)
    try:
        update_variant(
            db,
            variant,
            retail_price_minor=parse_rupees_to_minor(retail_price_rupees),
            mrp_minor=parse_rupees_to_minor(mrp_rupees),
            wholesale_price_minor=(
                parse_rupees_to_minor(wholesale_price_rupees) if wholesale_price_rupees.strip() else None
            ),
            minimum_order_quantity=minimum_order_quantity,
            maximum_order_quantity=maximum_order_quantity,
            is_active=is_active,
            sku=sku,
            quantity=quantity,
            unit=unit,
        )
        product = variant.product
        if product.status == "published":
            issues = product_listing_issues(product)
            if issues:
                raise ValueError("Published product would become incomplete: " + "; ".join(issues))
        audit(db, user.id, "update", "product_variant", str(variant.id), f"price updated by {user.email}")
        db.commit()
        _flash(request, f"Price for {variant.sku} updated.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)


@router.post("/products/{product_id}/archive")
def product_archive(
    product_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.scalar(select(Product).options(selectinload(Product.variants)).where(Product.id == product_id))
    if not product:
        raise HTTPException(status_code=404)
    product.status = "archived"
    for variant in product.variants:
        variant.is_active = False
    audit(db, user.id, "archive", "product", str(product.id), product.name)
    db.commit()
    _flash(request, f"{product.name} archived.")
    return RedirectResponse("/admin/products", status_code=303)


@router.post("/products/{product_id}/restore")
def product_restore(
    product_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.scalar(select(Product).options(selectinload(Product.variants)).where(Product.id == product_id))
    if not product:
        raise HTTPException(status_code=404)
    product.status = "draft"
    audit(db, user.id, "restore", "product", str(product.id), product.name)
    db.commit()
    _flash(request, f"{product.name} restored as a draft. Review it before publishing.")
    return RedirectResponse("/admin/products", status_code=303)


@router.post("/products/{product_id}/delete")
def product_delete(
    product_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Permanently delete only an unused draft/archive; preserve all commercial history."""
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.scalar(select(Product).options(selectinload(Product.variants)).where(Product.id == product_id))
    if not product:
        raise HTTPException(status_code=404)
    if product.status == "published":
        _flash(request, "Unlist the product to draft before permanently deleting it.", "error")
        return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)

    variant_ids = [variant.id for variant in product.variants]
    blockers: list[str] = []
    if variant_ids:
        if db.scalar(select(func.count(OrderItem.id)).where(OrderItem.variant_id.in_(variant_ids))):
            blockers.append("order history")
        if db.scalar(select(func.count(CartItem.id)).where(CartItem.variant_id.in_(variant_ids))):
            blockers.append("customer carts")
        if db.scalar(select(func.count(InventoryBatch.id)).where(InventoryBatch.variant_id.in_(variant_ids))):
            blockers.append("inventory batches or movements")
    if db.scalar(select(func.count(LabBatch.id)).where(LabBatch.product_id == product.id)):
        blockers.append("lab reports")
    if blockers:
        product.status = "archived"
        for variant in product.variants:
            variant.is_active = False
        audit(db, user.id, "archive", "product", str(product.id), "delete blocked: " + ", ".join(blockers))
        db.commit()
        _flash(
            request,
            f"{product.name} cannot be permanently deleted because it has {', '.join(blockers)}. It was archived to preserve business records.",
            "warning",
        )
        return RedirectResponse("/admin/products", status_code=303)

    name = product.name
    audit(db, user.id, "delete", "product", str(product.id), name)
    db.delete(product)
    db.commit()
    _flash(request, f"{name} permanently deleted. It had no orders, stock batches, carts or lab records.")
    return RedirectResponse("/admin/products", status_code=303)


@router.post("/products/{product_id}/status")
def product_status_update(
    product_id: int,
    request: Request,
    status: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.scalar(
        select(Product)
        .options(selectinload(Product.variants), selectinload(Product.category))
        .where(Product.id == product_id)
    )
    if not product:
        raise HTTPException(status_code=404)
    try:
        set_product_status(product, status)
        audit(db, user.id, "status_change", "product", str(product.id), f"status={status}")
        db.commit()
        _flash(request, f"{product.name} is now {status}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)


@router.post("/products/{product_id}/image")
async def product_image_upload(
    product_id: int,
    request: Request,
    image: UploadFile = File(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404)
    settings = get_settings()
    content = await image.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        _flash(request, "Image exceeds the configured upload limit.", "error")
        return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)
    try:
        product.image_url = store_product_image_upload(
            content, media_dir=settings.media_dir, filename_prefix=f"product-{product.id}"
        )
        product.image_alt = product.image_alt or f"{product.name} product package"
        audit(db, user.id, "upload", "product_image", str(product.id), product.image_url)
        db.commit()
        _flash(request, "Product thumbnail uploaded and optimized.")
    except ValueError as exc:
        db.rollback()
        _flash(request, f"Image upload rejected: {exc}", "error")
    return RedirectResponse(f"/admin/products#product-{product_id}", status_code=303)


@router.get("/categories", response_class=HTMLResponse)
def categories_page(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "catalog.read")
    rows = list_categories(db)
    return templates.TemplateResponse(
        request,
        "admin/categories.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            categories=rows,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/categories")
def category_create(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    icon: str = Form("leaf"),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    try:
        category = create_category(db, name=name, description=description, icon=icon)
        audit(db, user.id, "create", "category", str(category.id), category.name)
        db.commit()
        _flash(request, f"Category {category.name} created.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/categories", status_code=303)


@router.post("/categories/{category_id}/edit")
def category_edit(
    category_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    icon: str = Form("leaf"),
    is_active: bool = Form(False),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "catalog.write")
    ensure_csrf(request, csrf_token)
    category = db.get(Category, category_id)
    if not category:
        raise HTTPException(status_code=404)
    try:
        update_category(db, category, name=name, description=description, icon=icon, is_active=is_active)
        audit(db, user.id, "update", "category", str(category.id), category.name)
        db.commit()
        _flash(request, f"Category {category.name} updated.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/categories", status_code=303)


@router.get("/inventory", response_class=HTMLResponse)
def inventory(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "inventory.read")
    batches = list(db.scalars(select(InventoryBatch).order_by(InventoryBatch.id.desc())).all())
    variants = {
        variant.id: variant
        for variant in db.scalars(select(ProductVariant).options(selectinload(ProductVariant.product))).unique()
    }
    movements = list(db.scalars(select(InventoryMovement).order_by(InventoryMovement.id.desc()).limit(100)).all())
    return templates.TemplateResponse(
        request,
        "admin/inventory.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            batches=batches,
            variants=variants,
            movements=movements,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/inventory/batches")
def inventory_batch_create(
    request: Request,
    variant_id: int = Form(...),
    batch_code: str = Form(...),
    opening_quantity: int = Form(...),
    manufacturing_date: str = Form(""),
    expiry_date: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "inventory.write")
    ensure_csrf(request, csrf_token)
    try:
        batch = create_inventory_batch(
            db,
            variant_id=variant_id,
            batch_code=batch_code,
            opening_quantity=opening_quantity,
            manufacturing_date=manufacturing_date,
            expiry_date=expiry_date,
            reference=f"admin:{user.id}",
        )
        audit(db, user.id, "create", "inventory_batch", str(batch.id), batch.batch_code)
        db.commit()
        _flash(request, f"Batch {batch.batch_code} created.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    except IntegrityError:
        db.rollback()
        _flash(request, "A batch with this code already exists.", "error")
    return RedirectResponse("/admin/inventory", status_code=303)


@router.post("/inventory/{batch_id}/adjust")
def inventory_adjust(
    batch_id: int,
    request: Request,
    delta: int = Form(...),
    reason: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "inventory.write")
    ensure_csrf(request, csrf_token)
    batch = db.get(InventoryBatch, batch_id)
    if not batch:
        raise HTTPException(status_code=404)
    try:
        adjust_inventory(db, batch, delta=delta, reason=reason, reference=f"admin:{user.id}")
        audit(db, user.id, "adjust", "inventory_batch", str(batch.id), f"delta={delta}; {reason}")
        db.commit()
        _flash(request, "Inventory adjusted.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/inventory", status_code=303)


@router.post("/inventory/{batch_id}/state")
def inventory_state(
    batch_id: int,
    request: Request,
    state: str = Form(...),
    reason: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "inventory.write")
    ensure_csrf(request, csrf_token)
    batch = db.get(InventoryBatch, batch_id)
    if not batch:
        raise HTTPException(status_code=404)
    try:
        set_batch_state(db, batch, state=state, reason=reason, reference=f"admin:{user.id}")
        audit(db, user.id, "state_change", "inventory_batch", str(batch.id), f"state={state}; {reason}")
        db.commit()
        _flash(request, f"Batch state changed to {state}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/inventory", status_code=303)


@router.get("/orders", response_class=HTMLResponse)
def orders(
    request: Request,
    status_filter: str = "",
    channel: str = "",
    payment: str = "",
    query: str = "",
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "orders.read")
    # Opportunistic housekeeping: release stock held by long-dead UPI orders
    # so the pool does not silently starve. Cheap indexed query when empty.
    if cancel_stale_unpaid_orders(db, older_than_hours=48):
        db.commit()
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.histories),
        selectinload(Order.payment_events),
        selectinload(Order.reservations),
    )
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    if channel:
        stmt = stmt.where(Order.channel == channel)
    if payment:
        stmt = stmt.where(Order.payment_status == payment)
    clean_query = query.strip()[:120]
    if clean_query:
        needle = f"%{clean_query}%"
        stmt = stmt.where(
            or_(
                Order.order_number.ilike(needle),
                Order.customer_name.ilike(needle),
                Order.phone.ilike(needle),
                Order.email.ilike(needle),
                Order.tracking_number.ilike(needle),
            )
        )
    rows = list(db.scalars(stmt.order_by(Order.id.desc()).limit(ADMIN_LIST_LIMIT)).unique())
    return templates.TemplateResponse(
        request,
        "admin/orders.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            orders=rows,
            order_transitions={key: sorted(values) for key, values in VALID_TRANSITIONS.items()},
            status_filter=status_filter,
            channel_filter=channel,
            payment_filter=payment,
            query=clean_query,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/orders/export.csv")
def orders_export_csv(
    request: Request,
    status_filter: str = "",
    channel: str = "",
    payment: str = "",
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "orders.read")
    # Full PII export is a sensitive action: record who took it.
    audit(db, user.id, "export", "orders", "csv", f"status={status_filter or 'all'}; channel={channel or 'all'}")
    db.commit()
    stmt = select(Order).order_by(Order.created_at.desc())
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    if channel:
        stmt = stmt.where(Order.channel == channel)
    if payment:
        stmt = stmt.where(Order.payment_status == payment)
    rows = list(db.scalars(stmt).all())
    output = StringIO(newline="")
    csv = writer(output)
    csv.writerow(
        [
            "Order",
            "Date",
            "Customer",
            "Phone",
            "Email",
            "Channel",
            "Status",
            "Payment",
            "Subtotal",
            "Tax",
            "Shipping",
            "Total",
            "Pincode",
            "Courier",
            "Tracking",
        ]
    )
    for order in rows:
        csv.writerow(
            _csv_safe(cell)
            for cell in [
                order.order_number,
                order.created_at.isoformat() if order.created_at else "",
                order.customer_name,
                order.phone,
                order.email or "",
                order.channel,
                order.status,
                order.payment_status,
                f"{order.subtotal_minor / 100:.2f}",
                f"{order.tax_minor / 100:.2f}",
                f"{order.shipping_minor / 100:.2f}",
                f"{order.total_minor / 100:.2f}",
                order.pincode,
                order.carrier_name,
                order.tracking_number,
            ]
        )
    filename = f"orders-{date.today():%Y-%m-%d}.csv"
    return Response(
        output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "private, no-store"},
    )


@router.post("/orders/{order_id}/status")
def order_status(
    order_id: int,
    request: Request,
    to_status: str = Form(...),
    note: str = Form("Admin update"),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "orders.write")
    ensure_csrf(request, csrf_token)
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.reservations), selectinload(Order.histories))
        .where(Order.id == order_id)
    )
    if not order:
        raise HTTPException(status_code=404)
    try:
        transition_order(db, order, to_status, note)
        audit(db, user.id, "status_change", "order", str(order.id), f"{order.status}; {note}")
        db.commit()
        _flash(request, f"Order {order.order_number} moved to {to_status}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse(f"/admin/orders#order-{order.id}", status_code=303)


@router.post("/orders/{order_id}/verify-payment")
def order_payment_verify(
    order_id: int,
    request: Request,
    reference: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "payments.verify")
    ensure_csrf(request, csrf_token)
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.reservations), selectinload(Order.histories), selectinload(Order.payment_events))
        .where(Order.id == order_id)
    )
    if not order:
        raise HTTPException(status_code=404)
    try:
        verify_manual_payment(db, order, actor_id=user.id, reference=reference)
        audit(db, user.id, "verify", "payment", str(order.id), reference)
        db.commit()
        _flash(request, f"Payment for {order.order_number} verified.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    except IntegrityError:
        # Concurrent verification of the same UPI reference on another order.
        db.rollback()
        _flash(request, "This payment reference is already verified for another order.", "error")
    return RedirectResponse(f"/admin/orders#order-{order.id}", status_code=303)


@router.post("/orders/{order_id}/tracking")
def order_tracking_update(
    order_id: int,
    request: Request,
    carrier_name: str = Form(...),
    tracking_number: str = Form(...),
    tracking_url: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "orders.write")
    ensure_csrf(request, csrf_token)
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404)
    try:
        update_shipment_tracking(
            db,
            order,
            carrier_name=carrier_name,
            tracking_number=tracking_number,
            tracking_url=tracking_url,
        )
        audit(db, user.id, "tracking_update", "order", str(order.id), f"{carrier_name}: {tracking_number}")
        db.commit()
        _flash(request, f"Tracking saved for {order.order_number}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse(f"/admin/orders#order-{order.id}", status_code=303)


@router.get("/lab", response_class=HTMLResponse)
def lab(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "lab.read")
    batches = list(
        db.scalars(select(LabBatch).options(selectinload(LabBatch.reports)).order_by(LabBatch.id.desc())).unique()
    )
    products = list(db.scalars(select(Product).where(Product.status == "published")).all())
    return templates.TemplateResponse(
        request,
        "admin/lab.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            batches=batches,
            products=products,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/lab")
def lab_create(
    request: Request,
    product_id: int = Form(...),
    batch_code: str = Form(...),
    report_number: str = Form(...),
    summary: str = Form(...),
    parameter_name: str = Form(""),
    parameter_result: str = Form(""),
    parameter_unit: str = Form(""),
    parameters_json: str = Form(""),
    publish: bool = Form(False),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "lab.write")
    ensure_csrf(request, csrf_token)
    try:
        if parameters_json.strip():
            params = json.loads(parameters_json)
            if not isinstance(params, list):
                raise ValueError("Parameters must be a JSON list")
        elif parameter_name.strip():
            params = [
                {
                    "parameter": parameter_name.strip(),
                    "result": parameter_result.strip(),
                    "unit": parameter_unit.strip(),
                }
            ]
        else:
            raise ValueError("Add at least one verified laboratory parameter")
        batch = create_batch(db, product_id, batch_code)
        report = add_report(db, batch, report_number, summary, params)
        if publish:
            # Call unconditionally: require_permission raises 403 for users
            # without lab.publish; a truthiness check can never be False here.
            require_permission(request, db, "lab.publish")
            publish_report(db, report, actor_id=user.id)
        audit(db, user.id, "create", "lab_report", str(report.id), report.report_number)
        db.commit()
        _flash(request, f"Report {report.report_number} created.")
    except (ValueError, json.JSONDecodeError) as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    except IntegrityError:
        # Batch codes and report numbers are unique in the database; surface a
        # friendly message instead of a 500 when an existing one is reused.
        db.rollback()
        _flash(request, "A batch or report already uses this code. Codes must be unique.", "error")
    return RedirectResponse("/admin/lab", status_code=303)


@router.post("/lab/reports/{report_id}/publish")
def lab_publish(
    report_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "lab.publish")
    ensure_csrf(request, csrf_token)
    report = db.scalar(select(LabReport).options(selectinload(LabReport.batch)).where(LabReport.id == report_id))
    if not report:
        raise HTTPException(status_code=404)
    try:
        publish_report(db, report, actor_id=user.id)
        audit(db, user.id, "publish", "lab_report", str(report.id), report.report_number)
        db.commit()
        _flash(request, f"Report {report.report_number} published.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/lab", status_code=303)


@router.post("/lab/reports/{report_id}/file")
async def lab_report_file_upload(
    report_id: int,
    request: Request,
    report_file: UploadFile = File(...),
    test_date: str = Form(""),
    report_date: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "lab.write")
    ensure_csrf(request, csrf_token)
    report = db.get(LabReport, report_id)
    if not report:
        raise HTTPException(status_code=404)
    if report.is_published:
        _flash(request, "Published reports are immutable. Create a new version instead.", "error")
        return RedirectResponse("/admin/lab", status_code=303)
    settings = get_settings()
    content = await report_file.read(settings.max_upload_bytes + 1)
    try:
        storage_key, checksum, size, stored_name = store_private_pdf(
            content,
            media_dir=settings.media_dir,
            original_filename=report_file.filename or "report.pdf",
            max_bytes=settings.max_upload_bytes,
        )
        if report.file_storage_key:
            try:
                old = resolve_private_file(settings.media_dir, report.file_storage_key)
                old.unlink(missing_ok=True)
            except FileNotFoundError:
                logger.info("Previous private lab file was already absent", extra={"report_id": report.id})
        report.file_storage_key = storage_key
        report.file_checksum_sha256 = checksum
        report.file_size = size
        report.original_filename = (report_file.filename or stored_name)[:255]
        report.test_date = test_date.strip()[:20]
        report.report_date = report_date.strip()[:20]
        audit(db, user.id, "upload", "lab_report_file", str(report.id), f"sha256={checksum}; bytes={size}")
        db.commit()
        _flash(request, f"Private PDF attached to {report.report_number}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/lab", status_code=303)


@router.get("/lab/reports/{report_id}/file")
def admin_lab_report_file(report_id: int, request: Request, db: Session = Depends(get_db)):
    require_permission(request, db, "lab.read")
    report = db.get(LabReport, report_id)
    if not report or not report.file_storage_key:
        raise HTTPException(status_code=404)
    try:
        path = resolve_private_file(get_settings().media_dir, report.file_storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Report file is missing") from exc
    return FileResponse(path, media_type="application/pdf", filename=report.original_filename or path.name)


@router.get("/enquiries", response_class=HTMLResponse)
def enquiries(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "enquiries.read")
    rows = list(db.scalars(select(ContactEnquiry).order_by(ContactEnquiry.id.desc()).limit(ADMIN_LIST_LIMIT)).all())
    return templates.TemplateResponse(
        request,
        "admin/enquiries.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            enquiries=rows,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/enquiries/{enquiry_id}/status")
def enquiry_status(
    enquiry_id: int,
    request: Request,
    status_value: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "enquiries.write")
    ensure_csrf(request, csrf_token)
    if status_value not in {"new", "in_progress", "resolved"}:
        raise HTTPException(status_code=422, detail="Invalid enquiry status")
    enquiry = db.get(ContactEnquiry, enquiry_id)
    if not enquiry:
        raise HTTPException(status_code=404)
    enquiry.status = status_value
    audit(db, user.id, "status_change", "contact_enquiry", str(enquiry.id), status_value)
    db.commit()
    _flash(request, "Enquiry status updated.")
    return RedirectResponse("/admin/enquiries", status_code=303)


@router.get("/wholesale", response_class=HTMLResponse)
def wholesale_admin(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "wholesale.read")
    applications = list(
        db.scalars(select(WholesaleApplication).order_by(WholesaleApplication.id.desc()).limit(ADMIN_LIST_LIMIT)).all()
    )
    accounts = list(db.scalars(select(WholesaleAccount).order_by(WholesaleAccount.id.desc()).limit(ADMIN_LIST_LIMIT)).all())
    quotes = list(
        db.scalars(
            select(WholesaleQuote)
            .options(selectinload(WholesaleQuote.items), selectinload(WholesaleQuote.account))
            .order_by(WholesaleQuote.id.desc())
            .limit(ADMIN_LIST_LIMIT)
        ).unique()
    )
    setup_link = request.session.pop("wholesale_setup_link", None)
    return templates.TemplateResponse(
        request,
        "admin/wholesale.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            applications=applications,
            accounts=accounts,
            quotes=quotes,
            setup_link=setup_link,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/wholesale/applications/{application_id}/approve")
def wholesale_approve(
    application_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "wholesale.write")
    ensure_csrf(request, csrf_token)
    application = db.get(WholesaleApplication, application_id)
    if not application:
        raise HTTPException(status_code=404)
    try:
        raw_token = approve_application(db, application)
        request.session["wholesale_setup_link"] = f"/en/wholesale/setup/{raw_token}"
        audit(db, user.id, "approve", "wholesale_application", str(application.id), application.business_name)
        db.commit()
        _flash(request, "Wholesale application approved. Share the one-time link securely.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/wholesale", status_code=303)


@router.post("/wholesale/applications/{application_id}/reject")
def wholesale_reject(
    application_id: int,
    request: Request,
    reason: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "wholesale.write")
    ensure_csrf(request, csrf_token)
    application = db.get(WholesaleApplication, application_id)
    if not application:
        raise HTTPException(status_code=404)
    if application.approved:
        _flash(request, "Approved applications cannot be rejected; suspend the account instead.", "error")
    else:
        application.status = "rejected"
        application.notes = f"{application.notes}\nRejection: {reason.strip()}".strip()
        audit(db, user.id, "reject", "wholesale_application", str(application.id), reason)
        db.commit()
        _flash(request, "Wholesale application rejected.")
    return RedirectResponse("/admin/wholesale", status_code=303)


@router.post("/wholesale/accounts/{account_id}/toggle")
def wholesale_account_toggle(
    account_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "wholesale.write")
    ensure_csrf(request, csrf_token)
    account = db.get(WholesaleAccount, account_id)
    if not account:
        raise HTTPException(status_code=404)
    account.is_active = not account.is_active
    account.status = "active" if account.is_active else "suspended"
    audit(db, user.id, "toggle", "wholesale_account", str(account.id), account.status)
    db.commit()
    _flash(request, f"Wholesale account {account.status}.")
    return RedirectResponse("/admin/wholesale", status_code=303)


@router.post("/wholesale/quotes/{quote_id}/convert")
def wholesale_quote_convert(
    quote_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "wholesale.write")
    ensure_csrf(request, csrf_token)
    quote = db.scalar(
        select(WholesaleQuote).options(selectinload(WholesaleQuote.items)).where(WholesaleQuote.id == quote_id)
    )
    if not quote:
        raise HTTPException(status_code=404)
    try:
        order = convert_quote_to_order(db, quote)
        audit(db, user.id, "convert", "wholesale_quote", str(quote.id), order.order_number)
        db.commit()
        _flash(request, f"Quote converted to {order.order_number}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
        return RedirectResponse("/admin/wholesale", status_code=303)
    return RedirectResponse(f"/admin/orders#order-{order.id}", status_code=303)


@router.get("/shipping", response_class=HTMLResponse)
def shipping_settings(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "shipping.read")
    zones = list(
        db.scalars(
            select(ShippingZone).options(selectinload(ShippingZone.pincodes)).order_by(ShippingZone.name)
        ).unique()
    )
    return templates.TemplateResponse(
        request,
        "admin/shipping.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            zones=zones,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/shipping/zones")
def shipping_zone_save(
    request: Request,
    name: str = Form(...),
    pincodes: str = Form(...),
    flat_rate_rupees: str = Form("0"),
    free_shipping_threshold_rupees: str = Form("0"),
    cod_enabled: bool = Form(False),
    local_pickup_enabled: bool = Form(False),
    estimated_days_min: int = Form(2),
    estimated_days_max: int = Form(7),
    zone_id: int | None = Form(None),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "shipping.write")
    ensure_csrf(request, csrf_token)
    try:
        zone = upsert_zone(
            db,
            name=name,
            pincodes=[value for value in re.split(r"[\s,]+", pincodes) if value],
            flat_rate_minor=parse_rupees_to_minor(flat_rate_rupees or "0"),
            free_shipping_threshold_minor=parse_rupees_to_minor(free_shipping_threshold_rupees or "0"),
            cod_enabled=cod_enabled,
            local_pickup_enabled=local_pickup_enabled,
            estimated_days_min=estimated_days_min,
            estimated_days_max=estimated_days_max,
            zone_id=zone_id,
        )
        audit(db, user.id, "save", "shipping_zone", str(zone.id), f"name={zone.name}; pincodes={len(zone.pincodes)}")
        db.commit()
        _flash(request, f"Shipping zone {zone.name} saved.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/shipping", status_code=303)


@router.post("/shipping/zones/{zone_id}/toggle")
def shipping_zone_toggle(
    zone_id: int, request: Request, csrf_token: str | None = Form(None), db: Session = Depends(get_db)
):
    user = require_permission(request, db, "shipping.write")
    ensure_csrf(request, csrf_token)
    zone = db.get(ShippingZone, zone_id)
    if not zone:
        raise HTTPException(status_code=404)
    zone.is_active = not zone.is_active
    audit(db, user.id, "toggle", "shipping_zone", str(zone.id), f"active={zone.is_active}")
    db.commit()
    _flash(request, f"Shipping zone {'enabled' if zone.is_active else 'disabled'}.")
    return RedirectResponse("/admin/shipping", status_code=303)


@router.get("/content", response_class=HTMLResponse)
def content_pages(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "content.read")
    pages = list(db.scalars(select(ContentPage).order_by(ContentPage.slug, ContentPage.locale)).all())
    page_dicts = [
        {
            "id": p.id,
            "slug": p.slug,
            "locale": p.locale,
            "title": p.title,
            "eyebrow": p.eyebrow,
            "summary": p.summary,
            "sections": p.sections or [],
            "seo_title": p.seo_title,
            "seo_description": p.seo_description,
            "status": p.status,
            "is_legal": p.is_legal,
            "version": p.version,
            "updated_at": p.updated_at.strftime("%d %b %Y, %I:%M %p") if p.updated_at else "",
        }
        for p in pages
    ]
    return templates.TemplateResponse(
        request,
        "admin/content.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            pages=pages,
            page_dicts=page_dicts,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/content")
def content_page_save(
    request: Request,
    slug: str = Form(...),
    locale: str = Form("en"),
    title: str = Form(...),
    eyebrow: str = Form(""),
    summary: str = Form(...),
    seo_title: str = Form(""),
    seo_description: str = Form(""),
    status: str = Form("draft"),
    is_legal: bool = Form(False),
    section_heading_1: str = Form(""),
    section_body_1: str = Form(""),
    section_heading_2: str = Form(""),
    section_body_2: str = Form(""),
    section_heading_3: str = Form(""),
    section_body_3: str = Form(""),
    section_heading_4: str = Form(""),
    section_body_4: str = Form(""),
    section_heading_5: str = Form(""),
    section_body_5: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "content.write")
    ensure_csrf(request, csrf_token)
    sections = [
        {"heading": heading, "body": body}
        for heading, body in (
            (section_heading_1, section_body_1),
            (section_heading_2, section_body_2),
            (section_heading_3, section_body_3),
            (section_heading_4, section_body_4),
            (section_heading_5, section_body_5),
        )
        if heading.strip() or body.strip()
    ]
    try:
        page = upsert_content_page(
            db,
            slug=slug,
            locale=locale,
            title=title,
            eyebrow=eyebrow,
            summary=summary,
            sections=sections,
            seo_title=seo_title,
            seo_description=seo_description,
            status=status,
            is_legal=is_legal,
        )
        audit(
            db,
            user.id,
            "save",
            "content_page",
            str(page.id),
            f"{page.locale}/{page.slug}; status={page.status}; version={page.version}",
        )
        db.commit()
        _flash(request, f"Page {page.slug} saved as {page.status}.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/content", status_code=303)


@router.post("/content/{page_id}/status")
def content_page_status(
    page_id: int,
    request: Request,
    status: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "content.write")
    ensure_csrf(request, csrf_token)
    page = db.get(ContentPage, page_id)
    if not page:
        raise HTTPException(status_code=404)
    if status not in {"draft", "published", "archived"}:
        raise HTTPException(status_code=400, detail="Invalid status")
    page.status = status
    audit(
        db,
        user.id,
        "status_change",
        "content_page",
        str(page.id),
        f"{page.locale}/{page.slug}; status={page.status}",
    )
    db.commit()
    _flash(request, f"Page '{page.title}' ({page.locale.upper()}) status updated to {status}.")
    return RedirectResponse("/admin/content", status_code=303)


@router.post("/content/{page_id}/delete")
def content_page_delete(
    page_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "content.write")
    ensure_csrf(request, csrf_token)
    page = db.get(ContentPage, page_id)
    if not page:
        raise HTTPException(status_code=404)
    title = page.title
    slug = page.slug
    locale = page.locale
    db.delete(page)
    audit(db, user.id, "delete", "content_page", str(page_id), f"{locale}/{slug}")
    db.commit()
    _flash(request, f"Page '{title}' ({locale.upper()}) deleted.")
    return RedirectResponse("/admin/content", status_code=303)


@router.get("/notifications", response_class=HTMLResponse)
def notifications(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "notifications.read")
    rows = list(db.scalars(select(NotificationOutbox).order_by(NotificationOutbox.id.desc()).limit(200)).all())
    return templates.TemplateResponse(
        request,
        "admin/notifications.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            notifications=rows,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/notifications/{notification_id}/state")
def notification_state(
    notification_id: int,
    request: Request,
    state: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "notifications.write")
    ensure_csrf(request, csrf_token)
    if state not in {"pending", "cancelled"}:
        raise HTTPException(status_code=422, detail="Unsupported outbox state")
    row = db.get(NotificationOutbox, notification_id)
    if not row:
        raise HTTPException(status_code=404)
    row.state = state
    if state == "pending":
        row.last_error = ""
    audit(db, user.id, "state_change", "notification_outbox", str(row.id), f"state={state}")
    db.commit()
    _flash(request, f"Notification marked {state}.")
    return RedirectResponse("/admin/notifications", status_code=303)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "settings.edit")
    flags = {key: feature_enabled(db, key) for key in DEFAULT_FLAGS}
    site = get_public_settings(db)
    return templates.TemplateResponse(
        request,
        "admin/settings.html",
        template_context(
            request,
            site=site,
            user=user,
            flags=flags,
            lab_gallery=lab_gallery_from_site(site),
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/ai-knowledge", response_class=HTMLResponse)
def ai_knowledge_page(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "settings.edit")
    rows = list(db.scalars(select(AIKnowledgeSource).order_by(AIKnowledgeSource.id.desc())).all())
    return templates.TemplateResponse(
        request,
        "admin/ai_knowledge.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            sources=rows,
            ai_enabled=feature_enabled(db, "AI_ASSISTANT_ENABLED"),
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/ai-knowledge")
def ai_knowledge_create(
    request: Request,
    title: str = Form(...),
    source_type: str = Form("business_faq"),
    locale: str = Form("en"),
    content: str = Form(...),
    publish: bool = Form(False),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "settings.edit")
    ensure_csrf(request, csrf_token)
    clean_title, clean_content = title.strip(), content.strip()
    if len(clean_title) < 3 or len(clean_content) < 20:
        _flash(request, "AI knowledge needs a clear title and at least 20 characters of verified content.", "error")
        return RedirectResponse("/admin/ai-knowledge", status_code=303)
    if locale not in {"en", "kn", "te"} or source_type not in {"business_faq", "product_guidance", "policy", "support"}:
        raise HTTPException(status_code=422, detail="Unsupported knowledge metadata")
    row = AIKnowledgeSource(
        title=clean_title[:250],
        source_type=source_type,
        content=clean_content[:12000],
        state="published" if publish else "draft",
        locale=locale,
    )
    db.add(row)
    db.flush()
    audit(db, user.id, "create", "ai_knowledge_source", str(row.id), f"state={row.state}; {row.title}")
    db.commit()
    _flash(request, "Approved knowledge saved." if publish else "Knowledge saved as draft.")
    return RedirectResponse("/admin/ai-knowledge", status_code=303)


@router.post("/ai-knowledge/{source_id}/state")
def ai_knowledge_state(
    source_id: int,
    request: Request,
    state: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "settings.edit")
    ensure_csrf(request, csrf_token)
    if state not in {"draft", "published", "archived"}:
        raise HTTPException(status_code=422, detail="Unsupported knowledge state")
    row = db.get(AIKnowledgeSource, source_id)
    if not row:
        raise HTTPException(status_code=404)
    row.state = state
    row.version += 1
    audit(db, user.id, "state_change", "ai_knowledge_source", str(row.id), f"state={state}; version={row.version}")
    db.commit()
    _flash(request, f"Knowledge source moved to {state}.")
    return RedirectResponse("/admin/ai-knowledge", status_code=303)


@router.post("/settings")
async def update_settings(
    request: Request,
    brand_name: str = Form(...),
    legal_business_name: str = Form(""),
    tagline: str = Form(""),
    primary_phone: str = Form(...),
    additional_phones: str = Form(""),
    primary_email: str = Form(...),
    additional_emails: str = Form(""),
    whatsapp_numbers: str = Form(""),
    business_address: str = Form(""),
    business_hours: str = Form(""),
    gstin: str = Form(""),
    state: str = Form("Karnataka"),
    supplier_state_code: str = Form("29"),
    invoice_prefix: str = Form("INV"),
    invoice_logo_url: str = Form(""),
    authorized_signatory: str = Form(""),
    invoice_terms: str = Form(""),
    bank_details: str = Form(""),
    reverse_charge_applicable: bool = Form(False),
    invoice_configuration_verified: bool = Form(False),
    instagram_url: str = Form(""),
    facebook_url: str = Form(""),
    youtube_url: str = Form(""),
    linkedin_url: str = Form(""),
    x_url: str = Form(""),
    manual_upi_id: str = Form(""),
    manual_upi_payee_name: str = Form(""),
    character_name: str = Form("Bhoomi Guide"),
    primary_color: str = Form("#184f3a"),
    secondary_color: str = Form("#8d5b35"),
    accent_color: str = Form("#d9a441"),
    surface_color: str = Form("#f7f3e8"),
    text_color: str = Form("#17211b"),
    store_enabled: bool = Form(False),
    retail_enabled: bool = Form(False),
    cod_enabled: bool = Form(False),
    manual_upi_enabled: bool = Form(False),
    wholesale_enabled: bool = Form(False),
    lab_enabled: bool = Form(False),
    batch_verification_enabled: bool = Form(False),
    kannada_enabled: bool = Form(False),
    telugu_enabled: bool = Form(False),
    character_enabled: bool = Form(False),
    ai_enabled: bool = Form(False),
    lab_photo_1: UploadFile | None = File(None),
    lab_photo_2: UploadFile | None = File(None),
    lab_photo_3: UploadFile | None = File(None),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_permission(request, db, "settings.edit")
    ensure_csrf(request, csrf_token)
    try:
        # Homepage quality-lab carousel: each uploaded file replaces its slot;
        # slots without a new upload keep the current image.
        base_site = get_public_settings(db)
        lab_slides = [dict(slide) for slide in lab_gallery_from_site(base_site)]
        for slot, upload in enumerate((lab_photo_1, lab_photo_2, lab_photo_3), start=1):
            if upload is None or not upload.filename:
                continue
            if slot > len(lab_slides):
                continue
            content = await upload.read(get_settings().max_upload_bytes + 1)
            if len(content) > get_settings().max_upload_bytes:
                raise ValueError("Lab photo exceeds the configured upload limit")
            stored_url = store_product_image_upload(
                content,
                media_dir=get_settings().media_dir,
                filename_prefix=f"lab-{slot}",
            )
            lab_slides[slot - 1]["src"] = stored_url
        phones = validate_phone_list([primary_phone, *additional_phones.splitlines()])
        whatsapps = validate_phone_list(whatsapp_numbers.splitlines() or [primary_phone])
        emails = [
            primary_email.strip().lower(),
            *[e.strip().lower() for e in additional_emails.splitlines() if e.strip()],
        ]
        if any("@" not in email for email in emails):
            raise ValueError("Enter valid email addresses")
        social_urls = {
            "instagram": validate_public_url(instagram_url),
            "facebook": validate_public_url(facebook_url),
            "youtube": validate_public_url(youtube_url),
            "linkedin": validate_public_url(linkedin_url),
            "x": validate_public_url(x_url),
        }
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", primary_color):
            raise ValueError("Primary color must be a six-digit CSS hex color")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent_color):
            raise ValueError("Accent color must be a six-digit CSS hex color")
        palette = validate_theme_palette(
            primary=primary_color,
            secondary=secondary_color,
            accent=accent_color,
            surface=surface_color,
            text=text_color,
        )
        values = {
            "brand_name": brand_name.strip(),
            "legal_business_name": legal_business_name.strip(),
            "tagline": tagline.strip(),
            "primary_phone": phones[0],
            "support_phones": phones,
            "primary_email": emails[0],
            "support_emails": emails,
            "whatsapp_numbers": ["".join(ch for ch in number if ch.isdigit()) for number in whatsapps],
            "business_address": business_address.strip(),
            "business_hours": business_hours.strip(),
            "gstin": validate_gstin(gstin),
            "state": state.strip(),
            "supplier_state_code": supplier_state_code.strip(),
            "invoice_prefix": invoice_prefix.strip().upper(),
            "invoice_logo_url": validate_public_url(invoice_logo_url),
            "authorized_signatory": authorized_signatory.strip(),
            "invoice_terms": invoice_terms.strip()[:1000],
            "bank_details": bank_details.strip()[:1000],
            "reverse_charge_applicable": reverse_charge_applicable,
            "invoice_configuration_verified": invoice_configuration_verified,
            "social_urls": social_urls,
            "manual_upi_id": manual_upi_id.strip(),
            "manual_upi_payee_name": manual_upi_payee_name.strip(),
            "lab_gallery_json": json.dumps(lab_slides),
            "character_name": character_name.strip(),
            **palette,
        }
        if not re.fullmatch(r"\d{2}", values["supplier_state_code"]):
            raise ValueError("GST state code must contain exactly two digits")
        # Keep the prefix short enough that PREFIX/FY/NNNNN stays unique and
        # inside the 50-character document_number column.
        if not re.fullmatch(r"[A-Z0-9/-]{1,6}", values["invoice_prefix"]):
            raise ValueError("Invoice prefix may contain 1-6 letters, numbers, slash or hyphen")
        for key, value in values.items():
            set_setting(db, key, value)
        flag_values = {
            "STORE_ENABLED": store_enabled,
            "RETAIL_ENABLED": retail_enabled,
            "COD_ENABLED": cod_enabled,
            "MANUAL_UPI_ENABLED": manual_upi_enabled,
            "WHOLESALE_ENABLED": wholesale_enabled,
            "LAB_MODULE_ENABLED": lab_enabled,
            "BATCH_VERIFICATION_ENABLED": batch_verification_enabled,
            "KANNADA_ENABLED": kannada_enabled,
            "TELUGU_ENABLED": telugu_enabled,
            "CHARACTER_ENABLED": character_enabled,
            "AI_ASSISTANT_ENABLED": ai_enabled,
        }
        for key, enabled in flag_values.items():
            set_feature_flag(db, key, enabled)
        audit(db, user.id, "update", "site_settings", "public", "Brand, contacts, theme and flags")
        db.commit()
        _flash(request, "Settings saved and published across the site.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/settings", status_code=303)


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "users.manage")
    users = list(db.scalars(select(AdminUser).order_by(AdminUser.id)).all())
    return templates.TemplateResponse(
        request,
        "admin/users.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            users=users,
            roles=sorted(ROLE_PERMISSIONS),
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/users")
def user_create(
    request: Request,
    email: str = Form(...),
    display_name: str = Form(...),
    role: str = Form(...),
    password: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    actor = require_permission(request, db, "users.manage")
    ensure_csrf(request, csrf_token)
    try:
        if role not in ROLE_PERMISSIONS:
            raise ValueError("Unsupported role")
        if db.scalar(select(AdminUser.id).where(AdminUser.email == email.lower().strip())):
            raise ValueError("An admin user already uses this email")
        user = AdminUser(
            email=email.lower().strip(),
            display_name=display_name.strip()[:160],
            role=role,
            password_hash=hash_password(password),
        )
        db.add(user)
        db.flush()
        audit(db, actor.id, "create", "admin_user", str(user.id), f"role={role}")
        db.commit()
        _flash(request, f"Admin user {user.email} created.")
    except ValueError as exc:
        db.rollback()
        _flash(request, str(exc), "error")
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/users/{user_id}/toggle")
def user_toggle(
    user_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    actor = require_permission(request, db, "users.manage")
    ensure_csrf(request, csrf_token)
    target = db.get(AdminUser, user_id)
    if not target:
        raise HTTPException(status_code=404)
    if target.id == actor.id:
        _flash(request, "You cannot deactivate your own active session.", "error")
        return RedirectResponse("/admin/users", status_code=303)
    if target.is_active and "*" in ROLE_PERMISSIONS.get(target.role, set()):
        other_full_admins = (
            db.scalar(
                select(func.count(AdminUser.id)).where(
                    AdminUser.id != target.id,
                    AdminUser.is_active.is_(True),
                    AdminUser.role.in_([role for role, perms in ROLE_PERMISSIONS.items() if "*" in perms]),
                )
            )
            or 0
        )
        if other_full_admins == 0:
            _flash(request, "Cannot deactivate the last active full-access administrator.", "error")
            return RedirectResponse("/admin/users", status_code=303)
    target.is_active = not target.is_active
    audit(db, actor.id, "toggle", "admin_user", str(target.id), f"active={target.is_active}")
    db.commit()
    _flash(request, f"{target.email} {'activated' if target.is_active else 'deactivated'}.")
    return RedirectResponse("/admin/users", status_code=303)


@router.get("/audit", response_class=HTMLResponse)
def audit_page(request: Request, db: Session = Depends(get_db)):
    user = require_permission(request, db, "audit.read")
    logs = list(db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(300)).all())
    return templates.TemplateResponse(
        request,
        "admin/audit.html",
        template_context(
            request,
            site=get_public_settings(db),
            user=user,
            logs=logs,
            flash=_pop_flash(request),
            csrf_token=ensure_session_csrf(request),
        ),
    )
