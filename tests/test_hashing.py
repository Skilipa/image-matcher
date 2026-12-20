import io

import pytest
from PIL import Image, ImageEnhance

from image_matcher.image_processing.hashing import compute_phash, phash_distance
from synthetic import make_scene


def distance(first, second):
    return phash_distance(compute_phash(first), compute_phash(second))


def recompress(image, quality):
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return Image.open(buffer)


def test_identical_images_have_zero_distance(scene):
    result = distance(scene, scene.copy())
    assert result == 0
    assert type(result) is int  # a NumPy integer would not serialise to JSON


@pytest.mark.parametrize("seed", range(5))
def test_near_duplicates_are_within_threshold(seed, config):
    scene = make_scene(seed)
    variants = {
        "resized": scene.resize((150, 150)),
        "recompressed": recompress(scene, 40),
        "brighter": ImageEnhance.Brightness(scene).enhance(1.2),
    }
    for name, variant in variants.items():
        assert distance(scene, variant) <= config.phash_max_distance, name


def test_different_scenes_exceed_threshold(config):
    hashes = [compute_phash(make_scene(seed)) for seed in range(20)]
    distances = [
        phash_distance(a, b) for i, a in enumerate(hashes) for b in hashes[i + 1 :]
    ]
    assert min(distances) > config.phash_max_distance


def test_distance_is_symmetric(scene):
    other = make_scene(2)
    assert distance(scene, other) == distance(other, scene)


@pytest.mark.parametrize("colour", ["red", "blue", "white", "black"])
def test_blank_image_has_no_hash(colour):
    assert compute_phash(Image.new("RGB", (200, 200), colour)) is None


def test_distance_is_unknown_when_a_hash_is_missing(scene):
    blank = Image.new("RGB", (200, 200), "red")
    assert distance(scene, blank) is None
    assert distance(blank, scene) is None
    assert distance(blank, blank) is None
