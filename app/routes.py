from __future__ import annotations

import json
import re
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.ai.provider import ChatMessage
from app.ai.service import answer_website_question
from app.auth.customer_service import (
    authenticate_google_customer,
    authenticate_microsoft_customer,
    clear_customer_session,
    get_current_customer,
    send_email_otp,
    set_customer_session,
    verify_email_otp,
)
from app.auth.models import AdminLoginAttempt
from app.auth.service import login_is_rate_limited, record_login_attempt
from app.catalog.models import Category, Product
from app.catalog.service import (
    get_published_product,
    product_available_stock,
    published_products,
    variant_available_stock,
)
from app.commerce.invoice_service import create_order_document, get_or_create_order_document
from app.commerce.models import Cart, CartItem, Order
from app.commerce.pdf_service import render_invoice_pdf
from app.commerce.service import (
    add_to_cart,
    cart_details,
    create_retail_order,
    get_or_create_cart,
    update_cart_item,
)
from app.content.models import ContactEnquiry, ContentPage
from app.content.pages import PAGES
from app.content.service import get_published_page
from app.core.config import get_settings
from app.core.security import ensure_csrf, ensure_session_csrf, rotate_session
from app.database.session import get_db
from app.lab.files import resolve_private_file
from app.lab.models import LabBatch, LabReport
from app.lab.service import public_batch
from app.notifications.service import enqueue_notification
from app.settings.service import feature_enabled, get_public_settings
from app.shipping.service import ShippingEstimate, estimate_shipping
from app.web import template_context, templates
from app.wholesale.models import WholesaleApplication, WholesaleQuote
from app.wholesale.service import (
    authenticate_wholesale,
    create_quote,
    require_wholesale,
    set_initial_password,
)

router = APIRouter()


LOCALE_FEATURE_FLAGS = {"kn": "KANNADA_ENABLED", "te": "TELUGU_ENABLED"}

# Bundled, licence-cleared defaults for the home-page quality-lab carousel.
# Admins can replace every slot from Admin -> Settings without touching code.
LAB_GALLERY_DEFAULTS: list[dict[str, str]] = [
    {
        "src": "/static/img/lab/lab-indian-microbiology.webp",
        "title": "Microbial Culture & Bio-Safety Screening",
        "text": "Sterile laminar-hood plating verifies beneficial microbial counts and pathogen freedom.",
        "credit": "Photo: CDC Global India / Wikimedia Commons, CC BY 2.0.",
    },
    {
        "src": "/static/img/lab/lab-indian-soil-testing.webp",
        "title": "Batch Inspection & Soil Testing Bench",
        "text": "Indian laboratory technicians record physical properties, moisture, and batch stability.",
        "credit": "Photo: Wikimedia Commons contributor, CC BY-SA 4.0.",
    },
    {
        "src": "/static/img/lab/lab-soil-indicator-assay.webp",
        "title": "pH & Organic Carbon Indicator Assay",
        "text": "Controlled colorimetric extraction verifies balanced soil reaction and nutrient availability.",
        "credit": "Photo: Wikimedia Commons contributor, CC BY-SA 4.0.",
    },
    {
        "src": "/static/img/lab/lab-indian-chemistry-bench.webp",
        "title": "Analytical Chemistry & Titration Facility",
        "text": "Dedicated volumetric and instrumentation benches validate every dispatched lot.",
        "credit": "Photo: Guglani / Wikimedia Commons, CC BY-SA 4.0.",
    },
]


