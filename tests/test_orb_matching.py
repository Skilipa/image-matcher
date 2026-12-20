import pytest
from PIL import Image

from image_matcher.config import MatchingConfig
from image_matcher.image_processing.orb_matching import (
    extract_orb_features,
    match_orb_features,
)
from synthetic import make_scene


def match(first, second, config):
    return match_orb_features(
        extract_orb_features(first, config), extract_orb_features(second, config), config
    )


def passes(result, config):
    return (
        result.good_matches >= config.orb_min_good_matches
        and result.match_ratio >= config.orb_min_match_ratio
    )


def test_identical_images_match_almost_completely(scene, config):
    result = match(scene, scene.copy(), config)
    assert result.match_ratio > 0.95
    assert type(result.good_matches) is int
    assert type(result.match_ratio) is float


@pytest.mark.parametrize("seed", range(3))
def test_transformed_copies_pass(seed, config):
    scene = make_scene(seed)
    variants = {
        "resized": scene.resize((150, 150)),
        "cropped": scene.crop((60, 60, 420, 420)),
        "rotated": scene.rotate(15),
        "quarter turn": scene.rotate(90),
    }
    for name, variant in variants.items():
        assert passes(match(scene, variant, config), config), name


@pytest.mark.parametrize("seed", range(2, 8))
def test_different_scenes_do_not_pass(scene, seed, config):
    assert not passes(match(scene, make_scene(seed), config), config)


def test_blank_image_has_no_features(scene, config):
    blank = Image.new("RGB", (200, 200), "red")
    assert extract_orb_features(blank, config) is None
    assert match(scene, blank, config) is None
    assert match(blank, scene, config) is None


@pytest.mark.parametrize("size", [(1, 1), (3000, 1), (1, 3000), (40, 1000)])
def test_extreme_shapes_do_not_crash(scene, size, config):
    result = match(scene, scene.resize(size), config)
    assert result is None or not passes(result, config)


def test_feature_limit_is_respected(scene):
    features = extract_orb_features(scene, MatchingConfig(orb_max_features=50))
    assert 0 < len(features.descriptors) <= 50
    assert len(features.points) == len(features.descriptors)


def test_matching_is_repeatable(scene, config):
    cropped = scene.crop((60, 60, 420, 420))
    assert match(scene, cropped, config) == match(scene, cropped, config)
