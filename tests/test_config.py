import pytest

from image_matcher.config import MatchingConfig
from image_matcher.errors import ConfigurationError


def test_defaults_are_valid():
    MatchingConfig()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_file_size_bytes", 0),
        ("max_pixels", 0),
        ("phash_max_distance", -1),
        ("phash_max_distance", 65),
        ("alignment_min_score", 0),
        ("alignment_min_score", 1.1),
        ("orb_image_size", 10),
        ("orb_max_features", 0),
        ("orb_ratio_test", 0),
        ("orb_ratio_test", 1),
        ("orb_min_good_matches", 0),
        ("orb_min_match_ratio", -0.1),
        ("orb_min_match_ratio", 1.1),
    ],
)
def test_out_of_range_values_are_rejected(field, value):
    with pytest.raises(ConfigurationError, match=field):
        MatchingConfig(**{field: value})
