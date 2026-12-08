import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from PIL import Image

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")


def make_image(path: Path, size=(2160, 3840), mode="RGB", color=(200, 30, 30), noise=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if noise:
        im = Image.effect_noise(size, 80).convert(mode)
    else:
        im = Image.new(mode, size, color if mode == "RGB" else (*color, 128))
    fmt = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[path.suffix.lower()]
    im.save(path, fmt)
    return path


def make_video(path: Path, size=(1280, 720), seconds=1, audio=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc=size={size[0]}x{size[1]}:rate=24:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", str(path)]
    subprocess.run(cmd, check=True)
    return path


BASE_CONFIG = {
    "presets": [
        {"id": "sq-1080", "width": 1080, "height": 1080, "fit": "cover", "format": "jpg", "max_kb": 300},
        {"id": "story-1080x1920", "width": 1080, "height": 1920, "fit": "cover", "format": "jpg", "max_kb": 500},
        {"id": "vid-sq-480", "width": 480, "height": 480, "fit": "cover", "format": "mp4", "max_mb": 5},
    ],
    "preset_groups": {"default": ["sq-1080", "story-1080x1920", "vid-sq-480"]},
    "compression": {"video": {"encoder_preset": "ultrafast"}},
    "metadata": {
        "folder_rules": [r"(?:^|/)(?P<source_game>[^/_]+?)[ _-]+to[ _-]+(?P<target_game>[^/_]+?)/"],
        "filename_rules": [r"^(?P<source_game>[A-Za-z0-9]+)[ _-]+to[ _-]+(?P<target_game>[A-Za-z0-9]+)"],
    },
    "games": [
        {"code": "DRQ", "display_name": "Dragon Quest", "aliases": "DQ, dragonq"},
        {"code": "SPC", "display_name": "Space Colony", "aliases": "spacecol"},
    ],
    "campaigns": [
        {"slug": "summer-sale-2026", "display_name": "Summer Sale 2026", "aliases": "summer sale, summersale"},
    ],
}


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "Drive" / "Creatives"
    inbox = root / "Inbox"
    inbox.mkdir(parents=True)
    cfg = dict(BASE_CONFIG)
    cfg["sources"] = [{"path": str(inbox)}]
    cfg["catalog_path"] = str(root / "Creative Asset Master.xlsx")
    cfg["state_dir"] = str(tmp_path / "state")
    cfg_path = tmp_path / "config.yaml"

    def write(**overrides):
        c = {**cfg, **overrides}
        cfg_path.write_text(yaml.safe_dump(c, sort_keys=False))
        return cfg_path

    write()
    return {"root": root, "inbox": inbox, "out": root / "Inbox — Processed",
            "catalog": root / "Creative Asset Master.xlsx", "config": cfg_path, "write": write,
            "tmp": tmp_path}
