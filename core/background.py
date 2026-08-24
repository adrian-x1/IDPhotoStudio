"""Conservative backdrop sampling for automatic cut-line selection."""

from __future__ import annotations

import numpy as np
from PIL import Image


CORNER_PATCH_RATIO = 0.01
CORNER_PATCH_MINIMUM_PX = 8
WHITE_CHANNEL_MINIMUM = 230
WHITE_CHANNEL_SPREAD_MAXIMUM = 15

# These thresholds come from five private sample photos and need recalculating
# against a larger dataset.  Two of the five had contradictory top corners, so
# both corners must pass: a single corner may contain hair or nearby clutter.
# The 230 brightness floor is intentionally conservative.  Sample 7 measured
# (229, 229, 228) at its top-left corner; that light grey edge remains visible
# on white paper and must not automatically gain cut lines.  A 225 floor gives
# the same outcomes for the current n=5 because that sample's other corner is
# brown, so the data cannot distinguish 225 from 230.  We retain 230 on the
# "prefer a missed aid over unwanted printed lines" principle.


def _corner_is_white(mean_rgb: np.ndarray) -> bool:
    return bool(
        mean_rgb.min() >= WHITE_CHANNEL_MINIMUM
        and mean_rgb.max() - mean_rgb.min() <= WHITE_CHANNEL_SPREAD_MAXIMUM
    )


def is_white_backdrop(image: Image.Image) -> bool:
    """Report whether both top corners look like a white studio backdrop."""
    source = image if image.mode == "RGB" else image.convert("RGB")
    width, height = source.size
    patch_size = max(
        CORNER_PATCH_MINIMUM_PX,
        round(min(width, height) * CORNER_PATCH_RATIO),
    )
    if width < patch_size * 2 or height < patch_size * 2:
        return False

    pixels = np.asarray(source, dtype=np.float64)
    left_mean = pixels[:patch_size, :patch_size].mean(axis=(0, 1))
    right_mean = pixels[:patch_size, width - patch_size :].mean(axis=(0, 1))
    return _corner_is_white(left_mean) and _corner_is_white(right_mean)
