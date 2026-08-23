"""Shared MediaPipe FaceLandmarker index constants."""


RIGHT_EYE_LID = [
    33, 7, 163, 144, 145, 153, 154, 155,
    133, 173, 157, 158, 159, 160, 161, 246,
]
LEFT_EYE_LID = [
    362, 382, 381, 380, 374, 373, 390, 249,
    263, 466, 388, 387, 386, 385, 384, 398,
]

SYMMETRIC_PAIRS = [
    (33, 263),   # outer eye corners
    (133, 362),  # inner eye corners
    (61, 291),   # mouth corners
    (46, 276),   # outer brows
    (105, 334),  # middle brows
    (107, 336),  # inner brows
    (234, 454),  # outer cheeks
    (58, 288),   # jaw
    (172, 397),  # jaw
    (136, 365),  # jaw
    (150, 379),  # jaw
    (176, 400),  # jaw
    (132, 361),  # preauricular points
]
OUTER_EYE_CORNERS = SYMMETRIC_PAIRS[0]
NOSE_WING_PAIRS = [(98, 327), (115, 344)]

# Mean aggregation selected by scripts/calibrate_midline_anchor.py with n=5:
# lower-face mean/worst 1.801/2.850% IOD, forehead 3.860/8.769% IOD,
# and eight-variant jitter 0.364% IOD.  This is provisional; rerun that script
# when the sample set grows.
MIDLINE_ANCHOR_PAIRS = SYMMETRIC_PAIRS + NOSE_WING_PAIRS

# Calibration-only rejected candidate, retained so its indices also have one
# source of truth.  These points are not part of MIDLINE_ANCHOR_PAIRS.
NOSE_BRIDGE_POINTS = (168, 6, 197, 195, 4, 1, 5, 19, 94, 2)
