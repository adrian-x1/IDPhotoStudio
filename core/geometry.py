"""Pure affine geometry for source-image head alignment."""

import math

import numpy as np

from core.crop import CropBox, Point


def rotation_matrix(center: Point, degrees: float) -> tuple[float, ...]:
    """Return a forward affine rotation around ``center`` in image coordinates."""
    angle = math.radians(degrees)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    a, b = cosine, -sine
    d, e = sine, cosine
    c = center.x - a * center.x - b * center.y
    f = center.y - d * center.x - e * center.y
    return a, b, c, d, e, f


def invert_affine(matrix: tuple[float, ...]) -> tuple[float, ...]:
    """Return the inverse of a six-value affine matrix.

    ``PIL.Image.transform(size, AFFINE, data)`` 的 ``data`` 是「输出坐标 →
    输入坐标」的映射，所以要让画面按 ``rotation_matrix(center, θ)`` 转，
    传给 PIL 的必须是 ``invert_affine(rotation_matrix(center, θ))``，不是它本身。
    """
    a, b, c, d, e, f = matrix
    determinant = a * e - b * d
    if abs(determinant) < 1e-12:
        raise ValueError("affine matrix is singular")

    inverse_a = e / determinant
    inverse_b = -b / determinant
    inverse_d = -d / determinant
    inverse_e = a / determinant
    inverse_c = -(inverse_a * c + inverse_b * f)
    inverse_f = -(inverse_d * c + inverse_e * f)
    return (
        inverse_a,
        inverse_b,
        inverse_c,
        inverse_d,
        inverse_e,
        inverse_f,
    )


def apply_affine(matrix: tuple[float, ...], points: np.ndarray) -> np.ndarray:
    """Apply an affine matrix to an ``(N, 2)`` array without mutating it."""
    point_array = np.asarray(points, dtype=float)
    if point_array.ndim != 2 or point_array.shape[1] != 2:
        raise ValueError("points must have shape (N, 2)")

    a, b, c, d, e, f = matrix
    transformed = np.empty(point_array.shape, dtype=float)
    transformed[:, 0] = a * point_array[:, 0] + b * point_array[:, 1] + c
    transformed[:, 1] = d * point_array[:, 0] + e * point_array[:, 1] + f
    return transformed


def corners_within(
    box: CropBox,
    matrix: tuple[float, ...],
    image_width: int,
    image_height: int,
) -> bool:
    """Return whether corrected-frame crop corners map inside the source image."""
    corrected_corners = np.asarray(
        [
            (box.left, box.top),
            (box.right, box.top),
            (box.right, box.bottom),
            (box.left, box.bottom),
        ],
        dtype=float,
    )
    source_corners = apply_affine(invert_affine(matrix), corrected_corners)
    return bool(
        np.all(source_corners[:, 0] >= 0.0)
        and np.all(source_corners[:, 0] <= image_width)
        and np.all(source_corners[:, 1] >= 0.0)
        and np.all(source_corners[:, 1] <= image_height)
    )
