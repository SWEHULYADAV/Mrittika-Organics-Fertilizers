from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


class PricingError(ValueError):
    """Raised when a monetary input cannot be represented safely."""


def parse_rupees_to_minor(value: str) -> int:
    """Convert an INR string to paise without binary floating-point arithmetic."""
    try:
        amount = Decimal(value.strip())
        if not amount.is_finite():
            raise InvalidOperation
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amount < 0 or amount > Decimal("999999999.99"):
            raise PricingError("Price is outside the supported range")
    except (InvalidOperation, AttributeError, ValueError) as exc:
        raise PricingError("Enter a valid price") from exc
    return int(amount * 100)


def included_tax_minor(gross_minor: int, rate_basis_points: int) -> int:
    """Return tax included in a non-negative gross amount using exact half-up integer rounding."""
    if gross_minor < 0:
        raise PricingError("Gross amount cannot be negative")
    if rate_basis_points < 0 or rate_basis_points > 10_000:
        raise PricingError("Tax rate is outside the supported range")
    if not rate_basis_points:
        return 0
    denominator = 10_000 + rate_basis_points
    numerator = gross_minor * rate_basis_points
    return (numerator + denominator // 2) // denominator
