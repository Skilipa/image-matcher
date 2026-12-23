"""Download pictures into a folder, named by username or title."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

import requests

from image_matcher.errors import CandidateSourceError

_MAX_BYTES = 20 * 1024 * 1024
_SUFFIXES = {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}


class PictureServerUnreachableError(CandidateSourceError):
    """No connection could be made, so other pictures there will fail too."""


class TooManyRequestsError(CandidateSourceError):
    """The server asked to slow down. ``retry_after`` is 0 when it gave no time."""

    def __init__(self, message: str, retry_after: float = 0.0) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def retry_after_seconds(response: requests.Response) -> float:
    try:
        return max(0.0, float(response.headers.get("Retry-After", "")))
    except ValueError:  # missing, or given as a date
        return 0.0


def download_image(
    url: str,
    folder: Path,
    username: str,
    user_agent: str = "Mozilla/5.0 (compatible; ImageMatcher/1.0)",
) -> Path:
    """Download one picture. Errors name the server but never the full address,
    which contains access tokens."""
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http"):
        raise CandidateSourceError("The profile image address is not a web address.")
    try:
        with requests.get(
            url,
            headers={"User-Agent": user_agent},
            timeout=(10, 30),
            stream=True,
        ) as response:
            if response.status_code in (429, 503):
                raise TooManyRequestsError(
                    f"{parts.hostname} is too busy (HTTP {response.status_code})",
                    retry_after_seconds(response),
                )
            if response.status_code != 200:
                raise CandidateSourceError(
                    f"{parts.hostname} answered with HTTP {response.status_code}"
                )
            data = bytearray()
            for chunk in response.iter_content(64 * 1024):
                data += chunk
                if len(data) > _MAX_BYTES:
                    break
            content_type = response.headers.get("Content-Type", "")
    except (requests.ConnectionError, requests.Timeout) as exc:
        lookup_failed = "NameResolution" in str(exc) or "getaddrinfo" in str(exc)
        reason = "address lookup failed" if lookup_failed else type(exc).__name__
        raise PictureServerUnreachableError(
            f"Could not connect to {parts.hostname} ({reason})"
        ) from exc
    except requests.RequestException as exc:
        raise CandidateSourceError(
            f"{type(exc).__name__} while downloading from {parts.hostname}"
        ) from exc
    return save_image(bytes(data), content_type, folder, username)


def save_image(data: bytes, content_type: str, folder: Path, username: str) -> Path:
    kind = content_type.split(";")[0].strip().lower()
    if not kind.startswith("image/"):
        raise CandidateSourceError(f"The server sent {kind or 'nothing'}, not an image.")
    if not data or len(data) > _MAX_BYTES:
        raise CandidateSourceError("The downloaded image is empty or exceeds 20 MB.")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", username).strip("._") or "profile"
    path = folder / f"{safe}{_SUFFIXES.get(kind, '.jpg')}"
    path.write_bytes(data)
    return path
