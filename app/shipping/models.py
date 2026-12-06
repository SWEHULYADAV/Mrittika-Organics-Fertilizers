from __future__ import annotations

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class ShippingZone(Base):
    __tablename__ = "shipping_zones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    flat_rate_minor: Mapped[int] = mapped_column(Integer, default=0)
    free_shipping_threshold_minor: Mapped[int] = mapped_column(Integer, default=0)
    cod_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    local_pickup_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    estimated_days_min: Mapped[int] = mapped_column(Integer, default=2)
    estimated_days_max: Mapped[int] = mapped_column(Integer, default=7)

    pincodes: Mapped[list[ShippingPincode]] = relationship(back_populates="zone", cascade="all, delete-orphan")


class ShippingPincode(Base):
    __tablename__ = "shipping_pincodes"
    __table_args__ = (UniqueConstraint("pincode", name="uq_shipping_pincode"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("shipping_zones.id", ondelete="CASCADE"), index=True)
    pincode: Mapped[str] = mapped_column(String(6), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    zone: Mapped[ShippingZone] = relationship(back_populates="pincodes")
