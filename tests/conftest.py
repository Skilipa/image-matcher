import pytest
from PIL import Image

from image_matcher.config import MatchingConfig
from synthetic import make_scene


@pytest.fixture
def config() -> MatchingConfig:
    return MatchingConfig()


@pytest.fixture
def scene() -> Image.Image:
    return make_scene(1)
