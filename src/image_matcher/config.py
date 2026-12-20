"""Typed, validated configuration."""

from __future__ import annotations

from dataclasses import dataclass

from image_matcher.errors import ConfigurationError

PHASH_BITS = 64
"""Length of the perceptual hash, and so the largest possible distance."""


@dataclass(frozen=True, slots=True)
class MatchingConfig:
    """Settings for loading and comparing images.

    The matching thresholds are provisional: they have only been checked against
    synthetic images (see tests/evaluate_thresholds.py), not real photographs.
    """

    # Loading limits
    max_file_size_bytes: int = 20 * 1024 * 1024
    max_pixels: int = 50_000_000

    # A pHash distance at or below this counts as a potential match.
    phash_max_distance: int = 10

    # An alignment score (-1 to 1) at or above this counts as a potential match.
    alignment_min_score: float = 0.72

    # ORB: images are scaled to this longest side before features are detected.
    orb_image_size: int = 512
    orb_max_features: int = 1000
    # Lowe's ratio test: lower is stricter.
    orb_ratio_test: float = 0.75
    # Both of these must be met for ORB to count as a potential match.
    orb_min_good_matches: int = 12
    orb_min_match_ratio: float = 0.05

    def __post_init__(self) -> None:
        for name in (
            "max_file_size_bytes",
            "max_pixels",
            "orb_max_features",
            "orb_min_good_matches",
        ):
            if getattr(self, name) < 1:
                raise ConfigurationError(f"{name} must be at least 1")
        if self.orb_image_size < 64:
            raise ConfigurationError("orb_image_size must be at least 64")
        if not 0 <= self.phash_max_distance <= PHASH_BITS:
            raise ConfigurationError(
                f"phash_max_distance must be between 0 and {PHASH_BITS}"
            )
        if not 0 < self.alignment_min_score <= 1:
            raise ConfigurationError("alignment_min_score must be above 0, at most 1")
        if not 0 < self.orb_ratio_test < 1:
            raise ConfigurationError("orb_ratio_test must be between 0 and 1")
        if not 0 <= self.orb_min_match_ratio <= 1:
            raise ConfigurationError("orb_min_match_ratio must be between 0 and 1")
