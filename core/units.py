"""Physical unit conversion for the 300 DPI output pipeline."""

DPI = 300
MM_PER_INCH = 25.4


def mm_to_px(mm: float, dpi: int = DPI) -> int:
    """Convert millimetres to pixels at the requested output resolution."""
    return round(mm / MM_PER_INCH * dpi)


def px_to_mm(px: float, dpi: int = DPI) -> float:
    """Convert pixels to millimetres at the given resolution."""
    return px / dpi * MM_PER_INCH
