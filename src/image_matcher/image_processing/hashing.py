"""Perceptual hashing (pHash), for identical or near-identical images."""

from __future__ import annotations

import imagehash
import numpy as np
from PIL import Image

# phash() reduces the image to this size (hash_size 8 x highfreq_factor 4).
_REDUCED_SIZE = (32, 32)
_MIN_CONTRAST = 2.0


def compute_phash(image: Image.Image) -> imagehash.ImageHash | None:
    """Return a 64-bit perceptual hash, or ``None`` for a featureless image.

    Blank images all hash alike whatever their colour, so a hash would make any
    two of them look like a perfect match.
    """
    reduced = image.convert("L").resize(_REDUCED_SIZE, Image.Resampling.LANCZOS)
    if np.asarray(reduced).std() < _MIN_CONTRAST:
        return None
    return imagehash.phash(reduced)


def phash_distance(
    first: imagehash.ImageHash | None, second: imagehash.ImageHash | None
) -> int | None:
    """Return the Hamming distance (0-64), or ``None`` if either hash is missing."""
    if first is None or second is None:
        return None
    return int(first - second)
