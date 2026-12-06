from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace

from fastapi.templating import Jinja2Templates

from app.auth.service import has_permission
from app.core.config import get_settings

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def money(minor: int | None) -> str:
    return f"₹{(minor or 0) / 100:,.2f}"


def phone_digits(value: object) -> str:
    return "".join(character for character in str(value or "") if character.isdigit())


def whatsapp_number(value: object) -> str:
    """Digits for wa.me links and display, always with country code.

    wa.me needs the full international number without "+". Stored values may
    be bare 10-digit numbers, so prefix India's 91 then; 12-digit values
    starting with 91 pass through untouched.
    """
    digits = phone_digits(value)
    if len(digits) == 10:
        return "91" + digits
    return digits


def quantity(value: object) -> str:
    try:
        number = Decimal(str(value))
        rendered = format(number.normalize(), "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered
    except (InvalidOperation, TypeError, ValueError):
        return str(value)


templates.env.filters["money"] = money
templates.env.filters["phone_digits"] = phone_digits
templates.env.filters["whatsapp_number"] = whatsapp_number
templates.env.filters["qty"] = quantity
templates.env.filters["fromjson"] = json.loads
templates.env.globals["can"] = has_permission


def _asset_version() -> str:
    """Cache-buster for CSS/JS.

    Static files are served with year-long immutable caching, so every
    stylesheet/script URL carries ?v=<newest bundle mtime>. Docker rebuilds
    rewrite these files on each deploy, bumping the version automatically.
    """
    candidates = (
        "css/site.css",
        "css/premium.css",
        "css/fieldwork.css",
        "css/admin.css",
        "css/admin-premium.css",
        "js/site.js",
        "js/admin.js",
    )
    latest = 0.0
    for name in candidates:
        try:
            latest = max(latest, (BASE_DIR / "static" / name).stat().st_mtime)
        except OSError:
            continue
    return str(int(latest)) if latest else "1"


templates.env.globals["asset_version"] = _asset_version()


def _public_organization_schema(site: dict[str, object], base_url: str) -> dict[str, object] | None:
    name = str(site.get("legal_business_name") or site.get("brand_name") or "").strip()
    address = str(site.get("business_address") or "").strip()
    if not name or "[" in name or not address or "[" in address:
        return None
    same_as = [str(value) for value in dict(site.get("social_urls") or {}).values() if value]
    schema: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": ["Organization", "LocalBusiness"],
        "name": name,
        "url": base_url.rstrip("/"),
        "description": str(site.get("brand_description") or ""),
        "address": {
            "@type": "PostalAddress",
            "streetAddress": address,
            "addressLocality": str(site.get("city") or ""),
            "addressRegion": str(site.get("state") or "Karnataka"),
            "postalCode": str(site.get("pincode") or ""),
            "addressCountry": "IN",
        },
    }
    if site.get("primary_phone"):
        schema["telephone"] = str(site["primary_phone"])
    if site.get("primary_email"):
        schema["email"] = str(site["primary_email"])
    if same_as:
        schema["sameAs"] = same_as
    return schema


def template_context(request, *, site: dict[str, object], **kwargs):
    config = get_settings()
    public_config = SimpleNamespace(
        app_env=config.app_env,
        public_base_url=config.public_base_url,
        local_demo_mode=config.local_demo_mode,
    )
    context = {
        "request": request,
        "site": site,
        # Never expose secrets or provider credentials through the Jinja context.
        "config": public_config,
        "organization_schema": _public_organization_schema(site, config.public_base_url),
        **kwargs,
    }
    if "locale" in context:
        import re

        from app.content.i18n import get_translations

        context["ui"] = get_translations(str(context["locale"]))

        path = request.url.path
        query = f"?{request.url.query}" if request.url.query else ""
        current_locale = str(context["locale"])
        base_path = re.sub(rf"^/{re.escape(current_locale)}(/|$)", "/", path)
        if not base_path.startswith("/"):
            base_path = "/" + base_path
        context["locale_urls"] = {loc: f"/{loc}{base_path}{query}" for loc in ("en", "kn", "te")}
    return context
