from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.catalog.models import Category, Product, ProductVariant
from app.commerce.models import InventoryBatch

VALID_AUDIENCES = {"farmers", "home_garden", "both"}
VALID_UNITS = {"g", "kg", "ml", "l", "bag", "packet", "bottle", "carton", "drum", "tonne"}
VALID_PRODUCT_STATUSES = {"draft", "published", "archived"}
REVIEW_MARKERS = {"REQUIRES VERIFIED", "VERIFY BEFORE", "REVIEW REQUIRED"}


def slugify(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return value or "product"


def validate_media_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if value.startswith("/media/"):
        return value[:1000]
    parsed = urlparse(value)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("Image URL must be a complete HTTP or HTTPS URL")
    if parsed.username or parsed.password:
        raise ValueError("Image URL must not contain embedded credentials")
    return value[:1000]


def format_quantity(value: Decimal) -> str:
    rendered = format(value.normalize(), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def parse_quantity(value: str) -> Decimal:
    try:
        parsed = Decimal(value.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError("Quantity must be a valid number") from exc
    if parsed <= 0 or parsed > Decimal("1000000"):
        raise ValueError("Quantity is outside the supported range")
    return parsed


def published_products(
    db: Session,
    query: str | None = None,
    *,
    audience: str | None = None,
    category_slug: str | None = None,
    in_stock_only: bool = False,
) -> list[Product]:
    stmt = (
        select(Product)
        .options(selectinload(Product.variants), selectinload(Product.category))
        .where(Product.status == "published")
    )
    if query:
        pattern = f"%{query.strip()}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(pattern),
                Product.description.ilike(pattern),
                Product.composition.ilike(pattern),
                Product.benefits.ilike(pattern),
            )
        )
    if audience in VALID_AUDIENCES - {"both"}:
        stmt = stmt.where(Product.audience.in_([audience, "both"]))
    if category_slug:
        from app.catalog.models import Category

        stmt = stmt.join(Category, Product.category_id == Category.id).where(Category.slug == category_slug)
    products = list(
        db.scalars(stmt.order_by(Product.is_featured.desc(), Product.featured_order, Product.name)).unique()
    )
    if not in_stock_only:
        return products
    return [product for product in products if product_available_stock(db, product) > 0]


def get_published_product(db: Session, slug: str) -> Product | None:
    return db.scalar(
        select(Product)
        .options(
            selectinload(Product.variants),
            selectinload(Product.dosages),
            selectinload(Product.category),
        )
        .where(Product.slug == slug, Product.status == "published")
    )


def variant_available_stock(db: Session, variant_id: int) -> int:
    batches = db.scalars(
        select(InventoryBatch).where(
            InventoryBatch.variant_id == variant_id,
            InventoryBatch.state == "available",
            or_(InventoryBatch.expiry_date == "", InventoryBatch.expiry_date >= date.today().isoformat()),
        )
    ).all()
    return sum(max(batch.available_quantity - batch.reserved_quantity, 0) for batch in batches)


def product_available_stock(db: Session, product: Product) -> int:
    return sum(variant_available_stock(db, variant.id) for variant in product.variants if variant.is_active)


def create_product(
    db: Session,
    *,
    name: str,
    description: str,
    price_minor: int,
    stock_sku: str,
    quantity: str = "1",
    unit: str = "kg",
    wholesale_price_minor: int | None = None,
    minimum_order_quantity: int = 1,
    maximum_order_quantity: int = 999,
    audience: str = "both",
    category_id: int | None = None,
    image_url: str = "",
    composition: str = "[REQUIRES VERIFIED LABEL DATA]",
    benefits: str = "[REQUIRES VERIFIED BUSINESS DATA]",
    application_method: str = "[REQUIRES VERIFIED LABEL DATA]",
    manufacturer: str = "",
    country_of_origin: str = "India",
    hsn_code: str = "",
    gst_rate_basis_points: int = 0,
    compatible_crops: str = "",
    farming_concerns: str = "",
    regulatory_status: str = "Review required",
    status: str = "published",
) -> Product:
    clean_name = name.strip()
    clean_description = description.strip()
    clean_sku = stock_sku.strip().upper()
    if len(clean_name) < 3:
        raise ValueError("Product name must contain at least 3 characters")
    if len(clean_description) < 4:
        raise ValueError("Product description must contain at least 4 characters")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{2,99}", clean_sku):
        raise ValueError("SKU may contain letters, numbers, dots, underscores and hyphens")
    if db.scalar(select(ProductVariant.id).where(ProductVariant.sku == clean_sku)):
        raise ValueError("SKU already exists")
    if price_minor < 1:
        raise ValueError("Retail price must be greater than zero")
    if wholesale_price_minor is not None and wholesale_price_minor < 1:
        raise ValueError("Wholesale price must be greater than zero")
    if wholesale_price_minor is not None and wholesale_price_minor > price_minor:
        raise ValueError("Wholesale price cannot exceed retail price")
    if (
        minimum_order_quantity < 1
        or maximum_order_quantity < minimum_order_quantity
        or maximum_order_quantity > 100_000
    ):
        raise ValueError("Order quantity limits are invalid")
    if audience not in VALID_AUDIENCES:
        raise ValueError("Unsupported audience")
    if status not in VALID_PRODUCT_STATUSES:
        raise ValueError("Unsupported product status")
    unit = unit.strip().lower()
    if unit not in VALID_UNITS:
        raise ValueError("Unsupported package unit")
    parsed_quantity = parse_quantity(quantity)
    clean_hsn = hsn_code.strip()
    if clean_hsn and not re.fullmatch(r"[0-9]{4,8}", clean_hsn):
        raise ValueError("HSN must contain 4 to 8 digits")
    if gst_rate_basis_points < 0 or gst_rate_basis_points > 10_000:
        raise ValueError("GST rate must be between 0% and 100%")
    if category_id is not None and not db.get(Category, category_id):
        raise ValueError("Selected category was not found")

    base_slug = slugify(clean_name)
    slug = base_slug
    count = 2
    while db.scalar(select(Product.id).where(Product.slug == slug)):
        slug = f"{base_slug}-{count}"
        count += 1

    product = Product(
        name=clean_name,
        slug=slug,
        category_id=category_id,
        short_description=clean_description[:500],
        description=clean_description,
        composition=composition.strip() or "[REQUIRES VERIFIED LABEL DATA]",
        benefits=benefits.strip() or "[REQUIRES VERIFIED BUSINESS DATA]",
        application_method=application_method.strip() or "[REQUIRES VERIFIED LABEL DATA]",
        audience=audience,
        manufacturer=manufacturer.strip()[:220],
        country_of_origin=country_of_origin.strip()[:120] or "India",
        hsn_code=clean_hsn,
        gst_rate_basis_points=gst_rate_basis_points,
        compatible_crops=compatible_crops.strip(),
        farming_concerns=farming_concerns.strip(),
        regulatory_status=regulatory_status.strip()[:120] or "Review required",
        image_url=validate_media_url(image_url),
        image_alt=f"{clean_name} product package",
        status=status,
        seo_title=clean_name,
        seo_description=clean_description[:300],
    )
    product.variants.append(
        ProductVariant(
            sku=clean_sku,
            label=f"{format_quantity(parsed_quantity)} {unit}",
            quantity=parsed_quantity,
            unit=unit,
            mrp_minor=price_minor,
            retail_price_minor=price_minor,
            wholesale_price_minor=wholesale_price_minor,
            minimum_order_quantity=minimum_order_quantity,
            maximum_order_quantity=maximum_order_quantity,
        )
    )
    db.add(product)
    db.flush()
    return product


def add_variant(
    db: Session,
    product: Product,
    *,
    sku: str,
    quantity: str,
    unit: str,
    retail_price_minor: int,
    mrp_minor: int,
    wholesale_price_minor: int | None,
    minimum_order_quantity: int,
    maximum_order_quantity: int = 999,
) -> ProductVariant:
    clean_sku = sku.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{2,99}", clean_sku):
        raise ValueError("SKU may contain letters, numbers, dots, underscores and hyphens")
    if db.scalar(select(ProductVariant.id).where(ProductVariant.sku == clean_sku)):
        raise ValueError("SKU already exists")
    unit = unit.strip().lower()
    if unit not in VALID_UNITS:
        raise ValueError("Unsupported package unit")
    parsed_quantity = parse_quantity(quantity)
    if retail_price_minor < 1 or mrp_minor < retail_price_minor:
        raise ValueError("MRP must be greater than or equal to retail price")
    if wholesale_price_minor is not None and wholesale_price_minor > retail_price_minor:
        raise ValueError("Wholesale price cannot exceed retail price")
    if (
        minimum_order_quantity < 1
        or maximum_order_quantity < minimum_order_quantity
        or maximum_order_quantity > 100_000
    ):
        raise ValueError("Order quantity limits are invalid")
    variant = ProductVariant(
        product_id=product.id,
        sku=clean_sku,
        label=f"{format_quantity(parsed_quantity)} {unit}",
        quantity=parsed_quantity,
        unit=unit,
        mrp_minor=mrp_minor,
        retail_price_minor=retail_price_minor,
        wholesale_price_minor=wholesale_price_minor,
        minimum_order_quantity=minimum_order_quantity,
        maximum_order_quantity=maximum_order_quantity,
        is_active=True,
    )
    db.add(variant)
    db.flush()
    return variant


def update_variant(
    db: Session,
    variant: ProductVariant,
    *,
    retail_price_minor: int,
    mrp_minor: int,
    wholesale_price_minor: int | None,
    minimum_order_quantity: int,
    maximum_order_quantity: int,
    is_active: bool,
    sku: str | None = None,
    quantity: str | None = None,
    unit: str | None = None,
) -> ProductVariant:
    if retail_price_minor < 1:
        raise ValueError("Retail price must be greater than zero")
    if mrp_minor < retail_price_minor:
        raise ValueError("MRP must be greater than or equal to retail price")
    if wholesale_price_minor is not None and wholesale_price_minor < 1:
        raise ValueError("Wholesale price must be greater than zero")
    if wholesale_price_minor is not None and wholesale_price_minor > retail_price_minor:
        raise ValueError("Wholesale price cannot exceed retail price")
    if (
        minimum_order_quantity < 1
        or maximum_order_quantity < minimum_order_quantity
        or maximum_order_quantity > 100_000
    ):
        raise ValueError("Order quantity limits are invalid")
    if sku is not None:
        clean_sku = sku.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{2,99}", clean_sku):
            raise ValueError("SKU may contain letters, numbers, dots, underscores and hyphens")
        duplicate = db.scalar(
            select(ProductVariant.id).where(ProductVariant.sku == clean_sku, ProductVariant.id != variant.id)
        )
        if duplicate:
            raise ValueError("SKU already exists")
        variant.sku = clean_sku
    if quantity is not None:
        variant.quantity = parse_quantity(quantity)
    if unit is not None:
        clean_unit = unit.strip().lower()
        if clean_unit not in VALID_UNITS:
            raise ValueError("Unsupported package unit")
        variant.unit = clean_unit
    variant.label = f"{format_quantity(variant.quantity)} {variant.unit}"
    variant.retail_price_minor = retail_price_minor
    variant.mrp_minor = mrp_minor
    variant.wholesale_price_minor = wholesale_price_minor
    variant.minimum_order_quantity = minimum_order_quantity
    variant.maximum_order_quantity = maximum_order_quantity
    variant.is_active = is_active
    db.flush()
    return variant


def product_listing_issues(product: Product) -> list[str]:
    """Return actionable reasons a product must not be publicly listed."""
    issues: list[str] = []
    if not product.category or not product.category.is_active:
        issues.append("Select an active category")
    if len(product.short_description.strip()) < 10:
        issues.append("Add a useful short description (at least 10 characters)")
    if len(product.description.strip()) < 20:
        issues.append("Add a complete product description (at least 20 characters)")
    required_copy = {
        "composition": product.composition,
        "benefits": product.benefits,
        "application method": product.application_method,
        "storage instructions": product.storage_instructions,
        "shelf life": product.shelf_life,
    }
    for label, value in required_copy.items():
        upper = (value or "").upper()
        if not value.strip() or any(marker in upper for marker in REVIEW_MARKERS):
            issues.append(f"Replace the placeholder in {label}")
    if not product.manufacturer.strip():
        issues.append("Add the manufacturer")
    if not re.fullmatch(r"[0-9]{4,8}", product.hsn_code.strip()):
        issues.append("Add a valid 4 to 8 digit HSN code")
    if not product.image_url.strip():
        issues.append("Upload a product image")
    if not product.image_alt.strip():
        issues.append("Add product image alt text")
    active_variants = [variant for variant in product.variants if variant.is_active]
    if not active_variants:
        issues.append("Keep at least one package variant active")
    for variant in active_variants:
        if variant.retail_price_minor < 1 or variant.mrp_minor < variant.retail_price_minor:
            issues.append(f"Correct pricing for SKU {variant.sku}")
        if variant.maximum_order_quantity < variant.minimum_order_quantity:
            issues.append(f"Correct order limits for SKU {variant.sku}")
    return issues


def set_product_status(product: Product, status: str) -> None:
    if status not in {"draft", "published"}:
        raise ValueError("Product can only be set to draft or published here")
    if status == "published":
        issues = product_listing_issues(product)
        if issues:
            raise ValueError("Cannot publish: " + "; ".join(issues))
    product.status = status


def list_categories(db: Session, *, active_only: bool = False) -> list[Category]:
    stmt = select(Category).order_by(Category.name)
    if active_only:
        stmt = stmt.where(Category.is_active.is_(True))
    return list(db.scalars(stmt))


def create_category(db: Session, *, name: str, description: str = "", icon: str = "leaf") -> Category:
    clean_name = name.strip()
    if len(clean_name) < 2:
        raise ValueError("Category name must contain at least 2 characters")
    if db.scalar(select(Category.id).where(func.lower(Category.name) == clean_name.lower())):
        raise ValueError("Category name already exists")
    base_slug = slugify(clean_name)
    slug = base_slug
    count = 2
    while db.scalar(select(Category.id).where(Category.slug == slug)):
        slug = f"{base_slug}-{count}"
        count += 1
    category = Category(
        name=clean_name,
        slug=slug,
        description=description.strip()[:500],
        icon=icon.strip()[:60] or "leaf",
    )
    db.add(category)
    db.flush()
    return category


def update_category(
    db: Session, category: Category, *, name: str, description: str, icon: str, is_active: bool
) -> Category:
    clean_name = name.strip()
    if len(clean_name) < 2:
        raise ValueError("Category name must contain at least 2 characters")
    duplicate = db.scalar(
        select(Category.id).where(func.lower(Category.name) == clean_name.lower(), Category.id != category.id)
    )
    if duplicate:
        raise ValueError("Category name already exists")
    if not is_active and category.is_active:
        db.flush()
        published_product = db.scalar(
            select(Product.id)
            .where(
                (Product.category_id == category.id) | (Product.category == category),
                Product.status == "published",
            )
            .limit(1)
        )
        if published_product:
            raise ValueError("Unlist or move published products before deactivating this category")
    category.name = clean_name
    category.description = description.strip()[:500]
    category.icon = icon.strip()[:60] or "leaf"
    category.is_active = is_active
    db.flush()
    return category
