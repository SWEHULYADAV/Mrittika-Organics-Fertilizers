from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    slug: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(500), default="")
    icon: Mapped[str] = mapped_column(String(60), default="leaf")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    slug: Mapped[str] = mapped_column(String(220), unique=True, index=True)
    short_description: Mapped[str] = mapped_column(String(500), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    composition: Mapped[str] = mapped_column(Text, default="[REQUIRES VERIFIED LABEL DATA]")
    benefits: Mapped[str] = mapped_column(Text, default="[REQUIRES VERIFIED BUSINESS DATA]")
    application_method: Mapped[str] = mapped_column(Text, default="[REQUIRES VERIFIED LABEL DATA]")
    storage_instructions: Mapped[str] = mapped_column(Text, default="Store as directed on the verified product label.")
    shelf_life: Mapped[str] = mapped_column(String(120), default="[VERIFY BEFORE PUBLISHING]")
    audience: Mapped[str] = mapped_column(String(40), default="both", index=True)
    regulatory_status: Mapped[str] = mapped_column(String(120), default="Review required")
    manufacturer: Mapped[str] = mapped_column(String(220), default="")
    country_of_origin: Mapped[str] = mapped_column(String(120), default="India")
    hsn_code: Mapped[str] = mapped_column(String(20), default="")
    gst_rate_basis_points: Mapped[int] = mapped_column(Integer, default=0)
    compatible_crops: Mapped[str] = mapped_column(Text, default="")
    farming_concerns: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str] = mapped_column(String(1000), default="")
    image_alt: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False)
    featured_order: Mapped[int] = mapped_column(Integer, default=0)
    seo_title: Mapped[str] = mapped_column(String(200), default="")
    seo_description: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    category: Mapped[Category | None] = relationship()
    variants: Mapped[list["ProductVariant"]] = relationship(back_populates="product", cascade="all, delete-orphan")
    dosages: Mapped[list["ProductDosage"]] = relationship(back_populates="product", cascade="all, delete-orphan")


class ProductVariant(Base):
    __tablename__ = "product_variants"
    __table_args__ = (UniqueConstraint("product_id", "sku"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(100))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    unit: Mapped[str] = mapped_column(String(20))
    mrp_minor: Mapped[int] = mapped_column(Integer)
    retail_price_minor: Mapped[int] = mapped_column(Integer)
    wholesale_price_minor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    minimum_order_quantity: Mapped[int] = mapped_column(Integer, default=1)
    maximum_order_quantity: Mapped[int] = mapped_column(Integer, default=999)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    product: Mapped[Product] = relationship(back_populates="variants")


class ProductDosage(Base):
    __tablename__ = "product_dosages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    audience: Mapped[str] = mapped_column(String(40))
    crop_or_plant: Mapped[str] = mapped_column(String(150))
    method: Mapped[str] = mapped_column(String(150))
    exact_label_wording: Mapped[str] = mapped_column(Text)
    source_reference: Mapped[str] = mapped_column(String(300), default="")
    approval_status: Mapped[str] = mapped_column(String(30), default="draft")

    product: Mapped[Product] = relationship(back_populates="dosages")
