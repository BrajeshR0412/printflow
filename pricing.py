"""Demo print pricing calculator and validation helpers for PrintFlow."""

from __future__ import annotations

DEFAULT_BW_RATE = 2.0
DEFAULT_COLOUR_RATE = 8.0

PRINT_MODES = ("Black & White", "Colour")
PAPER_SIZES = ("A4", "A3")
PRINT_SIDES = ("Single-sided", "Double-sided")

PAPER_SIZE_MULTIPLIERS: dict[str, float] = {
    "A4": 1.0,
    "A3": 2.0,
}

DOUBLE_SIDED_DISCOUNT_RATE = 0.10

MAX_PAGES_PER_JOB = 2000
MAX_COPIES_PER_JOB = 500


def validate_pricing_inputs(
    pages: int,
    copies: int,
    print_mode: str,
    paper_size: str = "A4",
    print_sides: str = "Single-sided",
) -> None:
    """Validate page count, copy count, print mode, paper size, and printing side."""
    if isinstance(pages, bool) or not isinstance(pages, int):
        raise ValueError("Number of pages must be a whole number.")
    if pages < 1 or pages > MAX_PAGES_PER_JOB:
        raise ValueError(f"Number of pages must be between 1 and {MAX_PAGES_PER_JOB}.")

    if isinstance(copies, bool) or not isinstance(copies, int):
        raise ValueError("Number of copies must be a whole number.")
    if copies < 1 or copies > MAX_COPIES_PER_JOB:
        raise ValueError(f"Number of copies must be between 1 and {MAX_COPIES_PER_JOB}.")

    if print_mode not in PRINT_MODES:
        raise ValueError(f"Print type must be one of: {', '.join(PRINT_MODES)}.")

    if paper_size not in PAPER_SIZES:
        raise ValueError(f"Paper size must be one of: {', '.join(PAPER_SIZES)}.")

    if print_sides not in PRINT_SIDES:
        raise ValueError(f"Printing side must be one of: {', '.join(PRINT_SIDES)}.")


def validate_rates(bw_rate: float, colour_rate: float) -> None:
    """Validate administrator-configured demo print rates."""
    if bw_rate <= 0 or colour_rate <= 0:
        raise ValueError("Demo per-page rates must be greater than zero.")
    if bw_rate > 1000 or colour_rate > 1000:
        raise ValueError("Demo per-page rates cannot exceed ₹1000 per page.")


def get_rate_for_mode(
    print_mode: str,
    bw_rate: float = DEFAULT_BW_RATE,
    colour_rate: float = DEFAULT_COLOUR_RATE,
) -> float:
    """Return the configured demo per-page rate for A4 in the selected print mode."""
    validate_rates(float(bw_rate), float(colour_rate))
    if print_mode == "Black & White":
        return float(bw_rate)
    if print_mode == "Colour":
        return float(colour_rate)
    raise ValueError(f"Unsupported print mode: {print_mode}")


def calculate_print_cost(
    pages: int,
    copies: int,
    print_mode: str,
    paper_size: str = "A4",
    print_sides: str = "Single-sided",
    bw_rate: float = DEFAULT_BW_RATE,
    colour_rate: float = DEFAULT_COLOUR_RATE,
) -> dict:
    """
    Calculate total pages, base cost, double-sided discount, and final estimated cost.

    Formula:
        Total Pages = Pages * Copies
        Base Printing Cost = Total Pages * Selected Per-Page Rate * Paper Size Multiplier
        Double-Sided Discount = Base Printing Cost * 10% (if Double-sided, else 0)
        Final Estimated Cost = Base Printing Cost - Discount
    """
    validate_pricing_inputs(
        pages=pages,
        copies=copies,
        print_mode=print_mode,
        paper_size=paper_size,
        print_sides=print_sides,
    )
    base_rate = get_rate_for_mode(print_mode, bw_rate=bw_rate, colour_rate=colour_rate)
    size_multiplier = PAPER_SIZE_MULTIPLIERS[paper_size]
    total_pages = pages * copies

    effective_rate_per_page = round(base_rate * size_multiplier, 2)
    base_cost = round(total_pages * base_rate * size_multiplier, 2)
    discount_amount = (
        round(base_cost * DOUBLE_SIDED_DISCOUNT_RATE, 2)
        if print_sides == "Double-sided"
        else 0.0
    )
    estimated_cost = round(base_cost - discount_amount, 2)

    return {
        "pages": pages,
        "copies": copies,
        "total_pages": total_pages,
        "print_mode": print_mode,
        "paper_size": paper_size,
        "print_sides": print_sides,
        "rate_per_page": round(base_rate, 2),
        "size_multiplier": size_multiplier,
        "effective_rate_per_page": effective_rate_per_page,
        "base_cost": base_cost,
        "discount_percent": 10 if print_sides == "Double-sided" else 0,
        "discount_amount": discount_amount,
        "estimated_cost": estimated_cost,
        "is_demo_rate": True,
    }
