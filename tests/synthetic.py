"""Deterministic, procedurally drawn images for tests.

Generated images keep real people's photographs out of the repository. They are
simpler than photographs, so results on them do not predict real-world accuracy.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def make_scene(seed: int, size: tuple[int, int] = (480, 480)) -> Image.Image:
    """Draw a textured background with shapes; each seed gives a new scene."""
    rng = np.random.default_rng(seed)
    coarse = rng.integers(0, 256, (6, 6, 3), dtype=np.uint8)
    image = Image.fromarray(coarse).resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(image)
    width, height = size
    for _ in range(40):
        x, y = int(rng.integers(0, width)), int(rng.integers(0, height))
        w, h = (int(v) for v in rng.integers(15, 110, 2))
        colour = tuple(int(v) for v in rng.integers(0, 256, 3))
        box = (x, y, x + w, y + h)
        kind = rng.integers(0, 3)
        if kind == 0:
            draw.ellipse(box, fill=colour)
        elif kind == 1:
            draw.rectangle(box, fill=colour)
        else:
            draw.line(box, fill=colour, width=int(rng.integers(2, 9)))
    return image.filter(ImageFilter.GaussianBlur(0.8))


def make_avatar(image: Image.Image, size: int = 52) -> Image.Image:
    """Imitate a small screenshot of a round avatar: centre crop, dark corners."""
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    square = image.crop((left, top, left + side, top + side))
    small = square.resize((size, size), Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(0.6))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    return Image.composite(small, Image.new("RGB", (size, size), (10, 15, 20)), mask)
