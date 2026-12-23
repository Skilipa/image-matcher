import pytest
from PIL import Image

from image_matcher.image_processing.alignment import (
    alignment_score,
    extract_alignment_features,
)
from synthetic import make_avatar, make_scene


def score(first, second):
    return alignment_score(
        extract_alignment_features(first), extract_alignment_features(second)
    )


def test_identical_images_score_one(scene):
    result = score(scene, scene.copy())
    assert result == pytest.approx(1, abs=1e-3)
    assert type(result) is float


@pytest.mark.parametrize("seed", range(5))
def test_tiny_avatar_beats_other_pictures(seed, config):
    original = make_scene(seed, (450, 800))
    avatar = make_avatar(original)
    correct = score(avatar, original)
    wrong = [score(avatar, make_scene(s, (450, 800))) for s in range(100, 120)]
    assert correct >= config.alignment_min_score
    assert correct > max(wrong)


def test_off_centre_crop_is_found(scene, config):
    crop = make_avatar(scene.crop((150, 20, 400, 270)))
    assert score(crop, scene) >= config.alignment_min_score


def test_order_does_not_matter(scene):
    avatar = make_avatar(scene)
    assert score(avatar, scene) == score(scene, avatar)


def test_shared_gradient_alone_does_not_match(config):
    """Two pictures with the same strong shading but different content."""
    gradient = Image.linear_gradient("L").resize((480, 480)).convert("RGB")
    first = Image.blend(make_scene(1), gradient, 0.6)
    second = Image.blend(make_scene(2), gradient, 0.6)
    assert score(make_avatar(first), second) < config.alignment_min_score


@pytest.mark.parametrize("size", [(200, 200), (1, 1)])
def test_blank_image_is_not_measurable(scene, size):
    blank = Image.new("RGB", size, "red")
    assert extract_alignment_features(blank) is None
    assert score(scene, blank) is None


@pytest.mark.parametrize("size", [(3000, 1), (1, 3000), (40, 1000)])
def test_extreme_shapes_are_not_measurable(scene, size):
    assert extract_alignment_features(scene.resize(size)) is None


def test_large_picture_scores_like_a_smaller_copy():
    large = make_scene(3, (1800, 2400))
    small = large.resize((480, 640))
    avatar = make_avatar(large)
    assert score(avatar, large) == pytest.approx(score(avatar, small), abs=0.02)
    assert score(avatar, large) > 0.9
