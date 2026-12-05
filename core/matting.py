"""Offline foreground extraction and fixed-color background replacement."""

from functools import lru_cache
from pathlib import Path
import sys

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image


def _resolve_model_dir() -> Path:
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root is not None:
        base_path = Path(bundle_root)
    else:
        base_path = Path(__file__).resolve().parents[1]
    return base_path / "assets" / "models"


BACKGROUND_COLORS = {
    "白": (255, 255, 255),
    "蓝": (67, 142, 219),
    "红": (255, 0, 0),
}
_MODEL_INPUT_SIZE = (512, 512)


def _model_path() -> Path:
    return _resolve_model_dir() / "hivision_modnet.onnx"


@lru_cache(maxsize=1)
def _get_session() -> ort.InferenceSession:
    model_path = _model_path()
    if not model_path.is_file():
        raise FileNotFoundError(f"missing bundled matting model: {model_path}")
    return ort.InferenceSession(
        str(model_path),
        sess_options=ort.SessionOptions(),
        providers=["CPUExecutionProvider"],
    )


def _predict_alpha(image: Image.Image) -> Image.Image:
    """Infer a soft foreground mask sized to match ``image``."""
    # Adapted from HivisionIDPhotos' human_matting.py (Zeyi Lin and the
    # SwanLab Team, Apache-2.0). Accept Pillow RGB and use our cached CPU
    # session and alpha-only output. See THIRD_PARTY_NOTICES.md.
    bgr = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    resized = cv2.resize(bgr, _MODEL_INPUT_SIZE, interpolation=cv2.INTER_AREA)
    normalized = resized.astype(np.float32) / 127.5 - 1.0
    batch = np.ascontiguousarray(normalized.transpose(2, 0, 1)[None])
    session = _get_session()
    input_name = session.get_inputs()[0].name
    output_name = session.get_outputs()[0].name
    prediction = session.run([output_name], {input_name: batch})[0][0, 0]
    alpha = (np.clip(prediction, 0, 1) * 255).astype(np.uint8)
    return Image.fromarray(cv2.resize(alpha, image.size, interpolation=cv2.INTER_AREA))


def extract_foreground(image: Image.Image) -> Image.Image:
    """Run offline ONNX inference and attach its soft alpha to the source RGB."""
    source = image if image.mode == "RGB" else image.convert("RGB")
    mask = _predict_alpha(source)
    foreground = source.convert("RGBA")
    foreground.putalpha(mask)
    return foreground


def composite_background(foreground: Image.Image, background: str) -> Image.Image:
    """Composite an RGBA foreground over one of the three plan colors."""
    try:
        color = BACKGROUND_COLORS[background]
    except KeyError as error:
        choices = ", ".join(BACKGROUND_COLORS)
        raise ValueError(f"unknown background {background!r}; choose {choices}") from error

    rgba = foreground.convert("RGBA")
    background_image = Image.new("RGBA", rgba.size, color + (255,))
    return Image.alpha_composite(background_image, rgba).convert("RGB")


def replace_background(image: Image.Image, background: str) -> Image.Image:
    """Extract a foreground and composite it over the selected fixed color."""
    return composite_background(extract_foreground(image), background)
