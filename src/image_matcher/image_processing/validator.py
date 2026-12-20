"""Checks applied to image files before their pixels are used."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from image_matcher.errors import (
    CorruptImageError,
    ImageLoadError,
    ImageNotFoundError,
    ImageTooLargeError,
    UnsupportedImageError,
)

# Restricting the formats also keeps Pillow's rarely used parsers away from
# untrusted files.
ACCEPTED_FORMATS = ("JPEG", "PNG", "WEBP", "BMP", "GIF")


def read_image_bytes(path: Path, max_bytes: int) -> bytes:
    """Read a file, refusing anything that is missing, empty or too large."""
    if not path.is_file():
        raise ImageNotFoundError(f"Image file not found: {path}")
    try:
        with path.open("rb") as file:
            # One extra byte reveals an oversized file without reading it all.
            data = file.read(max_bytes + 1)
    except OSError as exc:
        raise ImageLoadError(f"Could not read {path}: {exc}") from exc
    if len(data) > max_bytes:
        raise ImageTooLargeError(f"{path} is larger than {max_bytes} bytes")
    if not data:
        raise CorruptImageError(f"{path} is empty")
    return data


def verify_image_bytes(data: bytes, source: str, max_pixels: int) -> str:
    """Check format, dimensions and integrity; return the detected format.

    The format comes from the content, never from a file extension. Some damage,
    such as a truncated JPEG, only shows up when the pixels are decoded.
    """
    try:
        with Image.open(io.BytesIO(data), formats=ACCEPTED_FORMATS) as image:
            detected_format = image.format
            width, height = image.size
            if width * height > max_pixels:
                raise ImageTooLargeError(
                    f"{source} is {width}x{height}, over the {max_pixels} pixel limit"
                )
            image.verify()
    except ImageLoadError:
        raise
    except UnidentifiedImageError as exc:
        raise UnsupportedImageError(
            f"{source} is not a readable {', '.join(ACCEPTED_FORMATS)} image"
        ) from exc
    except Image.DecompressionBombError as exc:
        raise ImageTooLargeError(f"{source}: {exc}") from exc
    except Exception as exc:
        # Pillow's parsers raise many unrelated types on malformed input.
        raise CorruptImageError(f"{source} is damaged: {exc}") from exc
    return detected_format
