import io

import numpy as np
import pytest
from PIL import Image

from image_matcher.config import MatchingConfig
from image_matcher.errors import (
    CorruptImageError,
    ImageNotFoundError,
    ImageTooLargeError,
    UnsupportedImageError,
)
from image_matcher.image_processing.loader import load_image


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "WEBP", "BMP", "GIF"])
def test_accepted_formats_load_as_rgb(tmp_path, scene, config, image_format):
    path = tmp_path / "image.bin"
    scene.save(path, format=image_format)
    loaded = load_image(path, config)
    assert loaded.source_format == image_format
    assert loaded.pixels.mode == "RGB"
    assert loaded.pixels.size == scene.size


def test_format_comes_from_content_not_extension(tmp_path, scene, config):
    path = tmp_path / "really_a_png.jpg"
    scene.save(path, format="PNG")
    assert load_image(str(path), config).source_format == "PNG"


def test_exif_orientation_is_applied(tmp_path, config):
    # Stored with red on the left; orientation 6 means "rotate 90 clockwise",
    # which puts red at the top.
    image = Image.new("RGB", (80, 40), "blue")
    image.paste("red", (0, 0, 40, 40))
    exif = Image.Exif()
    exif[0x0112] = 6
    path = tmp_path / "rotated.png"
    image.save(path, exif=exif)

    pixels = load_image(path, config).pixels
    assert pixels.size == (40, 80)
    assert pixels.getpixel((20, 10)) == (255, 0, 0)
    assert pixels.getpixel((20, 70)) == (0, 0, 255)


def test_transparent_pixels_become_white(tmp_path, config):
    path = tmp_path / "clear.png"
    Image.new("RGBA", (10, 10), (255, 0, 0, 0)).save(path)
    assert load_image(path, config).pixels.getpixel((5, 5)) == (255, 255, 255)


def test_palette_transparency_becomes_white(tmp_path, config):
    image = Image.new("P", (10, 10), 0)
    image.putpalette([255, 0, 0, 0, 255, 0])
    path = tmp_path / "palette.png"
    image.save(path, transparency=0)
    assert load_image(path, config).pixels.getpixel((5, 5)) == (255, 255, 255)


def test_sixteen_bit_grey_is_scaled_not_clipped(tmp_path, config):
    path = tmp_path / "deep.png"
    Image.fromarray(np.full((10, 10), 0x8000, dtype=np.uint16)).save(path)
    assert load_image(path, config).pixels.getpixel((5, 5)) == (128, 128, 128)


@pytest.mark.parametrize("name", ["missing.jpg", "."])
def test_missing_path_or_directory(tmp_path, config, name):
    with pytest.raises(ImageNotFoundError):
        load_image(tmp_path / name, config)


@pytest.mark.parametrize("content", [b"just some text", b"%PDF-1.7 not an image"])
def test_non_image_content_is_unsupported(tmp_path, config, content):
    path = tmp_path / "fake.jpg"
    path.write_bytes(content)
    with pytest.raises(UnsupportedImageError):
        load_image(path, config)


def test_real_image_in_unaccepted_format_is_unsupported(tmp_path, scene, config):
    path = tmp_path / "image.tiff"
    scene.save(path)
    with pytest.raises(UnsupportedImageError):
        load_image(path, config)


def test_empty_file_is_corrupt(tmp_path, config):
    path = tmp_path / "empty.jpg"
    path.touch()
    with pytest.raises(CorruptImageError, match="empty"):
        load_image(path, config)


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "WEBP", "BMP"])
def test_truncated_file_is_corrupt(tmp_path, scene, config, image_format):
    buffer = io.BytesIO()
    scene.save(buffer, format=image_format)
    path = tmp_path / "truncated"
    path.write_bytes(buffer.getvalue()[: buffer.tell() // 2])
    with pytest.raises(CorruptImageError):
        load_image(path, config)


def test_damaged_png_data_is_corrupt(tmp_path, scene, config):
    buffer = io.BytesIO()
    scene.save(buffer, format="PNG")
    data = bytearray(buffer.getvalue())
    data[len(data) // 2] ^= 0xFF
    path = tmp_path / "bitflip.png"
    path.write_bytes(data)
    with pytest.raises(CorruptImageError):
        load_image(path, config)


def test_file_size_limit_is_inclusive(tmp_path, scene):
    path = tmp_path / "image.png"
    scene.save(path)
    size = path.stat().st_size
    load_image(path, MatchingConfig(max_file_size_bytes=size))
    with pytest.raises(ImageTooLargeError):
        load_image(path, MatchingConfig(max_file_size_bytes=size - 1))


def test_pixel_limit_is_inclusive(tmp_path):
    path = tmp_path / "image.png"
    Image.new("RGB", (100, 100)).save(path)
    load_image(path, MatchingConfig(max_pixels=10_000))
    with pytest.raises(ImageTooLargeError):
        load_image(path, MatchingConfig(max_pixels=9_999))


def test_decompression_bomb_is_rejected(tmp_path, config, monkeypatch):
    path = tmp_path / "bomb.png"
    Image.new("RGB", (100, 100)).save(path)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ImageTooLargeError):
        load_image(path, config)
