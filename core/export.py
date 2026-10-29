"""Export completed sheet images without UI or layout dependencies."""

from __future__ import annotations

from io import BytesIO
from os import PathLike
from typing import BinaryIO

from PIL import Image

from core.units import DPI, mm_to_px


OUTPUT_DPI = DPI
# Quality bounds for fitting a file-size limit.  95 is the default export
# quality; above it JPEG grows quickly for no visible gain.
AUTO_QUALITY_RANGE = (10, 95)
ExportDestination = str | PathLike[str] | BinaryIO


def export_jpeg(
    image: Image.Image,
    path: ExportDestination,
    *,
    quality: int = 95,
    dpi: int = OUTPUT_DPI,
) -> None:
    """Save an image as an opaque 4:4:4 JPEG at the requested DPI."""
    image.convert("RGB").save(
        path,
        format="JPEG",
        quality=quality,
        subsampling=0,
        dpi=(dpi, dpi),
    )


def render_photo(
    photo: Image.Image,
    width_mm: float,
    height_mm: float,
    *,
    resample=Image.Resampling.LANCZOS,
) -> Image.Image:
    """Resize one completed photo to its exact physical size at 300 DPI."""
    return photo.resize(
        (mm_to_px(width_mm), mm_to_px(height_mm)),
        resample=resample,
    )


def export_png(
    sheet_image: Image.Image,
    path: ExportDestination,
    *,
    dpi: int = OUTPUT_DPI,
) -> None:
    """Save a completed image as a PNG with the requested DPI metadata."""
    sheet_image.save(
        path,
        format="PNG",
        dpi=(dpi, dpi),
    )


def export_pdf(
    sheet_image: Image.Image,
    path: ExportDestination,
    *,
    quality: int = 95,
    dpi: int = OUTPUT_DPI,
) -> None:
    """Save a PDF whose physical page follows its pixel size and DPI.

    Pillow stores RGB PDF images as DCTDecode JPEG streams, so ``quality``
    controls their compression just as it does for JPEG export.
    """
    sheet_image.convert("RGB").save(
        path,
        format="PDF",
        quality=quality,
        resolution=dpi,
    )


def resample_to_dpi(
    image: Image.Image,
    width_mm: float,
    height_mm: float,
    dpi: int,
    *,
    resample=Image.Resampling.LANCZOS,
) -> Image.Image:
    """Resize an image to preserve its physical size at a new pixel density."""
    target_size = (mm_to_px(width_mm, dpi), mm_to_px(height_mm, dpi))
    if image.size == target_size:
        return image.copy()
    return image.resize(target_size, resample=resample)


def estimate_export_bytes(
    image: Image.Image,
    fmt: str,
    **options: int,
) -> int:
    """Encode an image in memory and return the resulting byte count."""
    normalized_format = fmt.upper()
    dpi = options.pop("dpi", OUTPUT_DPI)
    quality = options.pop("quality", 95)
    if options:
        names = ", ".join(sorted(options))
        raise TypeError(f"unsupported export options: {names}")

    buffer = BytesIO()
    if normalized_format in {"JPG", "JPEG"}:
        export_jpeg(image, buffer, quality=quality, dpi=dpi)
    elif normalized_format == "PNG":
        export_png(image, buffer, dpi=dpi)
    elif normalized_format == "PDF":
        export_pdf(image, buffer, quality=quality, dpi=dpi)
    else:
        raise ValueError(f"unsupported export format: {fmt}")
    return buffer.tell()


def fit_quality_to_size(
    image: Image.Image,
    fmt: str,
    max_bytes: int,
    *,
    dpi: int = OUTPUT_DPI,
) -> tuple[int, int] | None:
    """Return the highest quality, with its byte count, that fits ``max_bytes``.

    Searches ``AUTO_QUALITY_RANGE`` by bisection, relying on encoded size
    growing with quality.  Only qualities that were actually encoded within
    the limit are ever returned, so the result always fits.  ``None`` means
    even the lowest quality is too large.
    """
    lowest, highest = AUTO_QUALITY_RANGE
    best: tuple[int, int] | None = None
    while lowest <= highest:
        quality = (lowest + highest) // 2
        byte_count = estimate_export_bytes(image, fmt, dpi=dpi, quality=quality)
        if byte_count <= max_bytes:
            best = (quality, byte_count)
            lowest = quality + 1
        else:
            highest = quality - 1
    return best
