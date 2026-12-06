from __future__ import annotations

import re
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.settings.models import FeatureFlag, SiteSetting

DEFAULTS: dict[str, object] = {
    "brand_name": "Mrittika Organics",
    "brand_short_name": "Mrittika",
    "legal_business_name": "MRITTIKA ORGANICS",
    "tagline": "Pure soil nutrition — lab-verified organic manure & bio-enriched inputs",
    "brand_description": (
        "Rooted in traditional soil wisdom and verified by modern testing — organic manure, "
        "bio-enriched organic manure, and neem de-oiled cake with batch-level lab reports you can verify online."
    ),
    "primary_email": "",
    "support_emails": [],
    "primary_phone": "",
    "support_phones": [],
    "sales_phones": [],
    "wholesale_phones": [],
    "lab_phones": [],
    "whatsapp_numbers": [],
    "social_urls": {
        "instagram": "",
        "facebook": "",
        "youtube": "",
        "linkedin": "",
        "x": "",
    },
    "business_address": "[Registered business address]",
    "city": "Bengaluru",
    "district": "Bengaluru Urban",
    "state": "Karnataka",
    "pincode": "560001",
    "business_hours": "",
    "service_area_note": "Local delivery availability is confirmed during order processing.",
    "primary_color": "#184f3a",
    "secondary_color": "#7c4d2b",
    "accent_color": "#e2a93b",
    "surface_color": "#f8f4ea",
    "text_color": "#16221b",
    "character_name": "Bhoomi Guide",
    "character_role": "Product and laboratory guide",
    "manual_upi_id": "",
    "manual_upi_payee_name": "",
    "gstin": "",
    "supplier_state_code": "29",
    "invoice_prefix": "INV",
    "invoice_configuration_verified": False,
    "invoice_logo_url": "",
    "authorized_signatory": "",
    "invoice_terms": "Goods once accepted are subject to the published return and cancellation policy.",
    "bank_details": "",
    "reverse_charge_applicable": False,
    "grievance_contact": "",
    "typography_heading_font": "Playfair Display",
    "typography_body_font": "Plus Jakarta Sans",
    "typography_mono_font": "JetBrains Mono",
    "typography_heading_kn_font": "Noto Serif Kannada",
    "typography_body_kn_font": "Noto Sans Kannada",
    "typography_base_size": "16px",
    "typography_scale_ratio": "1.25",
    "image_grading_mode": "warm",
    "image_border_radius": "12px",
    "image_shadow_style": "warm",
    "custom_fonts_enabled": True,
}

DEFAULT_FLAGS = {
    "STORE_ENABLED": True,
    "RETAIL_ENABLED": True,
    "WHOLESALE_ENABLED": True,
    "COD_ENABLED": True,
    "MANUAL_UPI_ENABLED": False,
    "LAB_MODULE_ENABLED": True,
    "BATCH_VERIFICATION_ENABLED": True,
    "CHARACTER_ENABLED": True,
    "CHARACTER_ANIMATION_ENABLED": True,
    "CUSTOM_FONTS_ENABLED": True,
    "KANNADA_ENABLED": True,
    "TELUGU_ENABLED": True,
    "AI_ASSISTANT_ENABLED": False,
}


HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def validated_color(value: object, fallback: str) -> str:
    candidate = str(value or "").strip()
    return candidate if HEX_COLOR.fullmatch(candidate) else fallback


def get_public_settings(db: Session) -> dict[str, object]:
    """Public settings + feature flags for rendering.

    Loaded once per database session (per request) and cached on the session
    object; every route calls this several times and the repeated queries are
    pure overhead. Writes go through set_setting/set_feature_flag which
    invalidate the snapshot. Returns a copy so callers cannot mutate the cache.
    """
    snapshot = getattr(db, "_site_settings_snapshot", None)
    if snapshot is None:
        snapshot = _load_public_settings(db)
        db._site_settings_snapshot = snapshot
    return dict(snapshot)


