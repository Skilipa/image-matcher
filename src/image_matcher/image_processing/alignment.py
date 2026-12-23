"""Find a small, blurry crop (such as a round avatar) inside a larger picture.

One image is slid over the other at many sizes, and the best pixel correlation
is kept. Broad shading is removed first, so sharing colours or a background
gradient is not enough to score highly.

This compares pixels of the same picture. It does not recognise faces.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

_PATCH = 48
"""Side of the sliding patch in pixels; avatars hold little more detail."""
_CROP_FRACTIONS = tuple(0.92**step for step in range(14))
"""Share of the larger picture's short side that a crop may cover (34-100%)."""
_CIRCLE = 0.92
"""Compared circle relative to the patch; leaves out corners of round avatars."""
_MAX_ASPECT_RATIO = 5.0
_WORKING_SIDE = round(3 * _PATCH / _CROP_FRACTIONS[-1])
"""Short side that larger pictures are shrunk to once, before being resized to every
size. Three times the largest size needed keeps the scores practically the same."""
_MIN_DETAIL = 0.004
"""Least contrast (0-1 scale) worth comparing; below it there is only noise."""


def _circle_mask() -> np.ndarray:
    offsets = np.arange(_PATCH) - (_PATCH - 1) / 2
    distance_squared = offsets[:, None] ** 2 + offsets[None, :] ** 2
    return (distance_squared <= (_CIRCLE * _PATCH / 2) ** 2).astype(np.float32)


_MASK = _circle_mask()
_MASK_PIXELS = float(_MASK.sum())


@dataclass(frozen=True, slots=True)
class AlignmentFeatures:
    patch: np.ndarray
    """The image's central square, normalised for correlation."""
    levels: list[tuple[np.ndarray, np.ndarray]]
    """The whole image at each size, with the local contrast at each position."""


def extract_alignment_features(image: Image.Image) -> AlignmentFeatures | None:
    """Prepare an image, or return ``None`` if it is blank or extremely narrow."""
    width, height = image.size
    short_side = min(width, height)
    if max(width, height) > _MAX_ASPECT_RATIO * short_side:
        return None
    grey = np.asarray(image.convert("L"), dtype=np.float32) / 255
    if short_side > _WORKING_SIDE:
        shrink = _WORKING_SIDE / short_side
        width, height = round(width * shrink), round(height * shrink)
        short_side = min(width, height)
        grey = _resize(grey, width, height)

    left, top = (width - short_side) // 2, (height - short_side) // 2
    square = grey[top : top + short_side, left : left + short_side]
    patch = _fine_detail(_resize(square, _PATCH, _PATCH))
    patch = (patch - (patch * _MASK).sum() / _MASK_PIXELS) * _MASK
    norm = float(np.linalg.norm(patch))
    if norm < _MIN_DETAIL * np.sqrt(_MASK_PIXELS):
        return None

    levels = []
    for fraction in _CROP_FRACTIONS:
        scale = _PATCH / fraction / short_side
        level = _fine_detail(
            _resize(
                grey,
                max(_PATCH, round(width * scale)),
                max(_PATCH, round(height * scale)),
            )
        )
        levels.append((level, _local_contrast(level)))
    return AlignmentFeatures(patch / norm, levels)


def alignment_score(
    first: AlignmentFeatures | None, second: AlignmentFeatures | None
) -> float | None:
    """Return the best correlation (-1 to 1), or ``None`` if not measurable.

    Either image may be the crop. The score is not a probability.
    """
    if first is None or second is None:
        return None
    return max(
        _best_correlation(first.patch, second.levels),
        _best_correlation(second.patch, first.levels),
    )


def _best_correlation(
    patch: np.ndarray, levels: list[tuple[np.ndarray, np.ndarray]]
) -> float:
    best = -1.0
    for level, contrast in levels:
        products = cv2.matchTemplate(level, patch, cv2.TM_CCORR)
        usable = contrast > _MIN_DETAIL * np.sqrt(_MASK_PIXELS)
        if usable.any():
            best = max(best, float((products[usable] / contrast[usable]).max()))
    return min(best, 1.0)


def _local_contrast(level: np.ndarray) -> np.ndarray:
    """Return the masked norm around the mean for every patch position."""
    total = cv2.matchTemplate(level, _MASK, cv2.TM_CCORR)
    total_of_squares = cv2.matchTemplate(level * level, _MASK, cv2.TM_CCORR)
    return np.sqrt(np.maximum(total_of_squares - total**2 / _MASK_PIXELS, 0))


def _fine_detail(grey: np.ndarray) -> np.ndarray:
    return grey - cv2.GaussianBlur(grey, (0, 0), _PATCH / 12)


def _resize(grey: np.ndarray, width: int, height: int) -> np.ndarray:
    shrinking = width < grey.shape[1]
    method = cv2.INTER_AREA if shrinking else cv2.INTER_LINEAR
    return cv2.resize(grey, (width, height), interpolation=method)
