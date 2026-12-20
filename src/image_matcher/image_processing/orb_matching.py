"""ORB local-feature matching, for images that were cropped, rotated or resized.

ORB matches visual texture, not identity: it is not expected to recognise a
different photograph of the same person.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from image_matcher.config import MatchingConfig

# ORB ignores a 31 px border on every side, so anything narrower than this cannot
# have features. Very thin images also make OpenCV raise an error.
_MIN_SIDE_PX = 63
# Fewer matches than this always fit some transform, so they prove nothing.
_MIN_MATCHES_FOR_GEOMETRY = 4
_MAX_REPROJECTION_ERROR_PX = 5.0


@dataclass(frozen=True, slots=True)
class OrbFeatures:
    points: np.ndarray
    """Keypoint coordinates, shape (n, 2)."""
    descriptors: np.ndarray
    """Binary descriptors, shape (n, 32)."""


@dataclass(frozen=True, slots=True)
class OrbMatch:
    good_matches: int
    """Feature pairs that agree on one shift, rotation and scale."""
    match_ratio: float
    """``good_matches`` divided by the smaller keypoint count."""


def extract_orb_features(
    image: Image.Image, config: MatchingConfig
) -> OrbFeatures | None:
    """Detect ORB features, or return ``None`` if the image has none."""
    # A common size matters: ORB finds little in avatar-sized images, and its
    # scale pyramid cannot bridge a large difference in resolution.
    scale = config.orb_image_size / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    if min(size) < _MIN_SIDE_PX:
        return None
    grey = np.asarray(image.convert("L").resize(size, Image.Resampling.LANCZOS))

    orb = cv2.ORB_create(nfeatures=config.orb_max_features)
    keypoints, descriptors = orb.detectAndCompute(grey, None)
    if descriptors is None or len(descriptors) == 0:
        return None
    points = np.array([keypoint.pt for keypoint in keypoints], dtype=np.float32)
    return OrbFeatures(points=points, descriptors=descriptors)


def match_orb_features(
    first: OrbFeatures | None, second: OrbFeatures | None, config: MatchingConfig
) -> OrbMatch | None:
    """Count consistent matches, or return ``None`` if either image has no features."""
    if first is None or second is None:
        return None
    forward = _ratio_test_matches(first, second, config.orb_ratio_test)
    backward = _ratio_test_matches(second, first, config.orb_ratio_test)
    mutual = [(a, b) for a, b in forward.items() if backward.get(b) == a]

    good_matches = _count_consistent(first, second, mutual)
    smaller_count = min(len(first.points), len(second.points))
    return OrbMatch(good_matches, good_matches / smaller_count)


def _ratio_test_matches(
    query: OrbFeatures, train: OrbFeatures, max_ratio: float
) -> dict[int, int]:
    """Map query to train features whose best match clearly beats the second best."""
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    matches = {}
    for neighbours in matcher.knnMatch(query.descriptors, train.descriptors, k=2):
        if len(neighbours) < 2:
            continue
        best, second_best = neighbours
        if best.distance < max_ratio * second_best.distance:
            matches[best.queryIdx] = best.trainIdx
    return matches


def _count_consistent(
    first: OrbFeatures, second: OrbFeatures, pairs: list[tuple[int, int]]
) -> int:
    """Count pairs explained by a single shift, rotation and uniform scale."""
    if len(pairs) < _MIN_MATCHES_FOR_GEOMETRY:
        return 0
    first_indices, second_indices = zip(*pairs)
    transform, inliers = cv2.estimateAffinePartial2D(
        first.points[list(first_indices)],
        second.points[list(second_indices)],
        method=cv2.RANSAC,
        ransacReprojThreshold=_MAX_REPROJECTION_ERROR_PX,
    )
    if transform is None or inliers is None:
        return 0
    return int(np.count_nonzero(inliers))