def _load_public_settings(db: Session) -> dict[str, object]:
    values = dict(DEFAULTS)
    rows = db.scalars(select(SiteSetting).where(SiteSetting.is_public.is_(True))).all()
    values.update({row.key: row.value for row in rows})
    for key in ("primary_color", "secondary_color", "accent_color", "surface_color", "text_color"):
        values[key] = validated_color(values.get(key), str(DEFAULTS[key]))
    stored_flags = {row.key: row.enabled for row in db.scalars(select(FeatureFlag)).all()}
    values["features"] = {key: stored_flags.get(key, default) for key, default in DEFAULT_FLAGS.items()}
    return values


def _invalidate_settings_cache(db: Session) -> None:
    if hasattr(db, "_site_settings_snapshot"):
        delattr(db, "_site_settings_snapshot")


def validate_public_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Public social links must be complete HTTPS URLs")
    if parsed.username or parsed.password:
        raise ValueError("Social links must not contain embedded credentials")
    return value[:1000]


def validate_phone_list(values: list[str]) -> list[str]:
    clean: list[str] = []
    for value in values:
        value = value.strip()
        if not value:
            continue
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError(f"Invalid phone number: {value}")
        clean.append(value[:30])
    if not clean:
        raise ValueError("At least one phone number is required")
    return clean


def validate_gstin(value: str) -> str:
    candidate = value.strip().upper()
    if candidate and not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", candidate):
        raise ValueError("GSTIN must be a valid 15-character Indian GSTIN")
    return candidate


def invoice_configuration_ready(site: dict[str, object]) -> bool:
    required = ("legal_business_name", "business_address", "state", "supplier_state_code", "gstin", "invoice_prefix")
    return bool(site.get("invoice_configuration_verified")) and all(
        str(site.get(key) or "").strip() and "[" not in str(site.get(key)) for key in required
    )


def set_setting(db: Session, key: str, value: object) -> SiteSetting:
    _invalidate_settings_cache(db)
    row = db.scalar(select(SiteSetting).where(SiteSetting.key == key))
    if row:
        row.value = value
        row.version += 1
    else:
        row = SiteSetting(key=key, value=value, is_public=True)
        db.add(row)
    db.flush()
    return row


def feature_enabled(db: Session, key: str) -> bool:
    row = db.scalar(select(FeatureFlag).where(FeatureFlag.key == key))
    return row.enabled if row else DEFAULT_FLAGS.get(key, False)


def set_feature_flag(db: Session, key: str, enabled: bool) -> FeatureFlag:
    _invalidate_settings_cache(db)
    row = db.scalar(select(FeatureFlag).where(FeatureFlag.key == key))
    if row:
        row.enabled = enabled
    else:
        row = FeatureFlag(key=key, enabled=enabled, description="Admin-managed feature flag")
        db.add(row)
    db.flush()
    return row


def _hex_rgb(value: str) -> tuple[float, float, float]:
    value = value.lstrip("#")
    return tuple(int(value[index : index + 2], 16) / 255 for index in (0, 2, 4))  # type: ignore[return-value]


def _relative_luminance(value: str) -> float:
    channels = []
    for channel in _hex_rgb(value):
        channels.append(channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(first: str, second: str) -> float:
    high, low = sorted((_relative_luminance(first), _relative_luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def validate_theme_palette(*, primary: str, accent: str, secondary: str, surface: str, text: str) -> dict[str, str]:
    colors = {
        "primary_color": validated_color(primary, str(DEFAULTS["primary_color"])),
        "accent_color": validated_color(accent, str(DEFAULTS["accent_color"])),
        "secondary_color": validated_color(secondary, str(DEFAULTS["secondary_color"])),
        "surface_color": validated_color(surface, str(DEFAULTS["surface_color"])),
        "text_color": validated_color(text, str(DEFAULTS["text_color"])),
    }
    if _contrast_ratio(colors["surface_color"], colors["text_color"]) < 7:
        raise ValueError("Text and page background need stronger contrast for readability")
    if _contrast_ratio(colors["primary_color"], "#ffffff") < 4.5:
        raise ValueError("Primary color must remain dark enough for white button text")
    if _contrast_ratio(colors["accent_color"], "#2b2518") < 4.5:
        raise ValueError("Accent color must remain light enough for dark button text")
    return colors
