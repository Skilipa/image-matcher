"""Build decoy images whose colours and layout imitate one original picture.

Run from the project root:  python tools/make_decoys.py ORIGINAL

Three sets are written to sample_data/private/candidates, easiest first:
  plain_*  the portrait unchanged
  tint_*   the portrait recoloured to the original's overall colours
  story_*  the portrait shaded row by row like the original and placed in the
           original's own background and layout
Only colours and backgrounds change; faces are not altered.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import cv2
import numpy as np

FACES = Path("sample_data/private/faces_raw")
OUTPUT = Path("sample_data/private/candidates")
# Where the photo sits inside the original, as fractions of width and height.
PANEL = (0.1915, 0.2130, 0.8085, 0.8285)


def to_lab(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)


def to_bgr(lab: np.ndarray) -> np.ndarray:
    bgr = cv2.cvtColor(lab.astype(np.float32), cv2.COLOR_LAB2BGR)
    return (np.clip(bgr, 0, 1) * 255).round().astype(np.uint8)


def match_colours(image: np.ndarray, reference: np.ndarray, axis) -> np.ndarray:
    """Give ``image`` the colour mean and spread of ``reference`` along ``axis``."""
    source, goal = to_lab(image), to_lab(reference)

    def stats(lab):
        mean = lab.mean(axis=axis, keepdims=True)
        spread = lab.std(axis=axis, keepdims=True)
        if axis == 1:  # smooth the per-row values so no stripes appear
            mean, spread = (
                cv2.GaussianBlur(v[:, 0], (1, 0), sigmaX=0.1, sigmaY=len(lab) / 20)[
                    :, None
                ]
                for v in (mean, spread)
            )
        return mean, spread

    source_mean, source_spread = stats(source)
    goal_mean, goal_spread = stats(goal)
    gain = np.clip(goal_spread / (source_spread + 1e-3), 0, 2)
    return to_bgr((source - source_mean) * gain + goal_mean)


def cover(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """Scale and centre-crop ``image`` to fill ``width`` x ``height``."""
    scale = max(width / image.shape[1], height / image.shape[0])
    size = (round(image.shape[1] * scale) + 1, round(image.shape[0] * scale) + 1)
    image = cv2.resize(image, size, interpolation=cv2.INTER_CUBIC)
    x, y = (image.shape[1] - width) // 2, (image.shape[0] - height) // 2
    return image[y : y + height, x : x + width]


def main() -> None:
    parser = argparse.ArgumentParser(description="Build colour-matched decoys.")
    parser.add_argument("original", type=Path)
    original = cv2.imread(str(parser.parse_args().original))
    if original is None:
        parser.error("the original could not be read")

    height, width = original.shape[:2]
    left, top = round(PANEL[0] * width), round(PANEL[1] * height)
    right, bottom = round(PANEL[2] * width), round(PANEL[3] * height)
    panel = original[top:bottom, left:right]
    # The background is a vertical gradient, so one clean column rebuilds it.
    background = np.repeat(original[:, 10:11], width, axis=1)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    faces = sorted(FACES.glob("*.jpg"))
    for path in faces:
        face = cv2.imread(str(path))
        shutil.copyfile(path, OUTPUT / f"plain_{path.name}")
        tinted = match_colours(face, panel, axis=(0, 1))
        cv2.imwrite(str(OUTPUT / f"tint_{path.name}"), tinted)

        story = background.copy()
        fitted = cover(face, right - left, bottom - top)
        story[top:bottom, left:right] = match_colours(fitted, panel, axis=1)
        cv2.imwrite(str(OUTPUT / f"story_{path.name}"), story)
    print(f"Wrote {3 * len(faces)} decoys to {OUTPUT}")


if __name__ == "__main__":
    main()
