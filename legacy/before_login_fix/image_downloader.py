"""Download profile images into a username-organized cache."""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path

from image_matcher.errors import CandidateSourceError


def download_image(url: str, folder: Path, username: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", username).strip("._") or "profile"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; ImageMatcher/1.0)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            content_type = response.headers.get_content_type()
            if not content_type.startswith("image/"):
                raise CandidateSourceError(f"The profile image URL returned {content_type}, not an image.")
            data = response.read(20 * 1024 * 1024 + 1)
    except Exception as exc:
        raise CandidateSourceError(str(exc)) from exc
    if not data or len(data) > 20 * 1024 * 1024:
        raise CandidateSourceError("The downloaded image is empty or exceeds 20 MB.")
    suffix = ".jpg"
    if content_type == "image/png": suffix = ".png"
    elif content_type == "image/webp": suffix = ".webp"
    elif content_type == "image/gif": suffix = ".gif"
    path = folder / f"{safe}{suffix}"
    if path.exists():
        path = folder / f"{safe}_{abs(hash(url)) & 0xffffffff:08x}{suffix}"
    path.write_bytes(data)
    return path