def lab_gallery_from_site(site: dict[str, object]) -> list[dict[str, str]]:
    """Resolve the lab-carousel slides: admin-uploaded images first, bundled defaults otherwise."""
    raw = str(site.get("lab_gallery_json") or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        slides: list[dict[str, str]] = []
        for item in parsed[:5] if isinstance(parsed, list) else []:
            src = str(item.get("src") or "").strip() if isinstance(item, dict) else ""
            if not src.startswith("/"):
                continue
            slides.append(
                {
                    "src": src,
                    "title": str(item.get("title") or "").strip()[:120],
                    "text": str(item.get("text") or "").strip()[:300],
                    "credit": str(item.get("credit") or "").strip()[:200],
                }
            )
        if slides:
            return slides
    return LAB_GALLERY_DEFAULTS


def locale_or_404(locale: str, db: Session | None = None) -> str:
    if locale not in {"en", *LOCALE_FEATURE_FLAGS}:
        raise HTTPException(status_code=404)
    flag = LOCALE_FEATURE_FLAGS.get(locale)
    if flag and db is not None and not feature_enabled(db, flag):
        raise HTTPException(status_code=404, detail="This language is not published yet")
    return locale


def require_feature(db: Session, key: str) -> None:
    if not feature_enabled(db, key):
        raise HTTPException(status_code=404, detail="Feature is unavailable")


def client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trust_proxy_headers:
        # The right-most entry is appended by our own proxy and cannot be spoofed
        # by the client (left-most entries are attacker-controlled).
        forwarded = [hop.strip() for hop in request.headers.get("x-forwarded-for", "").split(",") if hop.strip()]
        if forwarded:
            return forwarded[-1][:64]
    return (request.client.host if request.client else "unknown")[:64]


# Public order lookups are gated by a per-session counter AND this persistent,
# server-side per-IP window. The session layer alone is not enough: an attacker
# scripting the lookup can drop cookies between requests and reset it.
_LOOKUP_WINDOW_MINUTES = 15
_LOOKUP_MAX_FAILURES_PER_WINDOW = 12


def _lookup_pseudonym(ip_address: str) -> str:
    return f"order-lookup:{ip_address}"


def _lookup_rate_limited(db: Session, ip_address: str) -> bool:
    """Persistent per-IP throttle for order lookups.

    Reuses the AdminLoginAttempt table with a dedicated pseudo-email so these
    failures never interact with admin-login lockout thresholds.
    """
    window_start = datetime.now(UTC) - timedelta(minutes=_LOOKUP_WINDOW_MINUTES)
    failures = db.scalar(
        select(func.count(AdminLoginAttempt.id)).where(
            AdminLoginAttempt.succeeded.is_(False),
            AdminLoginAttempt.created_at >= window_start,
            AdminLoginAttempt.email == _lookup_pseudonym(ip_address),
        )
    )
    return bool(failures and failures >= _LOOKUP_MAX_FAILURES_PER_WINDOW)


def record_lookup_failure(db: Session, ip_address: str) -> None:
    # The IP lives inside the pseudo-email key only. Leaving the ip_address
    # column blank keeps admin-login lockouts (which match on that column)
    # completely unaffected by public lookup traffic from the same address.
    db.add(
        AdminLoginAttempt(
            email=_lookup_pseudonym(ip_address),
            ip_address="",
            succeeded=False,
        )
    )


def cart_for_request(request: Request, db: Session) -> Cart:
    token = request.cookies.get("cart_token")
    cart = get_or_create_cart(db, token)
    # A new cart is inserted during a GET as well as during mutations. Commit it
    # before the response reaches the separate database-backed session middleware;
    # otherwise SQLite keeps a write transaction open and the session cookie write
    # can fail with ``database is locked`` on the real Uvicorn server.
    if not token or cart.token != token:
        db.commit()
        db.refresh(cart)
    return cart


def html_with_cart_cookie(response: Response, cart: Cart) -> Response:
    response.set_cookie(
        "cart_token",
        cart.token,
        httponly=True,
        secure=get_settings().session_https_only,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
        path="/",
    )
    return response


def render_checkout(
    request: Request,
    db: Session,
    *,
    locale: str,
    cart: Cart,
    error: str | None = None,
    form_data: dict[str, str] | None = None,
    status_code: int = 200,
) -> Response:
    rows, subtotal = cart_details(db, cart)
    site = get_public_settings(db)
    customer = get_current_customer(request, db)
    merged_form_data = dict(form_data or {})
    if customer:
        merged_form_data.setdefault("customer_name", customer.full_name or "")
        merged_form_data.setdefault("phone", customer.phone or "")
        merged_form_data.setdefault("email", customer.email or "")
        if customer.saved_address:
            merged_form_data.setdefault("address", customer.saved_address or "")
            merged_form_data.setdefault("city", customer.saved_city or "")
            merged_form_data.setdefault("district", customer.saved_district or "")
            merged_form_data.setdefault("pincode", customer.saved_pincode or "")

    shipping_estimate: ShippingEstimate | None = None
    pincode = merged_form_data.get("pincode", "").strip()
    if pincode:
        try:
            shipping_estimate = estimate_shipping(db, pincode=pincode, subtotal_minor=subtotal)
        except ValueError:
            shipping_estimate = None
    response = templates.TemplateResponse(
        request,
        "checkout.html",
        template_context(
            request,
            site=site,
            locale=locale,
            rows=rows,
            subtotal=subtotal,
            error=error,
            form_data=merged_form_data,
            customer=customer,
            cod_enabled=feature_enabled(db, "COD_ENABLED"),
            manual_upi_enabled=feature_enabled(db, "MANUAL_UPI_ENABLED") and bool(site.get("manual_upi_id")),
            shipping_estimate=shipping_estimate,
            csrf_token=ensure_session_csrf(request),
        ),
        status_code=status_code,
    )
    return html_with_cart_cookie(response, cart)


@router.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/en/", status_code=307)


@router.get("/{locale}/admin", include_in_schema=False)
@router.get("/{locale}/admin/", include_in_schema=False)
@router.get("/{locale}/admin/login", include_in_schema=False)
def localized_admin_entry(locale: str) -> RedirectResponse:
    locale_or_404(locale)
    return RedirectResponse("/admin/login", status_code=307)


@router.get("/{locale}/", response_class=HTMLResponse)
def home(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    site = get_public_settings(db)
    products = published_products(db)[:6]
    categories = list(db.scalars(select(Category).where(Category.is_active.is_(True)).order_by(Category.name)))
    stock_map = {product.id: product_available_stock(db, product) for product in products}
    return templates.TemplateResponse(
        request,
        "home.html",
        template_context(
            request,
            site=site,
            locale=locale,
            products=products,
            categories=categories,
            stock_map=stock_map,
            lab_gallery=lab_gallery_from_site(site),
            character_enabled=feature_enabled(db, "CHARACTER_ENABLED"),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/{locale}/shop", response_class=HTMLResponse)
def shop(
    locale: str,
    request: Request,
    q: str | None = None,
    audience: str | None = None,
    category: str | None = None,
    in_stock: bool = False,
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    products = published_products(
        db,
        q,
        audience=audience,
        category_slug=category,
        in_stock_only=in_stock,
    )
    stock_map = {product.id: product_available_stock(db, product) for product in products}
    categories = list(db.scalars(select(Category).where(Category.is_active.is_(True)).order_by(Category.name)))
    return templates.TemplateResponse(
        request,
        "shop.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            products=products,
            categories=categories,
            stock_map=stock_map,
            query=q or "",
            selected_audience=audience or "",
            selected_category=category or "",
            in_stock=in_stock,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/{locale}/product-finder", response_class=HTMLResponse)
def product_finder(
    locale: str,
    request: Request,
    audience: str = "",
    need: str = "",
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    need_terms = {
        "soil-health": "soil",
        "composting": "compost",
        "root-support": "root",
        "home-garden": "garden",
    }
    query = need_terms.get(need, "")
    selected_audience = audience if audience in {"farmers", "home_garden"} else ""
    products = (
        published_products(
            db,
            query or None,
            audience=selected_audience or None,
            in_stock_only=True,
        )
        if (need or selected_audience)
        else []
    )
    stock_map = {product.id: product_available_stock(db, product) for product in products}
    return templates.TemplateResponse(
        request,
        "product_finder.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            products=products,
            stock_map=stock_map,
            selected_audience=selected_audience,
            selected_need=need,
            searched=bool(need or selected_audience),
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/{locale}/products/{slug}", response_class=HTMLResponse)
def product_detail(locale: str, slug: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    product = get_published_product(db, slug)
    if not product:
        raise HTTPException(status_code=404)
    variants = [variant for variant in product.variants if variant.is_active]
    stock_by_variant = {variant.id: variant_available_stock(db, variant.id) for variant in variants}
    offers = []
    for variant in variants:
        stock = stock_by_variant[variant.id]
        offers.append(
            {
                "@type": "Offer",
                "priceCurrency": "INR",
                "price": f"{variant.retail_price_minor / 100:.2f}",
                "availability": ("https://schema.org/InStock" if stock > 0 else "https://schema.org/OutOfStock"),
                "sku": variant.sku,
                "url": str(request.url),
            }
        )
    schema = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": product.name,
        "description": product.short_description,
        "sku": variants[0].sku if variants else "",
        "image": [product.image_url] if product.image_url else [],
        "brand": {"@type": "Brand", "name": get_public_settings(db)["brand_name"]},
        "offers": offers,
    }
    related = [
        item
        for item in published_products(db, audience=product.audience if product.audience != "both" else None)
        if item.id != product.id
    ][:3]
    return templates.TemplateResponse(
        request,
        "product.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            product=product,
            variants=variants,
            stock_by_variant=stock_by_variant,
            product_schema=schema,
            related_products=related,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/cart/add")
def cart_add(
    locale: str,
    request: Request,
    variant_id: int = Form(...),
    quantity: int = Form(1),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    ensure_csrf(request, csrf_token)
    cart = cart_for_request(request, db)
    try:
        add_to_cart(db, cart, variant_id, quantity)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response = RedirectResponse(f"/{locale}/cart", status_code=303)
    return html_with_cart_cookie(response, cart)


@router.post("/{locale}/cart/items/{item_id}")
def cart_update(
    locale: str,
    item_id: int,
    request: Request,
    quantity: int = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    ensure_csrf(request, csrf_token)
    cart = cart_for_request(request, db)
    try:
        update_cart_item(db, cart, item_id, quantity)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response = RedirectResponse(f"/{locale}/cart", status_code=303)
    return html_with_cart_cookie(response, cart)


@router.post("/{locale}/cart/items/{item_id}/remove")
def cart_remove(
    locale: str,
    item_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    ensure_csrf(request, csrf_token)
    cart = cart_for_request(request, db)
    try:
        update_cart_item(db, cart, item_id, 0)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response = RedirectResponse(f"/{locale}/cart", status_code=303)
    return html_with_cart_cookie(response, cart)


@router.get("/{locale}/cart", response_class=HTMLResponse)
def cart_view(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    cart = cart_for_request(request, db)
    rows, subtotal = cart_details(db, cart)
    response = templates.TemplateResponse(
        request,
        "cart.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            cart=cart,
            rows=rows,
            subtotal=subtotal,
            csrf_token=ensure_session_csrf(request),
        ),
    )
    return html_with_cart_cookie(response, cart)


@router.get("/{locale}/checkout", response_class=HTMLResponse)
def checkout_form(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    cart = cart_for_request(request, db)
    rows, _ = cart_details(db, cart)
    if not rows:
        return RedirectResponse(f"/{locale}/cart", status_code=303)
    return render_checkout(request, db, locale=locale, cart=cart)


@router.post("/{locale}/checkout")
def checkout_submit(
    locale: str,
    request: Request,
    customer_name: str = Form(...),
    phone: str = Form(...),
    alternate_phone: str = Form(""),
    email: str = Form(""),
    customer_gstin: str = Form(""),
    address: str = Form(...),
    city: str = Form("Local"),
    district: str = Form("Karnataka"),
    state: str = Form("Karnataka"),
    pincode: str = Form(...),
    delivery_notes: str = Form(""),
    payment_method: str = Form("cod"),
    payment_reference: str = Form(""),
    terms_accepted: str | None = Form(None),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "STORE_ENABLED")
    require_feature(db, "RETAIL_ENABLED")
    ensure_csrf(request, csrf_token)
    cart = cart_for_request(request, db)
    form_data = {
        "customer_name": customer_name,
        "phone": phone,
        "alternate_phone": alternate_phone,
        "email": email,
        "customer_gstin": customer_gstin,
        "address": address,
        "city": city,
        "district": district,
        "state": state,
        "pincode": pincode,
        "delivery_notes": delivery_notes,
        "payment_method": payment_method,
        "payment_reference": payment_reference,
    }
    if not terms_accepted:
        return render_checkout(
            request,
            db,
            locale=locale,
            cart=cart,
            error="Please accept the ordering and policy terms.",
            form_data=form_data,
            status_code=422,
        )
    _, subtotal = cart_details(db, cart)
    try:
        shipping = estimate_shipping(db, pincode=pincode, subtotal_minor=subtotal)
    except ValueError as exc:
        return render_checkout(
            request, db, locale=locale, cart=cart, error=str(exc), form_data=form_data, status_code=422
        )
    if not shipping.serviceable:
        return render_checkout(
            request, db, locale=locale, cart=cart, error=shipping.message, form_data=form_data, status_code=422
        )
    if payment_method == "cod" and not shipping.cod_enabled:
        return render_checkout(
            request,
            db,
            locale=locale,
            cart=cart,
            error="Cash on delivery is unavailable for this pincode.",
            form_data=form_data,
            status_code=422,
        )
    if payment_method == "cod" and not feature_enabled(db, "COD_ENABLED"):
        return render_checkout(
            request,
            db,
            locale=locale,
            cart=cart,
            error="Cash on delivery is currently unavailable.",
            form_data=form_data,
            status_code=400,
        )
    if payment_method == "manual_upi":
        site = get_public_settings(db)
        if not feature_enabled(db, "MANUAL_UPI_ENABLED") or not site.get("manual_upi_id"):
            return render_checkout(
                request,
                db,
                locale=locale,
                cart=cart,
                error="Manual UPI is currently unavailable.",
                form_data=form_data,
                status_code=400,
            )
        if len(payment_reference.strip()) < 4:
            return render_checkout(
                request,
                db,
                locale=locale,
                cart=cart,
                error="Enter the UPI transaction reference after completing payment.",
                form_data=form_data,
                status_code=422,
            )
    try:
        order = create_retail_order(
            db,
            cart,
            customer_name=customer_name,
            phone=phone,
            alternate_phone=alternate_phone,
            email=email,
            customer_gstin=customer_gstin,
            address=address,
            city=city,
            district=district,
            state=state,
            pincode=pincode,
            delivery_notes=delivery_notes,
            payment_method=payment_method,
            payment_reference=payment_reference,
            shipping=shipping,
            notification_recipient=str(get_public_settings(db).get("primary_email", "")),
        )
        create_order_document(db, order, site=get_public_settings(db))
        current_cust = get_current_customer(request, db)
        if current_cust:
            order.customer_id = current_cust.id
            current_cust.saved_address = address
            current_cust.saved_city = city
            current_cust.saved_district = district
            current_cust.saved_pincode = pincode
        db.commit()
    except ValueError as exc:
        db.rollback()
        status_code = 409 if "inventory" in str(exc).lower() else 422
        return render_checkout(
            request,
            db,
            locale=locale,
            cart=cart,
            error=str(exc),
            form_data=form_data,
            status_code=status_code,
        )
    return RedirectResponse(f"/{locale}/orders/{order.tracking_token}", status_code=303)


@router.get("/{locale}/orders/track", response_class=HTMLResponse)
def order_lookup_form(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    return templates.TemplateResponse(
        request,
        "order_lookup.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            csrf_token=ensure_session_csrf(request),
            error=None,
        ),
    )


@router.post("/{locale}/orders/track")
def order_lookup_submit(
    locale: str,
    request: Request,
    order_number: str = Form(...),
    phone: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    ensure_csrf(request, csrf_token)
    ip_address = client_ip(request)
    failures = int(request.session.get("order_lookup_failures", 0) or 0)
    if failures >= 6 or _lookup_rate_limited(db, ip_address):
        raise HTTPException(status_code=429, detail="Too many lookup attempts. Try again later.")
    order = db.scalar(select(Order).where(Order.order_number == order_number.strip().upper()))
    supplied_digits = "".join(ch for ch in phone if ch.isdigit())
    stored_digits = "".join(ch for ch in order.phone if ch.isdigit()) if order else ""
    if not order or len(supplied_digits) < 10 or supplied_digits[-10:] != stored_digits[-10:]:
        request.session["order_lookup_failures"] = failures + 1
        record_lookup_failure(db, ip_address)
        db.commit()
        return templates.TemplateResponse(
            request,
            "order_lookup.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                csrf_token=ensure_session_csrf(request),
                error="Order number and mobile number did not match.",
            ),
            status_code=404,
        )
    request.session.pop("order_lookup_failures", None)
    return RedirectResponse(f"/{locale}/orders/{order.tracking_token}", status_code=303)


@router.get("/{locale}/orders/{tracking_token}", response_class=HTMLResponse)
def order_track(locale: str, tracking_token: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.histories),
            selectinload(Order.payment_events),
            selectinload(Order.invoice),
        )
        .where(Order.tracking_token == tracking_token)
    )
    if not order:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(
        request,
        "order.html",
        template_context(request, site=get_public_settings(db), locale=locale, order=order),
    )


@router.get("/{locale}/orders/{tracking_token}/document", response_class=HTMLResponse)
def order_document(locale: str, tracking_token: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.invoice))
        .where(Order.tracking_token == tracking_token)
    )
    if not order:
        raise HTTPException(status_code=404)
    invoice = get_or_create_order_document(db, order, site=get_public_settings(db))
    return templates.TemplateResponse(
        request,
        "order_document.html",
        template_context(request, site=get_public_settings(db), locale=locale, order=order, invoice=invoice),
    )


@router.get("/{locale}/wholesale/apply", response_class=HTMLResponse)
def wholesale_form(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    return templates.TemplateResponse(
        request,
        "wholesale.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            csrf_token=ensure_session_csrf(request),
            submitted=False,
            error=None,
        ),
    )


@router.post("/{locale}/wholesale/apply", response_class=HTMLResponse)
def wholesale_submit(
    locale: str,
    request: Request,
    business_name: str = Form(...),
    contact_name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(""),
    gstin: str = Form(""),
    business_type: str = Form(...),
    expected_volume: str = Form(""),
    service_district: str = Form(""),
    notes: str = Form(""),
    company_website: str = Form(""),  # honeypot
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    ensure_csrf(request, csrf_token)
    if company_website.strip():
        return templates.TemplateResponse(
            request,
            "wholesale.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                csrf_token=ensure_session_csrf(request),
                submitted=True,
                error=None,
            ),
        )
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
        return templates.TemplateResponse(
            request,
            "wholesale.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                csrf_token=ensure_session_csrf(request),
                submitted=False,
                error="A valid email is required for secure account setup.",
            ),
            status_code=422,
        )
    application = WholesaleApplication(
        business_name=business_name.strip()[:200],
        contact_name=contact_name.strip()[:200],
        phone=phone.strip()[:30],
        email=email.strip().lower()[:320],
        gstin=gstin.strip().upper()[:15] or None,
        business_type=business_type.strip()[:60],
        expected_volume=expected_volume.strip()[:200],
        service_district=service_district.strip()[:120],
        notes=notes.strip()[:2000],
    )
    db.add(application)
    db.flush()
    enqueue_notification(
        db,
        event_type="wholesale_application",
        recipient=str(get_public_settings(db).get("primary_email", "")),
        channel="admin",
        payload={"application_id": application.id, "business_name": application.business_name},
    )
    db.commit()
    return templates.TemplateResponse(
        request,
        "wholesale.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            csrf_token=ensure_session_csrf(request),
            submitted=True,
            error=None,
        ),
    )


@router.get("/{locale}/wholesale/setup/{token}", response_class=HTMLResponse)
def wholesale_setup_form(locale: str, token: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    return templates.TemplateResponse(
        request,
        "wholesale_setup.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            token=token,
            error=None,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/wholesale/setup/{token}", response_class=HTMLResponse)
def wholesale_setup_submit(
    locale: str,
    token: str,
    request: Request,
    password: str = Form(...),
    password_confirm: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    ensure_csrf(request, csrf_token)
    if password != password_confirm:
        return templates.TemplateResponse(
            request,
            "wholesale_setup.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                token=token,
                error="Passwords do not match",
                csrf_token=ensure_session_csrf(request),
            ),
            status_code=422,
        )
    try:
        set_initial_password(db, token, password)
        db.commit()
    except ValueError as exc:
        db.rollback()
        return templates.TemplateResponse(
            request,
            "wholesale_setup.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                token=token,
                error=str(exc),
                csrf_token=ensure_session_csrf(request),
            ),
            status_code=409,
        )
    return RedirectResponse(f"/{locale}/wholesale/login", status_code=303)


@router.get("/{locale}/wholesale/login", response_class=HTMLResponse)
def wholesale_login_form(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    return templates.TemplateResponse(
        request,
        "wholesale_login.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            error=None,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/wholesale/login", response_class=HTMLResponse)
def wholesale_login(
    locale: str,
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    ensure_csrf(request, csrf_token)
    attempt_email = f"wholesale:{email.lower().strip()}"
    ip_address = client_ip(request)
    if login_is_rate_limited(db, email=attempt_email, ip_address=ip_address):
        return templates.TemplateResponse(
            request,
            "wholesale_login.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                error="Too many failed attempts. Try again later or contact support.",
                csrf_token=ensure_session_csrf(request),
            ),
            status_code=429,
        )
    account = authenticate_wholesale(db, email, password)
    record_login_attempt(db, email=attempt_email, ip_address=ip_address, succeeded=bool(account))
    if not account:
        db.commit()
        return templates.TemplateResponse(
            request,
            "wholesale_login.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                error="Invalid credentials or inactive account",
                csrf_token=ensure_session_csrf(request),
            ),
            status_code=401,
        )
    db.commit()
    request.session.clear()
    rotate_session(request)
    request.session["wholesale_account_id"] = account.id
    ensure_session_csrf(request)
    return RedirectResponse(f"/{locale}/wholesale/account", status_code=303)


@router.post("/{locale}/wholesale/logout")
def wholesale_logout(
    locale: str,
    request: Request,
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    ensure_csrf(request, csrf_token)
    request.session.pop("wholesale_account_id", None)
    # Rotate the underlying session row so a stolen cookie cannot outlive logout.
    rotate_session(request)
    return RedirectResponse(f"/{locale}/", status_code=303)


@router.get("/{locale}/wholesale/account", response_class=HTMLResponse)
def wholesale_account(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    account = require_wholesale(request, db)
    products = [
        product
        for product in published_products(db)
        if any(variant.is_active and variant.wholesale_price_minor is not None for variant in product.variants)
    ]
    quotes = list(
        db.scalars(
            select(WholesaleQuote)
            .options(selectinload(WholesaleQuote.items))
            .where(WholesaleQuote.account_id == account.id)
            .order_by(WholesaleQuote.id.desc())
        ).unique()
    )
    return templates.TemplateResponse(
        request,
        "wholesale_account.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            account=account,
            products=products,
            quotes=quotes,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/wholesale/quotes")
def wholesale_quote_submit(
    locale: str,
    request: Request,
    variant_id: int = Form(...),
    quantity: int = Form(...),
    notes: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "WHOLESALE_ENABLED")
    ensure_csrf(request, csrf_token)
    account = require_wholesale(request, db)
    try:
        create_quote(db, account, variant_id=variant_id, quantity=quantity, notes=notes)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RedirectResponse(f"/{locale}/wholesale/account", status_code=303)


@router.get("/{locale}/quality/verify", response_class=HTMLResponse)
def batch_lookup_form(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "LAB_MODULE_ENABLED")
    require_feature(db, "BATCH_VERIFICATION_ENABLED")
    return templates.TemplateResponse(
        request,
        "batch_lookup.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            csrf_token=ensure_session_csrf(request),
            error=None,
        ),
    )


@router.post("/{locale}/quality/verify")
def batch_lookup_submit(
    locale: str,
    request: Request,
    batch_code: str = Form(...),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    require_feature(db, "LAB_MODULE_ENABLED")
    require_feature(db, "BATCH_VERIFICATION_ENABLED")
    ensure_csrf(request, csrf_token)
    code = batch_code.strip()[:100]
    batch = db.scalar(select(LabBatch).where(LabBatch.batch_code == code, LabBatch.status == "published"))
    if not batch:
        return templates.TemplateResponse(
            request,
            "batch_lookup.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                csrf_token=ensure_session_csrf(request),
                error="No published report was found for that batch code.",
            ),
            status_code=404,
        )
    return RedirectResponse(f"/{locale}/quality/batch/{batch.public_token}", status_code=303)


@router.get("/{locale}/quality/batch/{token}", response_class=HTMLResponse)
def verify_batch(locale: str, token: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    require_feature(db, "LAB_MODULE_ENABLED")
    require_feature(db, "BATCH_VERIFICATION_ENABLED")
    batch = public_batch(db, token)
    if not batch:
        raise HTTPException(status_code=404)
    product = db.get(Product, batch.product_id)
    reports = [report for report in batch.reports if report.is_published and not report.is_superseded]
    return templates.TemplateResponse(
        request,
        "batch.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            batch=batch,
            product=product,
            reports=reports,
        ),
    )


@router.get("/{locale}/quality/batch/{token}/reports/{report_id}/download")
def public_lab_report_download(
    locale: str, token: str, report_id: int, request: Request, db: Session = Depends(get_db)
):
    locale_or_404(locale, db)
    require_feature(db, "LAB_MODULE_ENABLED")
    batch = public_batch(db, token)
    if not batch:
        raise HTTPException(status_code=404)
    report = db.scalar(
        select(LabReport).where(
            LabReport.id == report_id,
            LabReport.batch_id == batch.id,
            LabReport.is_published.is_(True),
            LabReport.is_superseded.is_(False),
        )
    )
    if not report or not report.file_storage_key:
        raise HTTPException(status_code=404)
    try:
        path = resolve_private_file(get_settings().media_dir, report.file_storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Published report file is unavailable") from exc
    response = FileResponse(path, media_type="application/pdf", filename=report.original_filename or path.name)
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@router.get("/{locale}/contact", response_class=HTMLResponse)
def contact_form(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    return templates.TemplateResponse(
        request,
        "contact.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            submitted=False,
            error=None,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/contact", response_class=HTMLResponse)
def contact_submit(
    locale: str,
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(""),
    enquiry_type: str = Form("general"),
    message: str = Form(...),
    company_website: str = Form(""),  # honeypot: real users never see or fill this
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    ensure_csrf(request, csrf_token)
    if company_website.strip():
        # Silent drop: respond like a success so bots do not learn the trap.
        return templates.TemplateResponse(
            request,
            "contact.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                submitted=True,
                error=None,
                csrf_token=ensure_session_csrf(request),
            ),
        )
    if len(full_name.strip()) < 2 or len(phone.strip()) < 8 or len(message.strip()) < 10:
        return templates.TemplateResponse(
            request,
            "contact.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                submitted=False,
                error="Please provide complete contact information.",
                csrf_token=ensure_session_csrf(request),
            ),
            status_code=422,
        )
    enquiry = ContactEnquiry(
        full_name=full_name.strip()[:200],
        phone=phone.strip()[:30],
        email=email.strip().lower()[:320] or None,
        enquiry_type=enquiry_type.strip()[:60],
        message=message.strip()[:5000],
    )
    db.add(enquiry)
    db.flush()
    enqueue_notification(
        db,
        event_type="contact_enquiry",
        recipient=str(get_public_settings(db).get("primary_email", "")),
        channel="admin",
        payload={"enquiry_id": enquiry.id, "enquiry_type": enquiry.enquiry_type},
    )
    db.commit()
    return templates.TemplateResponse(
        request,
        "contact.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            submitted=True,
            error=None,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/api/cart/count")
def cart_count(request: Request, db: Session = Depends(get_db)) -> dict[str, int]:
    token = request.cookies.get("cart_token")
    if not token:
        return {"count": 0}
    cart = db.scalar(select(Cart).where(Cart.token == token))
    if not cart:
        return {"count": 0}
    count = sum(db.scalars(select(CartItem.quantity).where(CartItem.cart_id == cart.id)).all())
    return {"count": count}


@router.get("/api/shipping/estimate")
def shipping_estimate(request: Request, pincode: str, db: Session = Depends(get_db)):
    token = request.cookies.get("cart_token")
    cart = db.scalar(select(Cart).where(Cart.token == token)) if token else None
    subtotal = cart_details(db, cart)[1] if cart else 0
    try:
        estimate = estimate_shipping(db, pincode=pincode, subtotal_minor=subtotal)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "serviceable": estimate.serviceable,
        "pincode": estimate.pincode,
        "zone": estimate.zone_name,
        "shipping_minor": estimate.shipping_minor,
        "shipping_display": f"₹{estimate.shipping_minor / 100:,.2f}",
        "cod_enabled": estimate.cod_enabled,
        "local_pickup_enabled": estimate.local_pickup_enabled,
        "estimated_days_min": estimate.estimated_days_min,
        "estimated_days_max": estimate.estimated_days_max,
        "message": estimate.message,
    }


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots(request: Request):
    settings = get_settings()
    base = settings.public_base_url.rstrip("/")
    if settings.app_env != "production":
        return f"User-agent: *\nDisallow: /\nSitemap: {base}/sitemap.xml\n"
    disallow_paths = [f"/{locale}/cart" for locale in settings.locales] + [
        f"/{locale}/checkout" for locale in settings.locales
    ]
    return (
        "User-agent: *\n"
        "Disallow: /admin/\n"
        + "".join(f"Disallow: {path}\n" for path in disallow_paths)
        + "Disallow: /api/\n"
        f"Sitemap: {base}/sitemap.xml\n"
    )


@router.get("/sitemap.xml")
def sitemap(request: Request, db: Session = Depends(get_db)):
    base = str(request.base_url).rstrip("/")
    site = get_public_settings(db)
    locales = ["en"] + [loc for loc, flag in LOCALE_FEATURE_FLAGS.items() if site.get("features", {}).get(flag)]
    urls = [f"{base}/{locale}/" for locale in locales]
    public_pages = set(PAGES)
    public_pages.update(
        db.scalars(select(ContentPage.slug).where(ContentPage.status == "published", ContentPage.locale == "en")).all()
    )
    if site.get("features", {}).get("STORE_ENABLED") and site.get("features", {}).get("RETAIL_ENABLED"):
        public_pages.update({"shop", "product-finder"})
    if site.get("features", {}).get("LAB_MODULE_ENABLED"):
        public_pages.add("quality/verify")
    if site.get("features", {}).get("WHOLESALE_ENABLED"):
        public_pages.add("wholesale/apply")
    public_pages.add("contact")
    urls.extend(f"{base}/{locale}/{page}" for locale in locales for page in sorted(public_pages))
    for product in published_products(db):
        urls.extend(f"{base}/{locale}/products/{product.slug}" for locale in locales)
    if site.get("features", {}).get("LAB_MODULE_ENABLED") and site.get("features", {}).get(
        "BATCH_VERIFICATION_ENABLED"
    ):
        public_tokens = db.scalars(select(LabBatch.public_token).where(LabBatch.status == "published")).all()
        urls.extend(f"{base}/{locale}/quality/batch/{token}" for locale in locales for token in public_tokens)
    urls = list(dict.fromkeys(urls))
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{escape(url)}</loc></url>" for url in urls)
        + "</urlset>"
    )
    return Response(body, media_type="application/xml")


@router.get("/feeds/google-merchant.xml")
def merchant_feed(request: Request, db: Session = Depends(get_db)):
    base = str(request.base_url).rstrip("/")
    items: list[str] = []
    for product in published_products(db):
        for variant in product.variants:
            if not variant.is_active:
                continue
            stock = variant_available_stock(db, variant.id)
            image_url = product.image_url or ""
            if image_url.startswith("/"):
                image_url = f"{base}{image_url}"
            image = f"<g:image_link>{escape(image_url)}</g:image_link>" if image_url else ""
            category = escape(product.category.name) if product.category else "Agricultural inputs"
            brand_name = escape(str(get_public_settings(db)["brand_name"]))
            items.append(
                "<item>"
                f"<g:id>{escape(variant.sku)}</g:id>"
                f"<title>{escape(product.name)} {escape(variant.label)}</title>"
                f"<description>{escape(product.short_description)}</description>"
                f"<link>{escape(base)}/en/products/{escape(product.slug)}</link>"
                f"{image}"
                f"<g:availability>{'in_stock' if stock > 0 else 'out_of_stock'}</g:availability>"
                f"<g:price>{variant.retail_price_minor / 100:.2f} INR</g:price>"
                f"<g:brand>{brand_name}</g:brand>"
                f"<g:mpn>{escape(variant.sku)}</g:mpn>"
                f"<g:product_type>{category}</g:product_type>"
                "<g:condition>new</g:condition>"
                "</item>"
            )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss xmlns:g="http://base.google.com/ns/1.0" version="2.0"><channel>'
        f"<title>{escape(str(get_public_settings(db)['brand_name']))} Products</title>"
        + "".join(items)
        + "</channel></rss>"
    )
    return Response(body, media_type="application/xml")


_AI_CHAT_BUCKETS: dict[str, deque[float]] = {}


def _ai_chat_rate_limited(ip_address: str, *, limit: int = 25, window_seconds: int = 60) -> bool:
    now = time.monotonic()
    bucket = _AI_CHAT_BUCKETS.setdefault(ip_address, deque())
    while bucket and now - bucket[0] > window_seconds:
        bucket.popleft()
    if len(bucket) >= limit:
        return True
    bucket.append(now)
    return False


@router.get("/api/ai/status")
def ai_status(db: Session = Depends(get_db)):
    settings = get_settings()
    has_key = bool(settings.ai_api_key.strip())
    enabled = feature_enabled(db, "AI_ASSISTANT_ENABLED") or has_key
    return {
        "enabled": enabled,
        "has_api_key": has_key,
        "mode": "approved-source-rag" if enabled else "disabled",
        "authoritative_fields": "deterministic-services-only",
    }


@router.post("/api/ai/chat")
async def ai_chat(request: Request, db: Session = Depends(get_db)):
    ensure_csrf(request, request.headers.get("x-csrf-token"))
    ip_address = client_ip(request)
    if _ai_chat_rate_limited(ip_address):
        raise HTTPException(status_code=429, detail="Too many messages. Please wait a minute.")
    try:
        payload = await request.json()
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON request") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")

    message = str(payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Please enter a question.")

    raw_locale = str(payload.get("locale") or "en").strip().lower()
    locale = raw_locale if raw_locale in get_settings().locales else "en"
    raw_history = payload.get("history")
    history: list[ChatMessage] = []
    if isinstance(raw_history, list):
        for item in raw_history[-8:]:
            if isinstance(item, dict) and item.get("role") in {"user", "assistant"}:
                content = str(item.get("content") or "").strip()[:1000]
                if content:
                    history.append(ChatMessage(role=str(item["role"]), content=content))

    site = get_public_settings(db)
    try:
        result = await answer_website_question(
            db,
            message=message,
            history=history,
            locale=locale,
            site=site,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(result)


# ===== CUSTOMER AUTH & BILLING ROUTES =====


@router.get("/{locale}/customer/login", response_class=HTMLResponse)
def customer_login_page(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    customer = get_current_customer(request, db)
    # Flash-style error carried over by POST-redirect-GET (e.g. failed OTP
    # send): popped here so a page refresh never resubmits the form.
    auth_error = request.session.pop("auth_error", None)
    auth_email = request.session.pop("auth_email", None)
    auth_full_name = request.session.pop("auth_full_name", None)
    return templates.TemplateResponse(
        request,
        "customer_auth.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            customer=customer,
            error=auth_error,
            email=auth_email,
            full_name=auth_full_name,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/customer/otp/send")
def customer_otp_send(
    locale: str,
    request: Request,
    email: str = Form(...),
    full_name: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    ensure_csrf(request, csrf_token)
    # Per-session hourly cap: protects the SMTP budget even when attackers rotate
    # emails (per-email cooldowns live in the OTP service itself).
    now_ts = time.time()
    recent_sends = [ts for ts in request.session.get("otp_send_times", []) if now_ts - ts < 3600]
    if len(recent_sends) >= 10:
        raise HTTPException(status_code=429, detail="Too many verification codes requested. Try again later.")
    cleaned_email = email.strip().lower()
    if "@" not in cleaned_email or " " in cleaned_email:
        # PRG: redirect so refresh never triggers a resubmission dialog.
        request.session["auth_error"] = "Please enter a valid email address."
        request.session["auth_email"] = email
        request.session["auth_full_name"] = full_name
        return RedirectResponse(f"/{locale}/customer/login", status_code=303)

    try:
        otp = send_email_otp(db, cleaned_email)
    except ValueError as exc:
        # PRG: show the failure on a GET page so refresh is harmless.
        request.session["auth_error"] = str(exc)
        request.session["auth_email"] = cleaned_email
        request.session["auth_full_name"] = full_name
        return RedirectResponse(f"/{locale}/customer/login", status_code=303)
    recent_sends.append(now_ts)
    request.session["otp_send_times"] = recent_sends
    msg = (
        f"Code sent to {cleaned_email}. (Demo code: {otp})"
        if get_settings().local_demo_mode
        else f"Code sent to {cleaned_email}."
    )
    return templates.TemplateResponse(
        request,
        "customer_auth.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            customer=None,
            email=cleaned_email,
            full_name=full_name,
            otp_sent=True,
            message=msg,
            auth_mode="email",
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.post("/{locale}/customer/otp/verify")
def customer_otp_verify(
    locale: str,
    request: Request,
    email: str = Form(...),
    otp: str = Form(...),
    full_name: str = Form(""),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    ensure_csrf(request, csrf_token)
    try:
        customer = verify_email_otp(db, email=email, otp=otp, full_name=full_name)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "customer_auth.html",
            template_context(
                request,
                site=get_public_settings(db),
                locale=locale,
                customer=None,
                email=email,
                full_name=full_name,
                otp_sent=True,
                error=str(exc),
                auth_mode="email",
                csrf_token=ensure_session_csrf(request),
            ),
            status_code=422,
        )

    response = RedirectResponse(f"/{locale}/customer/orders", status_code=303)
    set_customer_session(response, customer)
    return response


@router.post("/{locale}/customer/google-auth")
def customer_google_auth(
    locale: str,
    request: Request,
    email: str = Form(...),
    full_name: str = Form("Demo Customer"),
    google_id: str = Form("google_oauth_default"),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    ensure_csrf(request, csrf_token)
    if not get_settings().local_demo_mode:
        raise HTTPException(
            status_code=503,
            detail="Google sign-in is not configured. Verified Google OAuth credentials are required.",
        )
    customer = authenticate_google_customer(db, email=email, full_name=full_name, google_id=google_id)
    response = RedirectResponse(f"/{locale}/customer/orders", status_code=303)
    set_customer_session(response, customer)
    return response


@router.post("/{locale}/customer/microsoft-auth")
def customer_microsoft_auth(
    locale: str,
    request: Request,
    email: str = Form(...),
    full_name: str = Form("Demo Customer"),
    microsoft_id: str = Form("microsoft_oauth_default"),
    csrf_token: str | None = Form(None),
    db: Session = Depends(get_db),
):
    locale_or_404(locale, db)
    ensure_csrf(request, csrf_token)
    if not get_settings().local_demo_mode:
        raise HTTPException(
            status_code=503,
            detail="Microsoft sign-in is not configured. Verified Microsoft OAuth credentials are required.",
        )
    customer = authenticate_microsoft_customer(db, email=email, full_name=full_name, microsoft_id=microsoft_id)
    response = RedirectResponse(f"/{locale}/customer/orders", status_code=303)
    set_customer_session(response, customer)
    return response


@router.post("/{locale}/customer/logout")
def customer_logout(locale: str, request: Request, csrf_token: str | None = Form(None)):
    ensure_csrf(request, csrf_token)
    response = RedirectResponse(f"/{locale}/customer/login", status_code=303)
    clear_customer_session(response)
    return response


@router.get("/{locale}/customer/orders", response_class=HTMLResponse)
def customer_orders_dashboard(locale: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    customer = get_current_customer(request, db)
    orders = []
    if customer:
        # Build match conditions only for values that actually exist; a naive
        # `Order.email == customer.email` with NULL renders `IS NULL` and leaks
        # every guest order that has no email on file.
        conditions = [Order.customer_id == customer.id]
        if customer.phone:
            # Guest checkouts store the phone exactly as typed ("+91 98XXX XXXXX ..."),
            # while OTP sign-in stores bare digits. Match on the stored
            # digits-only copy so customers still recognise their own guest
            # orders; the last-10-digit suffix cannot widen visibility to a
            # different subscriber's number.
            conditions.append(Order.phone_digits.endswith(customer.phone[-10:]))
        if customer.email:
            conditions.append(Order.email == customer.email)
        query = (
            select(Order)
            .options(selectinload(Order.items))
            .where(or_(*conditions))
            .order_by(Order.id.desc())
        )
        orders = db.scalars(query).all()

    return templates.TemplateResponse(
        request,
        "customer_orders.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            customer=customer,
            orders=orders,
            csrf_token=ensure_session_csrf(request),
        ),
    )


@router.get("/{locale}/bill/{tracking_token}", response_class=HTMLResponse)
def public_bill_view(locale: str, tracking_token: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    order = db.scalar(select(Order).options(selectinload(Order.items)).where(Order.tracking_token == tracking_token))
    if not order:
        raise HTTPException(status_code=404, detail="Invoice or order bill not found")

    invoice = get_or_create_order_document(db, order, site=get_public_settings(db))
    return templates.TemplateResponse(
        request,
        "order_document.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            order=order,
            invoice=invoice,
        ),
    )


@router.get("/{locale}/bill/{tracking_token}/pdf")
def public_bill_pdf(locale: str, tracking_token: str, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.invoice))
        .where(Order.tracking_token == tracking_token)
    )
    if not order:
        raise HTTPException(status_code=404, detail="Invoice or order bill not found")
    invoice = get_or_create_order_document(db, order, site=get_public_settings(db))
    payload = render_invoice_pdf(order, invoice)
    filename = f"{invoice.document_number.replace('/', '-')}.pdf"
    return Response(
        payload,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "private, no-store"},
    )


@router.get("/{locale}/{page_slug}", response_class=HTMLResponse)
def static_page(locale: str, page_slug: str, request: Request, db: Session = Depends(get_db)):
    locale_or_404(locale, db)
    page_record = get_published_page(db, slug=page_slug, locale=locale)
    page = page_record or PAGES.get(page_slug)
    if not page:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(
        request,
        "static_page.html",
        template_context(
            request,
            site=get_public_settings(db),
            locale=locale,
            page=page,
            page_record=page_record,
            page_slug=page_slug,
        ),
    )
