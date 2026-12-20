"""Measure pHash and ORB on labelled synthetic pairs.

Run from the project root:  python tests/evaluate_thresholds.py

The output shows how well the default thresholds separate these synthetic
images. It is not an accuracy figure for real photographs.
"""

from __future__ import annotations

import argparse
import io
import sys
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image, ImageDraw, ImageEnhance

from image_matcher.config import MatchingConfig
from image_matcher.image_processing.comparison import (
    compare_signatures,
    compute_signature,
)
from synthetic import make_scene

SCENE_COUNT = 40


def crop(image, fraction):
    margin_x = round(image.width * (1 - fraction) / 2)
    margin_y = round(image.height * (1 - fraction) / 2)
    return image.crop(
        (margin_x, margin_y, image.width - margin_x, image.height - margin_y)
    )


def recompress(image, quality):
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return Image.open(buffer).convert("RGB")


def framed(image):
    """Add the same thick border and corner badge to any image."""
    image = image.copy()
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, image.width - 1, image.height - 1), outline="gold", width=30)
    draw.rectangle((340, 380, 440, 440), fill="black")
    draw.text((350, 385), "SALE", fill="white", font_size=36)
    return image


def circular(image):
    """Show the image through a circle on white, like a screenshot of an avatar."""
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, *image.size), fill=255)
    return Image.composite(image, Image.new("RGB", image.size, "white"), mask)


POSITIVES = {
    "exact copy": lambda image: image.copy(),
    "resized to 150px": lambda image: image.resize((150, 150)),
    "JPEG quality 30": lambda image: recompress(image, 30),
    "brightness +30%": lambda image: ImageEnhance.Brightness(image).enhance(1.3),
    "cropped to 80%": lambda image: crop(image, 0.8),
    "cropped to 60%": lambda image: crop(image, 0.6),
    "60% crop at 150px": lambda image: crop(image, 0.6).resize((150, 150)),
    "rotated 15 degrees": lambda image: image.rotate(15),
    "circular crop": circular,
}
NEGATIVES = {
    "unrelated": lambda image: image,
    "both circular": circular,
    "same frame and badge": framed,
}


def report(label, results):
    distances = [result.phash_distance for result in results]
    matches = [result.orb_good_matches for result in results]
    ratios = [result.orb_match_ratio for result in results]
    flagged = sum(result.is_potential_match for result in results)
    print(
        f"{label:<22}{len(results):>6}"
        f"{f'{min(distances)}-{max(distances)}':>9}"
        f"{f'{min(matches)}-{max(matches)}':>10}"
        f"{f'{min(ratios):.3f}-{max(ratios):.3f}':>13}"
        f"{flagged:>9}"
    )


def main():
    parser = argparse.ArgumentParser(description="Evaluate the default thresholds.")
    parser.add_argument("--first-seed", type=int, default=0)
    first_seed = parser.parse_args().first_seed

    config = MatchingConfig()
    scenes = [make_scene(first_seed + i) for i in range(SCENE_COUNT)]

    def signatures(transform):
        return [compute_signature(transform(scene), config) for scene in scenes]

    print(
        f"{'':<22}{'pairs':>6}{'pHash':>9}{'ORB good':>10}{'ORB ratio':>13}"
        f"{'flagged':>9}"
    )
    print("Should match")
    targets = signatures(lambda scene: scene)
    for label, transform in POSITIVES.items():
        pairs = zip(targets, signatures(transform))
        report(label, [compare_signatures("", a, b, config) for a, b in pairs])
    print("Should not match")
    for label, transform in NEGATIVES.items():
        pairs = combinations(signatures(transform), 2)
        report(label, [compare_signatures("", a, b, config) for a, b in pairs])


if __name__ == "__main__":
    main()
