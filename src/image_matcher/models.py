"""Data models shared across the package."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class CandidateProfile:
    """One image to compare with the target."""

    candidate_id: str
    """Unique within a run."""
    label: str
    image_path: Path
    profile_url: str = ""
    """Where the picture came from, if it came from the internet."""


@dataclass(slots=True)
class CandidateBatch:
    candidates: list[CandidateProfile]
    problems: list[str] = field(default_factory=list)
    """One message per record that had to be skipped."""


class ComparisonStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    """Outcome of comparing one candidate with the target.

    The measurements are raw algorithm outputs, not percentages or
    probabilities. ``None`` means "could not be measured", never "zero".
    """

    candidate_id: str
    status: ComparisonStatus
    alignment_score: float | None = None
    """Best pixel correlation of one image inside the other, -1 to 1."""
    phash_distance: int | None = None
    """Differing hash bits, 0-64; lower is more similar."""
    orb_good_matches: int | None = None
    orb_match_ratio: float | None = None
    """Good matches divided by the smaller image's keypoint count."""
    is_potential_match: bool | None = None
    """``None`` when no decision was possible: the comparison failed, or one of the
    images is blank and no method could measure anything."""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dictionary."""
        return {**asdict(self), "status": self.status.value}


@dataclass(frozen=True, slots=True)
class ShortlistEntry:
    candidate: CandidateProfile
    result: ComparisonResult


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_dir: Path
    received: int
    skipped: int
    """Records that were unusable before any image was opened."""
    processed: int
    failed: int
    potential_matches: int
    shortlisted: list[ShortlistEntry]
    """Best candidates first."""
    cancelled: bool
