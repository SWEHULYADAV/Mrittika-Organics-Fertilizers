"""Clearly labelled, local-only sample listings across every store category."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import Category, Product
from app.catalog.service import add_variant, create_product
from app.commerce.models import InventoryBatch

CATEGORIES = (
    {
        "name": "Organic manure",
        "slug": "organic-manure",
        "icon": "soil",
        "description": "Balanced base organic manures and aged vermicompost for soil carbon and tilth.",
    },
    {
        "name": "Bio-enriched fertilizers",
        "slug": "bio-enriched-fertilizers",
        "icon": "lab",
        "description": "Beneficial microbial and rhizosphere formulations for active nutrient cycling.",
    },
    {
        "name": "Neem & oilcake inputs",
        "slug": "neem-and-oilcake-inputs",
        "icon": "crop",
        "description": "Plant-derived de-oiled seed cakes for basal soil application and resilience.",
    },
    {
        "name": "Soil conditioners & composts",
        "slug": "soil-conditioners-and-composts",
        "icon": "stock",
        "description": "Humic, seaweed, and aerated compost blends that rebuild structure and moisture retention.",
    },
    {
        "name": "Home & terrace garden",
        "slug": "home-and-terrace-garden",
        "icon": "pot",
        "description": "Clean, low-odour mixes and balanced feeds sized for pots, balconies, and kitchen beds.",
    },
)

SAMPLES = (
    # --- 1. Organic manure ---
    {
        "name": "DEMO Organic Manure",
        "slug": "demo-organic-manure",
        "category_slug": "organic-manure",
        "image_name": "organic-manure.svg",
        "sku": "DEMO-OM-1KG",
        "second_sku": "DEMO-OM-5KG",
        "description": "Sample organic manure listing for field crops, kitchen gardens and soil preparation. Price and pack details are illustrative.",
        "composition": "Illustrative organic manure blend. Actual nutrient values and ingredients must come from the batch label and test report.",
        "benefits": "Shown as a general soil organic matter and compost input for farm beds and home gardens. Product performance is not verified for this sample.",
        "application_method": "Illustrative use: mix into soil before planting or place around established plants without touching stems. Follow the real pack label or agronomist for crop-specific quantity and timing.",
        "compatible_crops": "Vegetables, field crops, fruit trees and home gardens (sample use cases)",
        "farming_concerns": "Soil preparation, organic matter and basal compost nutrition",
        "audience": "both",
        "packs": (("1", "kg", 18900, 21900, 15900, 1, 40), ("5", "kg", 74900, 84900, 64900, 1, 22)),
        "featured_order": 1,
    },
    {
        "name": "DEMO Vermicompost Granules",
        "slug": "demo-vermicompost-granules",
        "category_slug": "organic-manure",
        "image_name": "vermicompost-granules.svg",
        "sku": "DEMO-VCG-2KG",
        "second_sku": "DEMO-VCG-10KG",
        "description": "Sample screened vermicompost granules for even spreading in vegetable rows, orchards, and raised compost beds. Pricing is illustrative.",
        "composition": "Illustrative aged earthworm compost and humus blend. Actual carbon, NPK, and moisture values require verified batch documentation.",
        "benefits": "Shown as a fine-textured compost soil conditioner supporting aeration and gentle nutrient release across growing seasons.",
        "application_method": "Illustrative use: incorporate into the upper topsoil layer prior to sowing or side-dress along active root zones followed by watering.",
        "compatible_crops": "Leafy vegetables, fruit crops, nurseries and terrace beds (sample use cases)",
        "farming_concerns": "Soil humus, compost enrichment and moisture balance",
        "audience": "both",
        "packs": (("2", "kg", 22900, 25900, 18900, 1, 34), ("10", "kg", 89900, 99900, 74900, 1, 16)),
        "featured_order": 4,
    },
    # --- 2. Bio-enriched fertilizers ---
    {
        "name": "DEMO Bio-Enriched Organic Manure",
        "slug": "demo-bio-enriched-organic-manure",
        "category_slug": "bio-enriched-fertilizers",
        "image_name": "bio-enriched-organic-manure.svg",
        "sku": "DEMO-BEOM-1KG",
        "second_sku": "DEMO-BEOM-5KG",
        "description": "Sample bio-enriched manure listing for growers exploring soil nutrition and microbial inputs. All prices are illustrative.",
        "composition": "Illustrative organic manure with a bio-enrichment concept. Microbial strains, viable counts and nutrients require verified batch data.",
        "benefits": "Shown for growers considering organic and microbial soil inputs. No crop response or microbial potency is claimed for this sample.",
        "application_method": "Illustrative use: blend into planting soil or apply near the root zone, then water as directed by the actual label. Check the real pack label for dose, compatibility and storage.",
        "compatible_crops": "Vegetables, orchards and plantation crops (sample use cases)",
        "farming_concerns": "Soil nutrition planning, root microbial activity and nutrient cycling",
        "audience": "farmers",
        "packs": (("1", "kg", 24900, 28900, 20900, 1, 35), ("5", "kg", 99900, 114900, 84900, 1, 20)),
        "featured_order": 2,
    },
    {
        "name": "DEMO Rhizo-Root Microbial Booster",
        "slug": "demo-rhizo-root-microbial-booster",
        "category_slug": "bio-enriched-fertilizers",
        "image_name": "rhizo-root-microbial-booster.svg",
        "sku": "DEMO-RRB-1KG",
        "second_sku": "DEMO-RRB-5KG",
        "description": "Sample microbial root-zone formulation designed for basal and ring application in field and plantation crops. Illustrative data only.",
        "composition": "Illustrative carrier-based rhizosphere bacteria and organic carbon matrix. Viable CFU counts must be backed by an approved batch report.",
        "benefits": "Shown as a root health and nutrient-mobilising bio-fertilizer concept for orchard and row-crop soil preparation.",
        "application_method": "Illustrative use: mix with well-decomposed compost and apply in the active root drip circle; keep a gap from chemical fungicides.",
        "compatible_crops": "Arecanut, banana, pomegranate, paddy and vegetables (sample use cases)",
        "farming_concerns": "Root development, nutrient lock-up and rhizosphere soil vigour",
        "audience": "farmers",
        "packs": (("1", "kg", 27900, 31900, 22900, 1, 28), ("5", "kg", 114900, 129900, 94900, 1, 14)),
        "featured_order": 5,
    },
    # --- 3. Neem & oilcake inputs ---
    {
        "name": "DEMO Neem De-Oiled Cake",
        "slug": "demo-neem-de-oiled-cake",
        "category_slug": "neem-and-oilcake-inputs",
        "image_name": "neem-de-oiled-cake.svg",
        "sku": "DEMO-NEEM-1KG",
        "second_sku": "DEMO-NEEM-5KG",
        "description": "Sample neem cake soil-input listing for vegetable beds, orchards and terrace gardens. Pricing is for demonstration only.",
        "composition": "Illustrative de-oiled neem seed cake. Actual nutrient profile, purity and other specifications require verified label data.",
        "benefits": "Shown as a plant-derived soil amendment. This sample makes no pest-control or yield claim.",
        "application_method": "Illustrative use: mix into the upper soil layer before planting or spread away from stems around established plants. Use the actual pack label for quantity and crop instructions.",
        "compatible_crops": "Vegetable beds, fruit trees and terrace gardens (sample use cases)",
        "farming_concerns": "Plant-derived soil amendment selection and root protection",
        "audience": "both",
        "packs": (("1", "kg", 20900, 23900, 17900, 1, 38), ("5", "kg", 79900, 89900, 69900, 1, 18)),
        "featured_order": 3,
    },
    {
        "name": "DEMO Castor & Pongamia Soil Cake",
        "slug": "demo-castor-pongamia-soil-cake",
        "category_slug": "neem-and-oilcake-inputs",
        "image_name": "castor-pongamia-soil-cake.svg",
        "sku": "DEMO-CPSC-2KG",
        "second_sku": "DEMO-CPSC-10KG",
        "description": "Sample dual oilseed-cake soil amendment combining slow-release botanical nitrogen and organic matter for perennial plantations.",
        "composition": "Illustrative crushed castor and pongamia (karanja) cake blend. Final NPK and moisture figures come from the lot certificate.",
        "benefits": "Shown for commercial estates seeking slow-mineralising plant cakes for coffee, coconut, sugarcane and orchard basins.",
        "application_method": "Illustrative use: broadcast around orchard basins prior to monsoon rains or incorporate with basal manure.",
        "compatible_crops": "Coffee, coconut, sugarcane and spice plantations (sample use cases)",
        "farming_concerns": "Slow-release organic nitrogen and plantation soil resilience",
        "audience": "farmers",
        "packs": (("2", "kg", 26900, 29900, 21900, 1, 30), ("10", "kg", 109000, 122000, 89000, 1, 12)),
        "featured_order": 6,
    },
    # --- 4. Soil conditioners & composts ---
    {
        "name": "DEMO Humic & Seaweed Soil Conditioner",
        "slug": "demo-humic-seaweed-soil-conditioner",
        "category_slug": "soil-conditioners-and-composts",
        "image_name": "humic-seaweed-soil-conditioner.svg",
        "sku": "DEMO-HSSC-1KG",
        "second_sku": "DEMO-HSSC-5KG",
        "description": "Sample humic and seaweed extract granules formulated to improve root-zone cation exchange and moisture retention. Prices are illustrative.",
        "composition": "Illustrative potassium humate and kelp solids carried on organic compost base. Exact percentages require batch test confirmation.",
        "benefits": "Shown as a granular soil and root conditioner suited to sandy or compacted farmland soils.",
        "application_method": "Illustrative use: apply alongside basal organic manure or dissolve the labelled quantity for root-zone drenching.",
        "compatible_crops": "Grapes, pomegranate, vegetables and cotton (sample use cases)",
        "farming_concerns": "Root uptake, soil compaction and moisture stress recovery",
        "audience": "both",
        "packs": (("1", "kg", 29900, 34900, 24900, 1, 26), ("5", "kg", 119900, 134900, 99900, 1, 15)),
        "featured_order": 7,
    },
    {
        "name": "DEMO Enriched Coco-Peat & Compost Mix",
        "slug": "demo-enriched-coco-peat-compost-mix",
        "category_slug": "soil-conditioners-and-composts",
        "image_name": "enriched-coco-peat-compost-mix.svg",
        "sku": "DEMO-ECCM-5KG",
        "second_sku": "DEMO-ECCM-20KG",
        "description": "Sample washed coco-peat and matured compost substrate blended for nursery trays, mulching, and lightweight raised beds.",
        "composition": "Illustrative low-EC buffered coco-peat mixed with matured farm compost. Electrical conductivity and pH are validated per lot.",
        "benefits": "Shown as a high-porosity compost substrate that helps retain balanced moisture while keeping roots well aerated.",
        "application_method": "Illustrative use: hydrate lightly if dry, fill nursery protrays or blend 1:1 with garden topsoil.",
        "compatible_crops": "Nursery seedlings, herbs, strawberries and polyhouse crops (sample use cases)",
        "farming_concerns": "Compost aeration, water retention and seedling establishment",
        "audience": "both",
        "packs": (("5", "kg", 32900, 37900, 27900, 1, 24), ("20", "kg", 109900, 124900, 92900, 1, 10)),
        "featured_order": 8,
    },
    # --- 5. Home & terrace garden ---
    {
        "name": "DEMO Terrace & Kitchen Garden Potting Mix",
        "slug": "demo-terrace-kitchen-garden-potting-mix",
        "category_slug": "home-and-terrace-garden",
        "image_name": "terrace-kitchen-garden-potting-mix.svg",
        "sku": "DEMO-TKPM-5KG",
        "second_sku": "DEMO-TKPM-10KG",
        "description": "Sample ready-to-pot organic blend tailored for balcony containers, grow bags, and rooftop vegetable gardens. Illustrative listing.",
        "composition": "Illustrative blend of matured compost, washed coco-peat, and neem cake fines for home container gardening.",
        "benefits": "Shown for home gardeners wanting a lightweight, clean-handling potting soil without chemical additives.",
        "application_method": "Illustrative use: fill containers leaving 3 cm headroom, transplant seedlings, and water gently until drainage begins.",
        "compatible_crops": "Tomato, chilli, brinjal, greens and container herbs (sample use cases)",
        "farming_concerns": "Home garden containers, terrace soil structure and drainage",
        "audience": "home_garden",
        "packs": (("5", "kg", 34900, 39900, 29900, 1, 32), ("10", "kg", 62900, 71900, 53900, 1, 18)),
        "featured_order": 9,
    },
    {
        "name": "DEMO Rose & Flowering Plant Bio-Feed",
        "slug": "demo-rose-flowering-plant-bio-feed",
        "category_slug": "home-and-terrace-garden",
        "image_name": "rose-flowering-plant-bio-feed.svg",
        "sku": "DEMO-RFBF-1KG",
        "second_sku": "DEMO-RFBF-2KG",
        "description": "Sample slow-release ornamental feed for potted roses, hibiscus, jasmine, and balcony flowering plants. Prices are illustrative.",
        "composition": "Illustrative plant-derived meal, composted manure and rock minerals formulated for flowering pots and garden borders.",
        "benefits": "Shown as a gentle organic top-dressing for flowering plants, ornamentals and home garden containers.",
        "application_method": "Illustrative use: loosen the top 2 cm of potting soil, work in 2-3 tablespoons around the pot rim monthly, and water well.",
        "compatible_crops": "Rose, hibiscus, jasmine, bougainvillea and ornamentals (sample use cases)",
        "farming_concerns": "Home garden flowering support, pot soil nutrition and bloom care",
        "audience": "home_garden",
        "packs": (("1", "kg", 19900, 22900, 16900, 1, 45), ("2", "kg", 35900, 41900, 30900, 1, 28)),
        "featured_order": 10,
    },
)


def seed_sample_catalogue(db: Session) -> bool:
    """Ensure every category and missing demo listing exist without overwriting live products."""
    category_map: dict[str, Category] = {}
    for spec in CATEGORIES:
        category = db.scalar(select(Category).where(Category.slug == spec["slug"]))
        if category is None:
            category = Category(
                name=spec["name"],
                slug=spec["slug"],
                icon=spec["icon"],
                description=spec["description"],
                is_active=True,
            )
            db.add(category)
            db.flush()
        category_map[spec["slug"]] = category

    inserted = False
    for sample in SAMPLES:
        slug = sample["slug"]
        cat = category_map[sample["category_slug"]]
        existing = db.scalar(select(Product).where(Product.slug == slug))
        if existing is not None:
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
            category_id=cat.id,
            composition=sample["composition"],
            benefits=sample["benefits"],
            application_method=sample["application_method"],
            compatible_crops=sample["compatible_crops"],
            farming_concerns=sample["farming_concerns"],
            regulatory_status="Demo listing - specifications and sale eligibility unverified",
            status="published",
        )
        product.image_url = f"/static/img/samples/{sample['image_name']}"
        product.image_alt = f"Illustration of {sample['name']} packaging; not actual packaging"
        product.storage_instructions = "Sample guidance: keep sealed in a cool, dry place. Check actual pack label."
        product.shelf_life = "See verified pack label before use"
        product.is_featured = True
        product.featured_order = sample["featured_order"]
        product.variants[0].mrp_minor = first_pack[3]

        second_pack = sample["packs"][1]
        second = add_variant(
            db,
            product,
            sku=sample["second_sku"],
            quantity=second_pack[0],
            unit=second_pack[1],
            retail_price_minor=second_pack[2],
            mrp_minor=second_pack[3],
            wholesale_price_minor=second_pack[4],
            minimum_order_quantity=second_pack[5],
        )
        db.flush()
        for variant, pack in ((product.variants[0], first_pack), (second, second_pack)):
            db.add(
                InventoryBatch(
                    variant_id=variant.id,
                    batch_code=f"{variant.sku}-SAMPLE",
                    available_quantity=pack[6],
                    state="available",
                )
            )
        inserted = True
    return inserted
