"""Combine all measurements into one result per candidate."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from imagehash import ImageHash
from PIL import Image

from image_matcher.config import MatchingConfig
from image_matcher.errors import ImageLoadError
from image_matcher.image_processing.alignment import (
    AlignmentFeatures,
    alignment_score,
    extract_alignment_features,
)
from image_matcher.image_processing.hashing import compute_phash, phash_distance
from image_matcher.image_processing.loader import load_image
from image_matcher.image_processing.orb_matching import (
    OrbFeatures,
    extract_orb_features,
    match_orb_features,
)
from image_matcher.models import ComparisonResult, ComparisonStatus


@dataclass(frozen=True, slots=True)
class ImageSignature:
    """Everything needed to compare an image, so the target is analysed once."""

    phash: ImageHash | None
    orb: OrbFeatures | None
    alignment: AlignmentFeatures | None

    @property
    def is_blank(self) -> bool:
        """Whether there is nothing to compare."""
        return self.phash is None and self.orb is None and self.alignment is None


def compute_signature(image: Image.Image, config: MatchingConfig) -> ImageSignature:
    grey = image.convert("L")  # every method works on grey, so convert only once
    return ImageSignature(
        phash=compute_phash(grey),
        orb=extract_orb_features(grey, config),
        alignment=extract_alignment_features(grey),
    )


def compare_signatures(
    candidate_id: str,
    target: ImageSignature,
    candidate: ImageSignature,
    config: MatchingConfig,
) -> ComparisonResult:
    """Measure every method; any one passing makes a potential match."""
    distance = phash_distance(target.phash, candidate.phash)
    orb = match_orb_features(target.orb, candidate.orb, config)

    alignment = alignment_score(target.alignment, candidate.alignment)

    if distance is None and orb is None and alignment is None:
        is_match = None
    else:
        phash_matches = distance is not None and distance <= config.phash_max_distance
        orb_matches = (
            orb is not None
            and orb.good_matches >= config.orb_min_good_matches
            and orb.match_ratio >= config.orb_min_match_ratio
        )
        aligned = alignment is not None and alignment >= config.alignment_min_score
        is_match = phash_matches or orb_matches or aligned

    return ComparisonResult(
        candidate_id=candidate_id,
        status=ComparisonStatus.COMPLETED,
        alignment_score=alignment,
        phash_distance=distance,
        orb_good_matches=None if orb is None else orb.good_matches,
        orb_match_ratio=None if orb is None else orb.match_ratio,
        is_potential_match=is_match,
    )


def compare_candidate_file(
    candidate_id: str,
    path: Path | str,
    target: ImageSignature,
    config: MatchingConfig,
) -> ComparisonResult:
    """Compare a candidate file; an unusable image gives a FAILED result."""
    try:
        image = load_image(path, config).pixels
    except ImageLoadError as exc:
        return ComparisonResult(
            candidate_id=candidate_id,
            status=ComparisonStatus.FAILED,
            error=f"{type(exc).__name__}: {exc}",
        )
    return compare_signatures(
        candidate_id, target, compute_signature(image, config), config
    )
