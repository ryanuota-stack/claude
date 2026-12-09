"""Build a throwaway test setup: a fake Drive layout full of sample files, plus a config.

Every sample is a "test card" (grid, centre cross-hair, label) so you can eyeball crops.
Each one is aimed at one rule; TESTING.md lists what each should produce.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

INBOX = "1 Inbox"
PROCESSED = "2 Processed"
FOLDER = "Summer Sale/Dragon Quest to Space Colony"

GAMES = [
    {"code": "DRQ", "display_name": "Dragon Quest", "aliases": "DQ, dragonq"},
    {"code": "SPC", "display_name": "Space Colony", "aliases": "spacecol, space col"},
    {"code": "FRM", "display_name": "Farm Town", "aliases": "farmtown, ft"},
]
CAMPAIGNS = [
    {"slug": "summer-sale-2026", "display_name": "Summer Sale 2026",
     "aliases": "summer sale, summersale", "active": "Y"},
    {"slug": "holiday-2026", "display_name": "Holiday 2026", "aliases": "holiday, xmas", "active": "Y"},
]

# (relative path, kind, size, extra)  — kind: image | rgba | video | junk
SAMPLES = [
    (f"TeamA/{FOLDER}/Hero Shot INCENT.png", "image", (4000, 4000), "01 read from folder"),
    (f"TeamA/{FOLDER}/gameplay 01.mp4", "video", (1920, 1080), "02 landscape video"),
    (f"TeamA/{FOLDER}/Vertical Trailer.mp4", "video", (1080, 1920), "03 vertical video"),
    (f"TeamA/{FOLDER}/Logo Transparent.png", "rgba", (2400, 2400), "04 transparent PNG"),
    (f"TeamA/{FOLDER}/tiny icon.png", "image", (300, 300), "05 too small"),
    ("TeamB/DQ_to_SPC_summersale_non-inc_banner art.jpg", "image", (2400, 1260), "06 read from filename"),
    ("TeamB/final_v3_FINAL.jpg", "image", (2000, 2000), "07 unknown -> review"),
    ("TeamB/Holiday/FT to DQ/Pôster Ünïcode #1!.png", "image", (2160, 3840), "08 odd characters"),
    ("TeamB/Holiday/FT to DQ/" + "really long descriptive file name " * 5 + ".jpg", "image",
     (2160, 3840), "09 very long name"),
    (f"TeamC/{FOLDER}/Hero Shot INCENT.png", "image", (3000, 3000), "10 same name other team"),
    ("TeamC/layers.psd", "junk", None, "11 unsupported"),
]

COLORS = [(34, 87, 160), (160, 60, 34), (40, 130, 70), (120, 50, 140), (180, 140, 20)]


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow
        return ImageFont.load_default()


def test_card(size: tuple[int, int], label: str, color=(34, 87, 160), alpha=False) -> Image.Image:
    w, h = size
    mode = "RGBA" if alpha else "RGB"
    bg = (0, 0, 0, 0) if alpha else color
    im = Image.new(mode, size, bg)
    d = ImageDraw.Draw(im)
    if alpha:
        d.ellipse([w * 0.15, h * 0.15, w * 0.85, h * 0.85], fill=(*color, 255))
    line = (255, 255, 255, 160) if alpha else (255, 255, 255)
    for i in range(1, 10):  # 10% grid
        x, y = w * i / 10, h * i / 10
        d.line([(x, 0), (x, h)], fill=line, width=max(1, w // 400))
        d.line([(0, y), (w, y)], fill=line, width=max(1, h // 400))
    cx, cy, r = w / 2, h / 2, min(w, h) / 12
    red = (230, 30, 30, 255) if alpha else (230, 30, 30)
    d.line([(cx - r, cy), (cx + r, cy)], fill=red, width=max(3, w // 150))
    d.line([(cx, cy - r), (cx, cy + r)], fill=red, width=max(3, w // 150))
    d.rectangle([0, 0, w - 1, h - 1], outline=(255, 220, 0), width=max(4, w // 100))  # edge = was it cropped?
    f = _font(max(14, min(w, h) // 18))
    d.text((w * 0.05, h * 0.05), f"{label}\n{w}x{h}", fill=(255, 255, 255), font=f)
    return im


def make_video(path: Path, size: tuple[int, int], seconds: int = 4) -> None:
    w, h = size
    vf = (f"drawbox=x=iw/2-4:y=0:w=8:h=ih:color=red@0.9:t=fill,"
          f"drawbox=x=0:y=ih/2-4:w=iw:h=8:color=red@0.9:t=fill,"
          f"drawbox=x=0:y=0:w=iw:h=ih:color=yellow:t=12")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=30:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )


def build(dest: Path, with_video: bool = True) -> Path:
    """Create dest/Creatives/{1 Inbox,2 Processed}, samples and dest/config.yaml."""
    dest = dest.expanduser().resolve()
    root = dest / "Creatives"
    inbox = root / INBOX
    if root.exists():
        raise FileExistsError(f"{root} already exists. Delete it (or pick another folder) first.")
    have_ffmpeg = with_video and shutil.which("ffmpeg") is not None
    for i, (rel, kind, size, label) in enumerate(SAMPLES):
        p = inbox / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        color = COLORS[i % len(COLORS)]
        if kind == "junk":
            p.write_bytes(b"not an image we can process")
        elif kind == "video":
            if have_ffmpeg:
                make_video(p, size)
        else:
            im = test_card(size, label, color, alpha=(kind == "rgba"))
            im.save(p, "JPEG" if p.suffix.lower() == ".jpg" else "PNG")

    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    cfg = yaml.safe_load(example.read_text()) if example.exists() else {}
    cfg["sources"] = [{"path": str(inbox), "output": str(root / PROCESSED)}]
    cfg["catalog_path"] = str(root / "Creative Asset Master.xlsx")
    cfg["state_dir"] = str(dest / ".state")
    cfg["games"] = GAMES
    cfg["campaigns"] = CAMPAIGNS
    cfg.setdefault("compression", {}).setdefault("video", {})["encoder_preset"] = "veryfast"
    (dest / "config.yaml").write_text(
        "# Sandbox config made by `creative-pipeline sandbox`. Safe to edit and re-run.\n"
        + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True, width=120)
    )
    return dest


def step2(dest: Path) -> list[str]:
    """Simulate what happens later: a team re-sends a file, and someone uploads a copy."""
    dest = dest.expanduser().resolve()
    inbox = dest / "Creatives" / INBOX
    hero = inbox / "TeamA" / FOLDER / "Hero Shot INCENT.png"
    if not hero.exists():
        raise FileNotFoundError("Run the sandbox first (step 1).")
    test_card((4000, 4000), "01 UPDATED version", (200, 40, 120)).save(hero, "PNG")
    copy = inbox / "TeamB" / "banner copy.jpg"
    shutil.copy(inbox / "TeamB" / "DQ_to_SPC_summersale_non-inc_banner art.jpg", copy)
    return [str(hero.relative_to(inbox)), str(copy.relative_to(inbox))]
