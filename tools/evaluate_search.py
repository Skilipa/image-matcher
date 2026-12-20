"""Measure how often the right picture reaches the shortlist.

Run from the project root, after make_decoys.py:  python tools/evaluate_search.py

Avatars are simulated from the "story" decoys, which all share one background
and layout, so the wrong pictures are as misleading as possible.
"""

from __future__ import annotations

import argparse
import io
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from image_matcher.config import MatchingConfig
from image_matcher.engine import rank_results
from image_matcher.image_processing.comparison import (
    compare_signatures,
    compute_signature,
)
from image_matcher.image_processing.loader import load_image

CANDIDATES = Path("sample_data/private/candidates")
DARK = (10, 15, 20)


def avatar(image, size=52, zoom=1.0, shift=0.0, margin=0.0, tilt=0, mirror=False, warm=False):
    """Imitate a screenshot of a round avatar; ``margin`` is extra dark border."""
    side = min(image.size) * zoom
    x = (image.width - side) / 2
    y = (image.height - side) / 2 + shift * image.height
    square = image.crop((round(x), round(y), round(x + side), round(y + side)))
    if mirror:
        square = ImageOps.mirror(square)
    if tilt:
        square = square.rotate(tilt, Image.Resampling.BICUBIC)
    if warm:
        red, green, blue = square.split()
        square = Image.merge(
            "RGB", (red.point(lambda v: min(255, v * 1.4)), green, blue.point(lambda v: v * 0.7))
        )
    small = square.resize((size, size), Image.Resampling.BOX)
    small = small.filter(ImageFilter.GaussianBlur(0.6))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    border = round(size * margin)
    result = Image.new("RGB", (size + 2 * border,) * 2, DARK)
    result.paste(small, (border, border), mask)
    buffer = io.BytesIO()
    result.save(buffer, "JPEG", quality=70)
    return Image.open(buffer).convert("RGB")


CONDITIONS = {
    "normal, like yours": {},
    "very blurry (26 px)": {"size": 26},
    "extreme blur (16 px)": {"size": 16},
    "loose screenshot 8%": {"margin": 0.08},
    "loose screenshot 20%": {"margin": 0.20},
    "zoomed in, off centre": {"zoom": 0.55, "shift": -0.06},
    "warm colour filter": {"warm": True},
    "tilted 8 degrees": {"tilt": 8},
    "mirrored": {"mirror": True},
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate shortlist quality.")
    parser.add_argument("--targets", type=int, default=25)
    count = parser.parse_args().targets

    config = MatchingConfig()
    paths = sorted(CANDIDATES.glob("story_*.jpg")) + sorted(CANDIDATES.glob("plain_*.jpg"))
    images = {path.stem: load_image(path, config).pixels for path in paths}
    signatures = {name: compute_signature(image, config) for name, image in images.items()}

    # The portrait set repeats some photos; a repeat is not a wrong answer.
    thumbs = {
        name[6:]: np.asarray(image.convert("L").resize((32, 32)), dtype=float).ravel()
        for name, image in images.items()
        if name.startswith("plain_")
    }

    def is_wrong(name: str, person: str) -> bool:
        return np.corrcoef(thumbs[name[6:]], thumbs[person])[0, 1] < 0.9

    people = random.Random(1).sample(sorted(thumbs), count)
    print(f"{len(images)} candidates, {count} avatars per row")
    print(f"{'':<24}{'first':>7}{'top 5%':>8}{'top 10%':>9}{'worst rank':>12}")
    for label, options in CONDITIONS.items():
        ranks = []
        for person in people:
            target = compute_signature(avatar(images[f"story_{person}"], **options), config)
            pool = [n for n in images if n == f"story_{person}" or is_wrong(n, person)]
            ranked = rank_results(
                [compare_signatures(n, target, signatures[n], config) for n in pool]
            )
            names = [result.candidate_id for result in ranked]
            ranks.append(names.index(f"story_{person}") + 1)
        five, ten = len(images) * 0.05, len(images) * 0.10
        print(
            f"{label:<24}{ranks.count(1):>7}{sum(r <= five for r in ranks):>8}"
            f"{sum(r <= ten for r in ranks):>9}{max(ranks):>12}",
            flush=True,
        )


if __name__ == "__main__":
    main()
