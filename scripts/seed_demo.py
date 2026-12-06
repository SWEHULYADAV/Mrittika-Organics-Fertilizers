from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.content.models import ContentPage
from app.content.pages import PAGES
from app.core.config import get_settings
from app.database.session import SessionLocal
from app.settings.models import FeatureFlag
from app.settings.service import DEFAULT_FLAGS, DEFAULTS, set_setting
from app.shipping.models import ShippingPincode, ShippingZone
from scripts.sample_catalogue import seed_sample_catalogue


def seed_database(*, include_demo: bool = True) -> bool:
    """Seed defaults and missing local demo listings without touching existing products."""
    with SessionLocal() as db:
        for key, value in DEFAULTS.items():
            set_setting(db, key, value)
        for key, value in DEFAULT_FLAGS.items():
            if not db.scalar(select(FeatureFlag).where(FeatureFlag.key == key)):
                db.add(
                    FeatureFlag(
                        key=key,
                        enabled=value,
                        description="Seeded feature flag",
                    )
                )

        for slug, page in PAGES.items():
            if not db.scalar(select(ContentPage.id).where(ContentPage.slug == slug, ContentPage.locale == "en")):
                db.add(
                    ContentPage(
                        slug=slug,
                        locale="en",
                        title=page.title,
                        eyebrow=page.eyebrow,
                        summary=page.summary,
                        sections=[{"heading": heading, "body": body} for heading, body in page.sections],
                        seo_title=page.title,
                        seo_description=page.summary[:320],
                        status="published",
                        is_legal=bool(page.review_notice),
                    )
                )

        if not db.scalar(select(ShippingZone.id)):
            demo_zone = ShippingZone(
                name="DEMO Bengaluru local zone",
                flat_rate_minor=6000,
                free_shipping_threshold_minor=150000,
                cod_enabled=True,
                local_pickup_enabled=True,
                estimated_days_min=2,
                estimated_days_max=5,
            )
            demo_zone.pincodes = [
                ShippingPincode(pincode=value) for value in ("560001", "560002", "560003", "560004", "560005", "570001")
            ]
            db.add(demo_zone)

        inserted = bool(include_demo and get_settings().app_env != "production" and seed_sample_catalogue(db))
        db.commit()
        if inserted:
            print("Illustrative catalogue products added for local use. Replace sample prices and details before sale.")
        return inserted


def main() -> None:
    inserted = seed_database(include_demo=True)
    if not inserted:
        print("Configuration verified. No new demo products were added.")


if __name__ == "__main__":
    main()
