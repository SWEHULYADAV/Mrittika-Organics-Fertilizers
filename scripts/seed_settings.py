"""Seed public business settings (brand identity, contacts, GST particulars).

Values come from site defaults and should be customised with verified business
details before production launch. Idempotent: keys that were already customised
from their defaults are skipped so re-runs never clobber admin edits; pass
--force to overwrite everything regardless.

Usage:
    python scripts/seed_settings.py            # fill placeholder/blank keys
    python scripts/seed_settings.py --force    # overwrite all listed keys
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from app.database.session import SessionLocal
from app.settings.models import SiteSetting
from app.settings.service import (
    DEFAULTS,
    set_setting,
    validate_gstin,
    validate_phone_list,
)

BUSINESS_SETTINGS: dict[str, object] = {
    "brand_name": "Mrittika Organics",
    "brand_short_name": "Mrittika",
    "legal_business_name": "MRITTIKA ORGANICS",
    "tagline": "Pure soil nutrition — lab-verified organic manure & bio-enriched inputs",
    "business_address": "[Registered business address]",
    "city": "Bengaluru",
    "district": "Bengaluru Urban",
    "state": "Karnataka",
    "pincode": "560001",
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
    "gstin": validate_gstin(""),
}


def _needs_seed(current: object | None, key: str) -> bool:
    if current is None or str(current).strip() == "":
        return True
    return current == DEFAULTS.get(key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="overwrite even customised values")
    args = parser.parse_args()

    if BUSINESS_SETTINGS["support_phones"]:
        validate_phone_list(list(BUSINESS_SETTINGS["support_phones"]))  # type: ignore[arg-type]
    with SessionLocal() as db:
        rows = {row.key: row.value for row in db.scalars(select(SiteSetting)).all()}
        updated: list[str] = []
        skipped: list[str] = []
        for key, value in BUSINESS_SETTINGS.items():
            if not args.force and not _needs_seed(rows.get(key), key):
                skipped.append(key)
                continue
            set_setting(db, key, value)
            updated.append(key)
        db.commit()

    print(f"Updated ({len(updated)}): {', '.join(updated) or '-'}")
    print(f"Skipped, already customised ({len(skipped)}): {', '.join(skipped) or '-'}")


if __name__ == "__main__":
    main()
