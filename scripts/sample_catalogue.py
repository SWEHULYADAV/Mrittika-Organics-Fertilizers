"""Clearly labelled, local-only sample listings for the Mrittika storefront."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import Category, Product
from app.catalog.service import add_variant, create_product
from app.commerce.models import InventoryBatch

SAMPLES = (
    {
        "name": "DEMO Organic Manure",
        "sku": "DEMO-OM-1KG",
        "description": "Sample organic manure listing for field crops, kitchen gardens and soil preparation. Price and pack details are illustrative.",
        "composition": "Illustrative organic manure blend. Actual nutrient values and ingredients must come from the batch label and test report.",
        "benefits": "Shown as a general soil organic matter input for farm beds and home gardens. Product performance is not verified for this sample.",
        "application_method": "Illustrative use: mix into soil before planting or place around established plants without touching stems. Follow the real pack label or agronomist for crop-specific quantity and timing.",
        "compatible_crops": "Vegetables, field crops, fruit trees and home gardens (sample use cases)",
        "farming_concerns": "Soil preparation and organic matter maintenance",
        "audience": "both",
        "packs": (("1", "kg", 18900, 21900, 15900, 1, 40), ("5", "kg", 74900, 84900, 64900, 1, 22)),
        "featured_order": 1,
    },
    {
        "name": "DEMO Bio-Enriched Organic Manure",
        "sku": "DEMO-BEOM-1KG",
        "description": "Sample bio-enriched manure listing for growers exploring soil nutrition and microbial inputs. All prices are illustrative.",
        "composition": "Illustrative organic manure with a bio-enrichment concept. Microbial strains, viable counts and nutrients require verified batch data.",
        "benefits": "Shown for growers considering organic and microbial soil inputs. No crop response or microbial potency is claimed for this sample.",
        "application_method": "Illustrative use: blend into planting soil or apply near the root zone, then water as directed by the actual label. Check the real pack label for dose, compatibility and storage.",
        "compatible_crops": "Vegetables, orchards and plantation crops (sample use cases)",
        "farming_concerns": "Soil nutrition planning and microbial input selection",
        "audience": "farmers",
        "packs": (("1", "kg", 24900, 28900, 20900, 1, 35), ("5", "kg", 99900, 114900, 84900, 1, 20)),
        "featured_order": 2,
    },
    {
        "name": "DEMO Neem De-Oiled Cake",
        "sku": "DEMO-NEEM-1KG",
        "description": "Sample neem cake soil-input listing for vegetable beds, orchards and terrace gardens. Pricing is for demonstration only.",
        "composition": "Illustrative de-oiled neem seed cake. Actual nutrient profile, purity and other specifications require verified label data.",
        "benefits": "Shown as a plant-derived soil amendment. This sample makes no pest-control or yield claim.",
        "application_method": "Illustrative use: mix into the upper soil layer before planting or spread away from stems around established plants. Use the actual pack label for quantity and crop instructions.",
        "compatible_crops": "Vegetable beds, fruit trees and terrace gardens (sample use cases)",
        "farming_concerns": "Plant-derived soil amendment selection",
        "audience": "both",
        "packs": (("1", "kg", 20900, 23900, 17900, 1, 38), ("5", "kg", 79900, 89900, 69900, 1, 18)),
        "featured_order": 3,
    },
)


def seed_sample_catalogue(db: Session) -> bool:
    """Add missing demo listings without changing any existing catalogue row."""
    category = db.scalar(select(Category).where(Category.slug == "organic-manure"))
    if category is None:
        category = Category(name="Organic manure", slug="organic-manure")
        db.add(category)
        db.flush()

    inserted = False
    for sample in SAMPLES:
        slug = sample["name"].lower().replace(" ", "-")
        if db.scalar(select(Product.id).where(Product.slug == slug)):
            continue

        first_pack = sample["packs"][0]
        product = create_product(
            db,
            name=sample["name"],
            description=sample["description"],
            price_minor=first_pack[2],
            stock_sku=sample["sku"],
            quantity=first_pack[0],
            unit=first_pack[1],
            wholesale_price_minor=first_pack[4],
            minimum_order_quantity=first_pack[5],
            audience=sample["audience"],
            category_id=category.id,
            composition=sample["composition"],
            benefits=sample["benefits"],
            application_method=sample["application_method"],
            compatible_crops=sample["compatible_crops"],
            farming_concerns=sample["farming_concerns"],
            regulatory_status="Demo listing - specifications and sale eligibility unverified",
            status="published",
        )
        product.image_url = f"/static/img/samples/{slug.removeprefix('demo-')}.svg"
        product.image_alt = "Illustration of a sample product bag; not actual packaging"
        product.storage_instructions = "Sample guidance: keep sealed in a cool, dry place. Check actual pack label."
        product.shelf_life = "See verified pack label before use"
        product.is_featured = True
        product.featured_order = sample["featured_order"]
        product.variants[0].mrp_minor = first_pack[3]

        second_pack = sample["packs"][1]
        second = add_variant(
            db,
            product,
            sku=sample["sku"].replace("1KG", "5KG"),
            quantity=second_pack[0],
            unit=second_pack[1],
            retail_price_minor=second_pack[2],
            mrp_minor=second_pack[3],
            wholesale_price_minor=second_pack[4],
            minimum_order_quantity=second_pack[5],
        )
        db.flush()
        for variant, pack in ((product.variants[0], first_pack), (second, second_pack)):
            db.add(InventoryBatch(variant_id=variant.id, batch_code=f"{variant.sku}-SAMPLE", available_quantity=pack[6], state="available"))
        inserted = True
    return inserted
