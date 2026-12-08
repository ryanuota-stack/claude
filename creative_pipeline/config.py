"""Load and validate config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

IMAGE_FORMATS = {"jpg", "png", "webp"}
VIDEO_FORMATS = {"mp4"}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm"}

DEFAULT_NAME_TEMPLATE = (
    "{source_game}_{target_game}_{campaign}_{incentive}_{descriptor}_{width}x{height}_v{version}"
)
DEFAULT_PATH_TEMPLATE = "{campaign}/{source_game}_{target_game}/{preset_id}"
PROCESSED_SUFFIX = " — Processed"


class ConfigError(ValueError):
    pass


@dataclass
class Preset:
    id: str
    format: str
    width: int | None = None  # None = keep source size (compress/rename only)
    height: int | None = None
    fit: str = "cover"  # cover = fill & crop | contain = fit & pad
    max_bytes: int | None = None
    allow_upscale: bool = False
    pad_color: str | None = None  # default white (jpg/mp4) or transparent (png/webp)

    @property
    def media(self) -> str:
        return "video" if self.format in VIDEO_FORMATS else "image"

    @property
    def resizes(self) -> bool:
        return self.width is not None and self.height is not None

    @property
    def ext(self) -> str:
        return self.format

    def limit_label(self) -> str:
        if not self.max_bytes:
            return ""
        if self.media == "video":
            return f"{self.max_bytes / 1_000_000:g} MB"
        return f"{self.max_bytes / 1000:g} KB"


@dataclass
class Source:
    path: Path
    output: Path

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class Rule:
    pattern: str
    applies_to: str  # "path" (relative folder path) or "filename" (stem)


@dataclass
class Config:
    sources: list[Source]
    catalog_path: Path
    state_dir: Path
    presets: dict[str, Preset]
    preset_groups: dict[str, list[str]]
    name_template: str = DEFAULT_NAME_TEMPLATE
    path_template: str = DEFAULT_PATH_TEMPLATE
    max_name_length: int = 150
    required_fields: tuple[str, ...] = ("source_game", "target_game", "campaign")
    allow_unknown_games: bool = False
    allow_unknown_campaigns: bool = False
    team_from_folder: bool = True
    rules: list[Rule] = field(default_factory=list)
    incentive_keywords: dict[str, list[str]] = field(default_factory=dict)
    jpeg_quality: tuple[int, int, int] = (85, 5, 60)  # start, step, floor
    video_crf: tuple[int, int] = (23, 30)  # start, floor (higher crf = lower quality)
    video_encoder_preset: str = "medium"
    audio_bitrate: str = "128k"
    seed_games: list[dict[str, str]] = field(default_factory=list)
    seed_campaigns: list[dict[str, str]] = field(default_factory=list)
    config_path: Path | None = None

    def group_presets(self, group: str) -> list[Preset]:
        if group not in self.preset_groups:
            raise ConfigError(f"Unknown preset group '{group}'")
        return [self.presets[p] for p in self.preset_groups[group]]


def _expand(p: str | os.PathLike, base: Path) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser(str(p))))
    if not path.is_absolute():
        path = base / path
    return path.resolve()


def _parse_size(raw: dict[str, Any], pid: str) -> int | None:
    if raw.get("max_mb") is not None:
        return int(float(raw["max_mb"]) * 1_000_000)
    if raw.get("max_kb") is not None:
        return int(float(raw["max_kb"]) * 1000)
    return None


def _parse_preset(raw: dict[str, Any]) -> Preset:
    pid = str(raw.get("id", "")).strip()
    if not pid or "_" in pid:
        raise ConfigError(f"Preset id must be non-empty and contain no '_': {pid!r}")
    fmt = str(raw.get("format", "")).lower().replace("jpeg", "jpg")
    if fmt not in IMAGE_FORMATS | VIDEO_FORMATS:
        raise ConfigError(f"Preset {pid}: unsupported format {fmt!r}")
    width, height = raw.get("width"), raw.get("height")
    if (width is None) != (height is None):
        raise ConfigError(f"Preset {pid}: give both width and height, or neither")
    fit = raw.get("fit", "cover")
    if fit not in ("cover", "contain"):
        raise ConfigError(f"Preset {pid}: fit must be cover or contain")
    if fmt == "mp4" and width is not None and (int(width) % 2 or int(height) % 2):
        raise ConfigError(f"Preset {pid}: video width/height must be even numbers")
    return Preset(
        id=pid,
        format=fmt,
        width=int(width) if width is not None else None,
        height=int(height) if height is not None else None,
        fit=fit,
        max_bytes=_parse_size(raw, pid),
        allow_upscale=bool(raw.get("allow_upscale", False)),
        pad_color=raw.get("pad_color"),
    )


def default_output_for(src: Path) -> Path:
    return src.parent / f"{src.name}{PROCESSED_SUFFIX}"


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def load_config(path: str | os.PathLike) -> Config:
    cfg_path = Path(path).expanduser().resolve()
    if not cfg_path.exists():
        raise ConfigError(f"Config not found: {cfg_path}")
    raw = yaml.safe_load(cfg_path.read_text()) or {}
    base = cfg_path.parent

    sources = []
    for s in raw.get("sources") or []:
        if isinstance(s, str):
            s = {"path": s}
        sp = _expand(s["path"], base)
        out = _expand(s["output"], base) if s.get("output") else default_output_for(sp)
        if _is_within(out, sp) or _is_within(sp, out):
            raise ConfigError(
                f"Output folder {out} must not be inside the source folder {sp} (or vice versa)"
            )
        sources.append(Source(path=sp, output=out))
    if not sources:
        raise ConfigError("Config needs at least one entry under 'sources'")

    if not raw.get("catalog_path"):
        raise ConfigError("Config needs 'catalog_path' (where the master spreadsheet lives)")
    catalog_path = _expand(raw["catalog_path"], base)
    for s in sources:
        if _is_within(catalog_path, s.path):
            raise ConfigError("catalog_path must not be inside a source folder")

    presets: dict[str, Preset] = {}
    for p in raw.get("presets") or []:
        preset = _parse_preset(p)
        if preset.id in presets:
            raise ConfigError(f"Duplicate preset id {preset.id}")
        presets[preset.id] = preset
    if not presets:
        raise ConfigError("Config needs at least one preset")
    groups = {k: list(v) for k, v in (raw.get("preset_groups") or {}).items()}
    if "default" not in groups:
        groups["default"] = list(presets)
    for g, ids in groups.items():
        for pid in ids:
            if pid not in presets:
                raise ConfigError(f"Preset group {g} references unknown preset {pid}")

    naming = raw.get("naming") or {}
    meta = raw.get("metadata") or {}
    rules = [Rule(r, "path") for r in meta.get("folder_rules") or []]
    rules += [Rule(r, "filename") for r in meta.get("filename_rules") or []]
    comp = raw.get("compression") or {}
    jpg = comp.get("jpeg") or {}
    vid = comp.get("video") or {}

    cfg = Config(
        sources=sources,
        catalog_path=catalog_path,
        state_dir=_expand(raw.get("state_dir", "~/.creative-pipeline"), base),
        presets=presets,
        preset_groups=groups,
        name_template=naming.get("template", DEFAULT_NAME_TEMPLATE),
        path_template=raw.get("output_path_template", DEFAULT_PATH_TEMPLATE),
        max_name_length=int(naming.get("max_length", 150)),
        required_fields=tuple(meta.get("required", ("source_game", "target_game", "campaign"))),
        allow_unknown_games=bool(meta.get("allow_unknown_games", False)),
        allow_unknown_campaigns=bool(meta.get("allow_unknown_campaigns", False)),
        team_from_folder=bool(meta.get("team_from_folder", True)),
        rules=rules,
        incentive_keywords=meta.get(
            "incentive_keywords",
            {
                "inc": ["inc", "incent", "incentivized", "incentivised"],
                "noninc": ["noninc", "non-inc", "nonincent", "non-incent", "non-incentivized"],
            },
        ),
        jpeg_quality=(int(jpg.get("start", 85)), int(jpg.get("step", 5)), int(jpg.get("floor", 60))),
        video_crf=(int(vid.get("start_crf", 23)), int(vid.get("floor_crf", 30))),
        video_encoder_preset=str(vid.get("encoder_preset", "medium")),
        audio_bitrate=str(vid.get("audio_bitrate", "128k")),
        seed_games=list(raw.get("games") or []),
        seed_campaigns=list(raw.get("campaigns") or []),
        config_path=cfg_path,
    )
    for tok in ("{descriptor}", "{version}"):
        if tok not in cfg.name_template:
            raise ConfigError(f"naming.template must include {tok}")
    return cfg
