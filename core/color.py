"""Colour management for imported photos."""

from __future__ import annotations

import io

from PIL import Image, ImageCms


_SRGB_PROFILE = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
_CONVERTIBLE_MODES = ("RGB", "L", "CMYK")


def to_srgb(image: Image.Image) -> Image.Image:
    """Return an untagged RGB copy of ``image`` whose pixels are in sRGB.

    Phones tag photos with wider colour spaces such as Display P3.  A plain
    ``convert("RGB")`` keeps the numbers but loses their meaning, and every
    file this app writes is untagged, which viewers read as sRGB: four of the
    five private samples came out about 10% less saturated, mean delta E 1-4.
    The conversion follows Photoshop's default of relative colorimetric with
    black point compensation.  A missing or unusable profile leaves the pixels
    as they are, which is all the old behaviour ever did.
    """
    source = image if image.mode in _CONVERTIBLE_MODES else image.convert("RGB")
    icc_profile = source.info.get("icc_profile")
    converted = None
    if icc_profile:
        try:
            converted = ImageCms.profileToProfile(
                source,
                ImageCms.ImageCmsProfile(io.BytesIO(icc_profile)),
                _SRGB_PROFILE,
                renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                outputMode="RGB",
                flags=ImageCms.Flags.BLACKPOINTCOMPENSATION,
            )
        except (ImageCms.PyCMSError, OSError, ValueError):
            converted = None
    if converted is None:
        converted = source.convert("RGB")

    # The copy inherits the source's info; a stale tag would make PNG export
    # re-apply the original space to pixels that are already sRGB.
    converted.info.pop("icc_profile", None)
    return converted
