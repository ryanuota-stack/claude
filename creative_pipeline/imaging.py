"""Image resize (crop/pad math) and size-targeted compression, using Pillow."""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageCms, ImageColor, ImageOps
from PIL.PngImagePlugin import PngInfo

from .config import Preset

EPS = 1e-6


class UnsupportedMedia(Exception):
    pass


@dataclass
class Geometry:
    resized: tuple[int, int]  # size after scaling, before crop/pad
    box: tuple[int, int, int, int] | None  # crop box within resized image (cover)
    offset: tuple[int, int] | None  # paste offset on canvas (contain)
    out: tuple[int, int]
    scale: float


def scale_factor(src_w: int, src_h: int, tw: int, th: int, fit: str) -> float:
    sx, sy = tw / src_w, th / src_h
    return max(sx, sy) if fit == "cover" else min(sx, sy)


def is_upscale(src_w: int, src_h: int, tw: int, th: int, fit: str) -> bool:
    return scale_factor(src_w, src_h, tw, th, fit) > 1 + EPS


def plan_geometry(
    src_w: int, src_h: int, tw: int, th: int, fit: str, focal: tuple[float, float] = (0.5, 0.5)
) -> Geometry:
    """Work out how to get from a source size to an exact target size.

    cover: scale so the image fills the target, then crop around the focal point
    (0-1 coordinates, default centre). contain: scale so the whole image fits, then pad.
    """
    scale = scale_factor(src_w, src_h, tw, th, fit)
    fx = min(max(float(focal[0]), 0.0), 1.0)
    fy = min(max(float(focal[1]), 0.0), 1.0)
    if fit == "cover":
        rw = max(tw, round(src_w * scale))
        rh = max(th, round(src_h * scale))
        left = round(fx * rw - tw / 2)
        top = round(fy * rh - th / 2)
        left = min(max(left, 0), rw - tw)
        top = min(max(top, 0), rh - th)
        return Geometry((rw, rh), (left, top, left + tw, top + th), None, (tw, th), scale)
    rw = min(tw, max(1, round(src_w * scale)))
    rh = min(th, max(1, round(src_h * scale)))
    return Geometry((rw, rh), None, ((tw - rw) // 2, (th - rh) // 2), (tw, th), scale)


_ORIENT_SWAP = {5, 6, 7, 8}


def probe_image(path: Path) -> tuple[int, int]:
    """Displayed (post-EXIF-rotation) size, without decoding pixels. Raises UnsupportedMedia."""
    try:
        with Image.open(path) as im:
            if getattr(im, "is_animated", False) and getattr(im, "n_frames", 1) > 1:
                raise UnsupportedMedia("animated image")
            w, h = im.size
            try:
                orient = im.getexif().get(274, 1)
            except Exception:
                orient = 1
            return (h, w) if orient in _ORIENT_SWAP else (w, h)
    except UnsupportedMedia:
        raise
    except Exception as e:  # corrupt / not really an image
        raise UnsupportedMedia(f"unreadable image: {e}") from e


def _has_alpha(im: Image.Image) -> bool:
    if im.mode in ("RGBA", "LA", "PA"):
        return im.getchannel("A").getextrema()[0] < 255
    if im.mode == "P" and "transparency" in im.info:
        return True
    return False


def load_image(path: Path) -> Image.Image:
    """Open, apply EXIF rotation, convert to sRGB RGB/RGBA. Never writes to path."""
    with Image.open(path) as im:
        im.load()
        im = ImageOps.exif_transpose(im)
    icc = im.info.get("icc_profile")
    alpha = _has_alpha(im)
    if icc:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            dst = ImageCms.createProfile("sRGB")
            if im.mode not in ("RGB", "RGBA", "CMYK", "L"):
                im = im.convert("RGBA" if alpha else "RGB")
            out_mode = "RGBA" if im.mode == "RGBA" else "RGB"
            im = ImageCms.profileToProfile(im, src, dst, outputMode=out_mode)
        except Exception:
            pass  # bad/unsupported profile: fall back to plain conversion
    target_mode = "RGBA" if alpha else "RGB"
    if im.mode != target_mode:
        im = im.convert(target_mode)
    im.info.pop("icc_profile", None)
    im.info.pop("exif", None)
    return im


def _pad_rgba(preset: Preset) -> tuple[int, int, int, int]:
    if preset.pad_color:
        c = ImageColor.getrgb(preset.pad_color)
        return c if len(c) == 4 else (*c, 255)
    if preset.format in ("png", "webp"):
        return (0, 0, 0, 0)
    return (255, 255, 255, 255)


def render(im: Image.Image, preset: Preset, focal: tuple[float, float] = (0.5, 0.5)) -> Image.Image:
    """Resize/crop/pad to the preset size and convert to a mode the format can store."""
    if preset.resizes:
        g = plan_geometry(im.width, im.height, preset.width, preset.height, preset.fit, focal)
        work = im.resize(g.resized, Image.Resampling.LANCZOS)
        if g.box:
            work = work.crop(g.box)
        else:
            canvas = Image.new("RGBA", g.out, _pad_rgba(preset))
            layer = work.convert("RGBA")
            canvas.paste(layer, g.offset, layer)
            work = canvas
    else:
        work = im.copy()
    if preset.format == "jpg" or (work.mode == "RGBA" and not _has_alpha(work)):
        if work.mode == "RGBA":
            bg = Image.new("RGBA", work.size, _pad_rgba(preset)[:3] + (255,))
            bg.alpha_composite(work)
            work = bg
        work = work.convert("RGB")
    return work


@dataclass
class Encoded:
    data: bytes
    quality: str
    over_limit: bool

    @property
    def size(self) -> int:
        return len(self.data)


def _encode(im: Image.Image, fmt: str, quality: int | None, comment: str) -> bytes:
    buf = io.BytesIO()
    if fmt == "jpg":
        im.save(buf, "JPEG", quality=quality, optimize=True, progressive=True,
                comment=comment.encode("utf-8")[:60000])
    elif fmt == "webp":
        im.save(buf, "WEBP", quality=quality, method=6)
    elif fmt == "png":
        info = PngInfo()
        if comment:
            info.add_text("Comment", comment)
        im.save(buf, "PNG", optimize=True, pnginfo=info)
    else:
        raise ValueError(fmt)
    return buf.getvalue()


def quality_steps(start: int, step: int, floor: int) -> list[int]:
    qs = list(range(start, floor - 1, -abs(step))) or [start]
    if qs[-1] != floor and floor < start:
        qs.append(floor)
    return qs


def compress(
    im: Image.Image,
    fmt: str,
    max_bytes: int | None,
    jpeg_quality: tuple[int, int, int] = (85, 5, 60),
    comment: str = "",
) -> Encoded:
    """Encode, stepping quality down until under max_bytes; keep the floor result if never under."""
    if fmt in ("jpg", "webp"):
        steps = quality_steps(*jpeg_quality)
        data = b""
        for q in steps:
            data = _encode(im, fmt, q, comment)
            if max_bytes is None or len(data) <= max_bytes:
                return Encoded(data, str(q), False)
        return Encoded(data, str(steps[-1]), True)
    # PNG: lossless first, then palette-quantise if still too big.
    data = _encode(im, "png", None, comment)
    if max_bytes is None or len(data) <= max_bytes:
        return Encoded(data, "lossless", False)
    method = Image.Quantize.FASTOCTREE if im.mode == "RGBA" else Image.Quantize.MEDIANCUT
    q = im.quantize(colors=256, method=method, dither=Image.Dither.FLOYDSTEINBERG)
    qdata = _encode(q, "png", None, comment)
    if len(qdata) < len(data):
        data = qdata
        label = "quantized-256"
    else:
        label = "lossless"
    return Encoded(data, label, len(data) > max_bytes)
