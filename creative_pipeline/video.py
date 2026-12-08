"""Video resize + size-targeted compression via ffmpeg/ffprobe."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Preset
from .imaging import UnsupportedMedia, plan_geometry


class FFmpegMissing(RuntimeError):
    pass


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise FFmpegMissing(f"'{tool}' not found. On a Mac: brew install ffmpeg")


@dataclass
class VideoInfo:
    width: int  # as displayed (rotation applied)
    height: int
    duration: float
    has_audio: bool


def probe_video(path: Path) -> VideoInfo:
    require_ffmpeg()
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise UnsupportedMedia(f"unreadable video: {proc.stderr.strip()[:200]}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    if not v:
        raise UnsupportedMedia("no video stream")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if not rot and v.get("tags", {}).get("rotate"):
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return VideoInfo(w, h, dur, has_audio)


def _even(n: int) -> int:
    return max(2, n - (n % 2))


def output_size(info: VideoInfo, preset: Preset) -> tuple[int, int]:
    if preset.resizes:
        return preset.width, preset.height
    return _even(info.width), _even(info.height)


def build_filter(info: VideoInfo, preset: Preset, focal: tuple[float, float]) -> str:
    if not preset.resizes:
        w, h = output_size(info, preset)
        return f"scale={w}:{h}:flags=lanczos,setsar=1"
    g = plan_geometry(info.width, info.height, preset.width, preset.height, preset.fit, focal)
    rw, rh = g.resized
    if g.box:
        x, y = g.box[0], g.box[1]
        return f"scale={rw}:{rh}:flags=lanczos,crop={preset.width}:{preset.height}:{x}:{y},setsar=1"
    color = preset.pad_color or "white"
    x, y = g.offset
    return f"scale={rw}:{rh}:flags=lanczos,pad={preset.width}:{preset.height}:{x}:{y}:color={color},setsar=1"


@dataclass
class VideoResult:
    path: Path
    size: int
    quality: str
    over_limit: bool


def _run(src: Path, dst: Path, vf: str, crf: int, info: VideoInfo, enc_preset: str,
         audio_bitrate: str, comment: str) -> None:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-map", "0:v:0", "-vf", vf, "-c:v", "libx264", "-preset", enc_preset, "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-map_metadata", "-1",
           "-metadata", f"comment={comment}"]
    if info.has_audio:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", audio_bitrate]
    else:
        cmd += ["-an"]
    cmd.append(str(dst))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.strip()[-500:]}")


def transcode(
    src: Path,
    dst: Path,
    info: VideoInfo,
    preset: Preset,
    focal: tuple[float, float] = (0.5, 0.5),
    crf_range: tuple[int, int] = (23, 30),
    enc_preset: str = "medium",
    audio_bitrate: str = "128k",
    comment: str = "",
    max_attempts: int = 4,
) -> VideoResult:
    """Encode H.264; if over max size, raise CRF (lower quality) toward the floor and retry.

    Each +6 CRF roughly halves the size, which we use to jump straight to a likely value.
    """
    require_ffmpeg()
    vf = build_filter(info, preset, focal)
    start, floor = crf_range
    crf = start
    attempts = 0
    while True:
        attempts += 1
        _run(src, dst, vf, crf, info, enc_preset, audio_bitrate, comment)
        size = dst.stat().st_size
        if preset.max_bytes is None or size <= preset.max_bytes:
            return VideoResult(dst, size, f"crf{crf}", False)
        if crf >= floor or attempts >= max_attempts:
            return VideoResult(dst, size, f"crf{crf}", True)
        jump = math.ceil(6 * math.log2(size / preset.max_bytes)) + 1
        crf = min(floor, crf + max(2, jump))
