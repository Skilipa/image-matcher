import json

import pytest
from PIL import Image

from image_matcher.config import MatchingConfig
from image_matcher.image_processing.comparison import (
    compare_candidate_file,
    compute_signature,
)
from image_matcher.models import ComparisonStatus
from synthetic import make_scene


@pytest.fixture
def compare(tmp_path, scene, config):
    """Save an image and compare it with the target scene."""
    target = compute_signature(scene, config)

    def run(image, name="candidate.png", config=config):
        path = tmp_path / name
        image.save(path)
        return compare_candidate_file("candidate", path, target, config)

    return run


def test_exact_copy(compare, scene):
    result = compare(scene)
    assert result.candidate_id == "candidate"
    assert result.status is ComparisonStatus.COMPLETED
    assert result.phash_distance == 0
    assert result.is_potential_match is True
    assert result.error is None
    json.dumps(result.to_dict())


def test_small_recompressed_copy(compare, scene):
    result = compare(scene.resize((150, 150)), "small.jpg")
    assert result.is_potential_match is True


def test_crop_is_found_by_orb_when_phash_misses_it(compare, scene, config):
    result = compare(scene.crop((60, 60, 420, 420)))
    assert result.phash_distance > config.phash_max_distance
    assert result.is_potential_match is True


def test_phash_alone_is_enough(compare, scene):
    config = MatchingConfig(orb_min_good_matches=100_000)
    assert compare(scene, config=config).is_potential_match is True


def test_unrelated_image(compare):
    result = compare(make_scene(2))
    assert result.status is ComparisonStatus.COMPLETED
    assert result.is_potential_match is False


def test_blank_candidate_gets_no_decision(compare):
    result = compare(Image.new("RGB", (200, 200), "red"))
    assert result.status is ComparisonStatus.COMPLETED
    assert result.phash_distance is None
    assert result.orb_good_matches is None
    assert result.is_potential_match is None


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (None, "ImageNotFoundError"),
        (b"", "CorruptImageError"),
        (b"not an image", "UnsupportedImageError"),
    ],
)
def test_unusable_candidate_fails_without_raising(
    tmp_path, scene, config, content, error
):
    path = tmp_path / "bad.jpg"
    if content is not None:
        path.write_bytes(content)
    target = compute_signature(scene, config)
    result = compare_candidate_file("bad", path, target, config)
    assert result.status is ComparisonStatus.FAILED
    assert result.error.startswith(error)
    assert result.is_potential_match is None
