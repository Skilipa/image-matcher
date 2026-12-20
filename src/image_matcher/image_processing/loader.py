"""The single loading path used for both target and candidate images."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from image_matcher.config import MatchingConfig
from image_matcher.errors import CorruptImageError
from image_matcher.image_processing.validator import (
    ACCEPTED_FORMATS,
    read_image_bytes,
    verify_image_bytes,
)


@dataclass(frozen=True, slots=True)
class LoadedImage:
    """An upright RGB image and the format it was stored in."""

    pixels: Image.Image
    source_format: str


def load_image(path: Path | str, config: MatchingConfig) -> LoadedImage:
    """Load an image file, raising an ``ImageLoadError`` subclass on failure."""
    path = Path(path)
    data = read_image_bytes(path, config.max_file_size_bytes)
    return decode_image(data, str(path), config)


def decode_image(data: bytes, source: str, config: MatchingConfig) -> LoadedImage:
    """Validate and decode image bytes. ``source`` is only used in messages."""
    source_format = verify_image_bytes(data, source, config.max_pixels)
    # verify() leaves the image unusable, so it has to be opened again.
    try:
        with Image.open(io.BytesIO(data), formats=ACCEPTED_FORMATS) as image:
            image.load()
            pixels = _to_rgb(ImageOps.exif_transpose(image))
    except Exception as exc:
        # Pillow's decoders raise many unrelated types on malformed input.
        raise CorruptImageError(f"{source} could not be decoded: {exc}") from exc
    return LoadedImage(pixels=pixels, source_format=source_format)


def _to_rgb(image: Image.Image) -> Image.Image:
    if image.mode.startswith("I;16"):
        # Pillow clips 16-bit greys to white instead of scaling them.
        scaled = (np.asarray(image) >> 8).astype(np.uint8)
        return Image.fromarray(scaled).convert("RGB")
    if image.has_transparency_data:
        # A plain convert() would expose whatever colour is stored behind
        # transparent pixels, so flatten onto white instead.
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, "white")
        return Image.alpha_composite(background, rgba).convert("RGB")
    return image.convert("RGB")
