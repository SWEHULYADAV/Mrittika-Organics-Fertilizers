"""Seed the three sample organic products and their lab reports.

Creates draft catalogue products (activate after adding real pricing),
published lab batches with verified parameter tables, and stores the
original scanned test-report PDF in private media storage.

Usage:
    python scripts/seed_lab_reports.py --pdf "path/to/test-report.pdf"

Idempotent: existing slugs/batch codes/report numbers are reused safely.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from app.catalog.models import Product
from app.core.config import get_settings
from app.database.session import SessionLocal
from app.lab.files import store_private_pdf
from app.lab.models import LabBatch, LabReport
from app.lab.service import add_report, create_batch, publish_report

LAB_NAME = "Sample Accredited Testing Laboratory (ISO 9001:2015)"
REGULATORY = "FCO 1985 Regulatory Reference (replace with verified licence)"


def p(name: str, result: str, unit: str) -> dict[str, str]:
    return {"parameter": name, "result": result, "unit": unit}


ORGANIC_MANURE = {
    "slug": "organic-manure",
    "name": "Organic Manure",
    "short_description": "FCO-compliant organic manure, third-party lab verified for nutrient content and safety.",
    "description": (
        "Organic manure manufactured by Mrittika Organics and tested by an ISO 9001:2015 "
        "certified laboratory. Verified values: total NPK 4.11%, organic carbon 18.26%, C:N ratio "
        "14.60, pH 7.23, free of pathogens, heavy metals within FCO limits."
    ),
    "composition": (
        "Total Nitrogen (as N) 1.25%, Total Phosphates (as P2O5) 1.39%, Total Potash (as K2O) 1.58%, "
        "Total Organic Carbon 18.26%, Moisture 18.13%, pH 7.23 (lab verified, report LAB/FA/2026/03/1-03)"
    ),
    "benefits": (
        "Supplies balanced primary nutrition — lab-verified NPK total 4.11% (N 1.25%, P₂O₅ 1.39%, K₂O 1.58%).\n"
        "Builds soil organic carbon (verified 18.26%) for long-term fertility.\n"
        "Improves soil structure and moisture retention.\n"
        "Free from pathogens; heavy metals well within FCO limits.\n"
        "Every batch is verifiable online using the printed batch code."
    ),
    "application_method": (
        "Broadcast evenly over the field and mix into the top 10–15 cm of soil before sowing, or apply as a basal "
        "dose below the seed line. For standing crops and established plants, spread around the root zone and "
        "irrigate after application. Follow the dosage printed on your bag or your agronomist's advice."
    ),
    "storage_instructions": (
        "Store bags in a cool, dry place away from direct sunlight and rain. Keep sealed and stacked off wet floors."
    ),
    "shelf_life": "Best within 24 months of packaging when stored correctly",
    "compatible_crops": "Vegetables, fruits, flowers, field crops, plantation crops, home gardens",
    "farming_concerns": "Low soil organic carbon, declining fertility, poor moisture retention, chemical-free cultivation",
    "seo_title": "Organic Manure — Lab Verified & FCO Compliant",
    "seo_description": (
        "Lab-verified organic manure with NPK 4.11% and 18.26% organic carbon. FCO-compliant, batch-verifiable "
        "online. Manufactured in Karnataka by Mrittika Organics."
    ),
    "batch_code": "MRTK-OM-2026A",
    "report_number": "LAB/FA/2026/03/1-03",
    "test_date": "2026-04-02",
    "report_date": "2026-04-03",
    "summary": (
        f"Third-party analysis by {LAB_NAME}. All parameters conform to FCO 1985 specifications "
        "for organic manure."
    ),
    "parameters": [
        p("Moisture (FCO max 25.0)", "18.13", "% by weight"),
        p("Particle size (min 90% passes 4.0 mm IS sieve)", "97.23", "%"),
        p("Bulk density (max 1.0)", "0.79", "g/cm³"),
        p("Total Organic Carbon (min 14.0)", "18.26", "% by weight"),
        p("Total Nitrogen as N (min 0.5)", "1.25", "% by weight"),
        p("Total Phosphates as P₂O₅ (min 0.5)", "1.39", "% by weight"),
        p("Total Potash as K₂O (min 0.5)", "1.58", "% by weight"),
        p("Total NPK nutrients (min 3.0)", "4.11", "% by weight"),
        p("C:N ratio (max 20)", "14.60", ":1"),
        p("pH (range 6.0–8.5)", "7.23", "-"),
        p("Pathogens (must be absent)", "Nil", "-"),
        p("Arsenic as As₂O₃ (max 10.0)", "1.52", "mg/kg"),
        p("Cadmium as Cd (max 5.0)", "1.26", "mg/kg"),
        p("Chromium as Cr (max 50.0)", "20.16", "mg/kg"),
        p("Copper as Cu (max 300.0)", "65.26", "mg/kg"),
        p("Mercury as Hg (max 0.15)", "0.08", "mg/kg"),
        p("Nickel as Ni (max 50.0)", "19.56", "mg/kg"),
        p("Zinc as Zn (max 1000.0)", "265.30", "mg/kg"),
    ],
}

BIO_ENRICHED = {
    "slug": "bio-enriched-organic-manure",
    "name": "Bio-Enriched Organic Manure",
    "short_description": (
        "Organic manure enriched with beneficial NPK & zinc-solubilising bacteria, lab verified at "
        "5.8×10⁶ CFU/g viable count."
    ),
    "description": (
        "Bio-enriched organic manure by Mrittika Organics carrying beneficial NPK and "
        "zinc-solubilising bacteria (verified viable count 5.8×10⁶ CFU/g). Tested by an ISO "
        "9001:2015 certified laboratory: total NPK 4.34%, organic carbon 18.11%, C:N ratio 13.82, "
        "pH 7.21, pathogen-free, heavy metals within FCO limits."
    ),
    "composition": (
        "Total Nitrogen (as N) 1.31%, Total Phosphates (as P2O5) 0.95%, Total Potash (as K2O) 2.08%, "
        "Total Organic Carbon 18.11%, Viable count (NPK & Zn bacteria) 5.8×10⁶ CFU/g, Moisture 33.51%, "
        "pH 7.21 (lab verified, report LAB/FA/2026/03/1-01)"
    ),
    "benefits": (
        "Enriched with beneficial NPK & zinc-solubilising bacteria — verified viable count 5.8×10⁶ CFU/g.\n"
        "Helps convert locked-up soil nutrients into plant-available forms.\n"
        "Lab-verified NPK total 4.34% with 18.11% organic carbon and a balanced C:N ratio of 13.82.\n"
        "Pathogen-free; heavy metals well within FCO limits.\n"
        "Every batch is verifiable online using the printed batch code."
    ),
    "application_method": (
        "Apply as a basal dose mixed into the topsoil before sowing, or around the root zone of standing crops, "
        "followed by irrigation. Avoid applying together with chemical fungicides or bactericides — keep a gap of "
        "about one week so the beneficial bacteria stay effective. Follow the dosage printed on your bag."
    ),
    "storage_instructions": (
        "Store bags in a cool, dry place away from direct sunlight. Keep sealed to preserve bacterial viability — "
        "do not store near pesticides or fertiliser chemicals."
    ),
    "shelf_life": "Use within 3 months of manufacture for full bacterial potency (FCO specification)",
    "compatible_crops": "Vegetables, fruits, flowers, field crops, plantation crops, home gardens",
    "farming_concerns": "Nutrient lock-up in soil, weak root development, low microbial activity, chemical-free cultivation",
    "seo_title": "Bio-Enriched Organic Manure — Beneficial Bacteria, Lab Verified",
    "seo_description": (
        "Bio-enriched organic manure with verified 5.8×10⁶ CFU/g beneficial bacteria and NPK 4.34%. FCO-compliant, "
        "batch-verifiable online. Manufactured in Karnataka by Mrittika Organics."
    ),
    "batch_code": "MRTK-BEOM-2026A",
    "report_number": "LAB/FA/2026/03/1-01",
    "test_date": "2026-04-02",
    "report_date": "2026-04-03",
    "summary": (
        f"Third-party analysis by {LAB_NAME}. All parameters conform to FCO 1985 specifications "
        "for bio-enriched organic manure."
    ),
    "parameters": [
        p("Moisture (spec 30–40)", "33.51", "% by weight"),
        p("Particle size (min 90% passes 4.0 mm IS sieve)", "96.59", "%"),
        p("Bulk density (max 1.0)", "0.81", "g/cm³"),
        p("Total Organic Carbon (min 14.0)", "18.11", "% by weight"),
        p("Total Viable Count — NPK & Zn bacteria (min 5.0×10⁶)", "5.8×10⁶", "CFU/g"),
        p("Total Nitrogen as N (min 0.8)", "1.31", "% by weight"),
        p("Total Phosphates as P₂O₅ (min 0.5)", "0.95", "% by weight"),
        p("Total Potash as K₂O (min 0.8)", "2.08", "% by weight"),
        p("Total NPK nutrients (min 3.0)", "4.34", "% by weight"),
        p("C:N ratio (max 18)", "13.82", ":1"),
        p("pH (range 6.5–8.5)", "7.21", "-"),
        p("Pathogens (must be absent)", "Nil", "-"),
        p("Arsenic as As₂O₃ (max 10.0)", "1.61", "mg/kg"),
        p("Cadmium as Cd (max 5.0)", "0.79", "mg/kg"),
        p("Chromium as Cr (max 50.0)", "20.38", "mg/kg"),
        p("Copper as Cu (max 300.0)", "75.13", "mg/kg"),
        p("Mercury as Hg (max 0.15)", "0.079", "mg/kg"),
        p("Nickel as Ni (max 50.0)", "22.38", "mg/kg"),
        p("Zinc as Zn (max 1000.0)", "371.26", "mg/kg"),
    ],
}

NEEM_CAKE = {
    "slug": "neem-de-oiled-cake",
    "name": "Neem De-Oiled Cake",
    "short_description": (
        "Neem de-oiled cake soil conditioner, lab verified: organic carbon 28.26%, total NPK 5.17%."
    ),
    "description": (
        "Neem de-oiled cake from Mrittika Organics, tested by an ISO 9001:2015 certified "
        "laboratory. Verified values: total organic carbon 28.26%, nitrogen 1.35%, phosphorus 1.66%, "
        "potash 2.16% (total NPK 5.17%), pH 6.11."
    ),
    "composition": (
        "Total Nitrogen (as N) 1.35%, Total Phosphates (as P2O5) 1.66%, Total Potash (as K2O) 2.16%, "
        "Total Organic Carbon 28.26%, Ash 12.33%, Moisture 7.46%, pH 6.11 (lab verified, report "
        "LAB/FA/2026/03/1-02)"
    ),
    "benefits": (
        "Rich in organic carbon — verified 28.26%, among the highest for natural soil conditioners.\n"
        "Strong nutrient profile: lab-verified total NPK 5.17% (N 1.35%, P₂O₅ 1.66%, K₂O 2.16%).\n"
        "Neem's natural bioactive compounds are traditionally valued for suppressing soil-borne pests and nematodes.\n"
        "Improves soil aeration and water-holding capacity.\n"
        "Every batch is verifiable online using the printed batch code."
    ),
    "application_method": (
        "Mix into the topsoil before sowing as a basal application, or spread around the base of established plants "
        "and irrigate after application. Suitable for vegetable beds, orchards and field crops — follow the dosage "
        "printed on your bag or your agronomist's advice."
    ),
    "storage_instructions": (
        "Store bags in a cool, dry place away from direct sunlight and moisture. Keep sealed between uses."
    ),
    "shelf_life": "Best within 18 months of packaging when stored correctly",
    "compatible_crops": "Vegetables, fruits, flowers, field crops, nurseries, home gardens",
    "farming_concerns": "Soil-borne pests and nematodes, low organic carbon, poor tilth, chemical-free cultivation",
    "seo_title": "Neem De-Oiled Cake — 28.26% Organic Carbon, Lab Verified",
    "seo_description": (
        "Neem de-oiled cake with verified 28.26% organic carbon and total NPK 5.17%. FCO-compliant, batch-verifiable "
        "online. Manufactured in Karnataka by Mrittika Organics."
    ),
    "batch_code": "MRTK-NDOC-2026A",
    "report_number": "LAB/FA/2026/03/1-02",
    "test_date": "2026-04-02",
    "report_date": "2026-04-03",
    "summary": (
        f"Third-party analysis by {LAB_NAME}. All parameters conform to FCO 1985 specifications "
        "for non-edible de-oiled cake fertilisers."
    ),
    "parameters": [
        p("Moisture (FCO max 10.0)", "7.46", "% by weight"),
        p("Ash content (FCO max 15.0)", "12.33", "% by weight"),
        p("pH (range 4.5–6.5)", "6.11", "-"),
        p("Electrical conductivity (max 4.0)", "2.91", "dS/m"),
        p("Total Organic Carbon (min 23.0)", "28.26", "% by weight"),
        p("Total Nitrogen as N (min 0.8)", "1.35", "% by weight"),
        p("Total Phosphates as P₂O₅ (min 0.50)", "1.66", "% by weight"),
        p("Total Potash as K₂O (min 0.80)", "2.16", "% by weight"),
    ],
}

ALL_PRODUCTS = [ORGANIC_MANURE, BIO_ENRICHED, NEEM_CAKE]


CONTENT_FIELDS = (
    "short_description",
    "description",
    "composition",
    "benefits",
    "application_method",
    "storage_instructions",
    "shelf_life",
    "compatible_crops",
    "farming_concerns",
    "seo_title",
    "seo_description",
)


def _is_unfilled(current: object) -> bool:
    text = str(current or "").strip()
    return not text or "[" in text


def _get_or_create_product(db, spec: dict) -> Product:
    product = db.scalar(select(Product).where(Product.slug == spec["slug"]))
    if product is None:
        product = Product(name=spec["name"], slug=spec["slug"], status="draft")
        db.add(product)
        db.flush()
    for field in CONTENT_FIELDS:
        if _is_unfilled(getattr(product, field)):
            setattr(product, field, spec[field])
    if _is_unfilled(product.manufacturer):
        product.manufacturer = "MRITTIKA ORGANICS"
    if _is_unfilled(product.regulatory_status):
        product.regulatory_status = REGULATORY
    return product


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True, help="Path to the scanned test-report PDF")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        raise SystemExit(f"PDF not found: {pdf_path}")
    pdf_bytes = pdf_path.read_bytes()

    settings = get_settings()
    with SessionLocal() as db:
        for spec in ALL_PRODUCTS:
            product = _get_or_create_product(db, spec)

            batch = db.scalar(select(LabBatch).where(LabBatch.batch_code == spec["batch_code"]))
            if batch is None:
                batch = create_batch(db, product.id, spec["batch_code"])

            report = db.scalar(select(LabReport).where(LabReport.report_number == spec["report_number"]))
            if report is None:
                report = add_report(
                    db,
                    batch,
                    spec["report_number"],
                    spec["summary"],
                    spec["parameters"],
                )

            if not report.file_storage_key:
                storage_key, checksum, size, filename = store_private_pdf(
                    pdf_bytes,
                    media_dir=settings.media_dir,
                    original_filename=pdf_path.name,
                    max_bytes=32 * 1024 * 1024,
                )
                report.file_storage_key = storage_key
                report.file_checksum_sha256 = checksum
                report.file_size = size
                report.original_filename = filename

            report.test_date = spec["test_date"]
            report.report_date = spec["report_date"]

            if not report.is_published:
                publish_report(db, report)

            print(f"{product.name}: batch {batch.batch_code} -> /en/quality/verify/{batch.public_token}")
        db.commit()
    print("Done.")


if __name__ == "__main__":
    main()
