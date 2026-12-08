import pytest
from PIL import Image

from creative_pipeline.config import Preset
from creative_pipeline.imaging import (compress, is_upscale, load_image, plan_geometry,
                                       quality_steps, render)

from .conftest import make_image


def test_cover_crop_centre():
    g = plan_geometry(2160, 3840, 1080, 1080, "cover")
    assert g.resized == (1080, 1920)
    assert g.box == (0, 420, 1080, 1500)
    assert g.out == (1080, 1080)


def test_cover_crop_focal_clamped():
    g = plan_geometry(2160, 3840, 1080, 1080, "cover", focal=(0.5, 0.0))
    assert g.box == (0, 0, 1080, 1080)
    g = plan_geometry(2160, 3840, 1080, 1080, "cover", focal=(0.5, 1.0))
    assert g.box == (0, 840, 1080, 1920)


def test_contain_pad():
    g = plan_geometry(2000, 1000, 1000, 1000, "contain")
    assert g.resized == (1000, 500)
    assert g.offset == (0, 250)


def test_upscale_detection():
    assert is_upscale(800, 800, 1080, 1080, "cover")
    assert not is_upscale(1080, 1080, 1080, 1080, "cover")
    assert is_upscale(1080, 500, 1080, 1080, "cover")


def test_quality_steps():
    assert quality_steps(85, 5, 60) == [85, 80, 75, 70, 65, 60]
    assert quality_steps(85, 10, 60) == [85, 75, 65, 60]


def test_render_exact_size_and_transparency(tmp_path):
    src = make_image(tmp_path / "a.png", (3000, 2000), mode="RGBA")
    im = load_image(src)
    assert im.mode == "RGBA"
    jpg = render(im, Preset("x", "jpg", 1080, 1920, "cover"))
    assert jpg.size == (1080, 1920) and jpg.mode == "RGB"
    png = render(im, Preset("y", "png", 1000, 1000, "contain"))
    assert png.size == (1000, 1000) and png.mode == "RGBA"
    assert png.getpixel((500, 5))[3] == 0  # padded area is transparent


def test_compress_loop_steps_down(tmp_path):
    im = load_image(make_image(tmp_path / "n.jpg", (1080, 1080), noise=True))
    big = compress(im, "jpg", None)
    assert big.quality == "85"
    target = int(big.size * 0.7)
    r = compress(im, "jpg", target)
    assert int(r.quality) < 85 and (r.size <= target or r.over_limit)
    r = compress(im, "jpg", 1000)  # impossible
    assert r.over_limit and r.quality == "60"
