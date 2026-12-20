"""Read candidate records from a local folder or a CSV manifest."""

from __future__ import annotations

import csv
from pathlib import Path

from image_matcher.errors import CandidateSourceError
from image_matcher.models import CandidateBatch, CandidateProfile

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"})
REQUIRED_COLUMNS = ("username", "image_path")


def load_candidates(source: Path | str) -> CandidateBatch:
    """Load candidates from a folder (searched recursively) or a .csv file."""
    source = Path(source)
    if source.is_dir():
        return _from_folder(source)
    if source.is_file() and source.suffix.lower() == ".csv":
        return _from_csv(source)
    raise CandidateSourceError(f"Not a folder or .csv file: {source}")


def _from_folder(folder: Path) -> CandidateBatch:
    paths = sorted(
        path
        for path in folder.rglob("*")
        if path.suffix.lower() in IMAGE_SUFFIXES and path.is_file()
    )
    return CandidateBatch(
        [
            CandidateProfile(path.relative_to(folder).as_posix(), path.stem, path)
            for path in paths
        ]
    )


def _from_csv(manifest: Path) -> CandidateBatch:
    """Read ``username,image_path`` rows; relative paths start at the CSV's folder."""
    batch = CandidateBatch([])
    seen: set[str] = set()
    try:
        # utf-8-sig also accepts the byte-order mark that Excel adds.
        with manifest.open(newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)
            missing = set(REQUIRED_COLUMNS) - set(reader.fieldnames or ())
            if missing:
                raise CandidateSourceError(
                    f"{manifest} has no column named {', '.join(sorted(missing))}"
                )
            for row in reader:
                username = (row["username"] or "").strip()
                image_path = (row["image_path"] or "").strip()
                where = f"{manifest.name} line {reader.line_num}"
                if not username or not image_path:
                    batch.problems.append(f"{where}: username or image_path is empty")
                elif username in seen:
                    batch.problems.append(f"{where}: duplicate username {username!r}")
                else:
                    seen.add(username)
                    path = manifest.parent / image_path
                    batch.candidates.append(CandidateProfile(username, username, path))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise CandidateSourceError(f"Could not read {manifest}: {exc}") from exc
    return batch
