"""Audit a finished run: does every catalog row match the real files and the rules?"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from .catalog import Catalog
from .config import Config
from .naming import name_regex
from .pipeline import md5sum


@dataclass
class CheckReport:
    checked: int = 0
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def _dims(path: Path, fmt: str) -> tuple[int, int]:
    if fmt == "mp4":
        from .video import probe_video
        info = probe_video(path)
        return info.width, info.height
    with Image.open(path) as im:
        return im.size


def run_checks(cfg: Config) -> CheckReport:
    rep = CheckReport()
    catalog = Catalog(cfg.catalog_path)
    rx = name_regex(cfg.name_template)
    roots = {s.name: s.path for s in cfg.sources}
    outs = {s.output.name: s.output for s in cfg.sources}

    def resolve(table, folder: str, name: str) -> Path | None:
        head, _, rest = str(folder).partition("/")
        base = table.get(head)
        return (base / rest / name) if base else None

    names: dict[str, str] = {}
    originals_checked: set[str] = set()
    for r in catalog.master:
        rep.checked += 1
        aid, name = r["asset_id"], str(r["new_filename"])
        tag = f"{aid} {name}"

        if name in names:
            rep.failures.append(f"{tag}: duplicate file name (also {names[name]})")
        names[name] = aid
        if not rx.match(name):
            rep.failures.append(f"{tag}: name doesn't match the naming convention")
        if len(name) > cfg.max_name_length:
            rep.failures.append(f"{tag}: name is {len(name)} chars (max {cfg.max_name_length})")
        if not name.endswith(f"_v{int(r['version']):02d}.{r['format']}"):
            rep.failures.append(f"{tag}: version/extension in name doesn't match catalog")
        if not name.startswith(f"{r['source_game']}_{r['target_game']}_{r['campaign']}_"):
            rep.failures.append(f"{tag}: name doesn't start with its games + campaign")

        out = resolve(outs, r["new_path"], name)
        if not out or not out.exists():
            rep.failures.append(f"{tag}: output file not found at {r['new_path']}")
        else:
            try:
                w, h = _dims(out, str(r["format"]))
                if f"{w}x{h}" != str(r["dimensions"]):
                    rep.failures.append(f"{tag}: is {w}x{h}, catalog says {r['dimensions']}")
                if f"_{w}x{h}_" not in name:
                    rep.failures.append(f"{tag}: real size {w}x{h} not in file name")
            except Exception as e:
                rep.failures.append(f"{tag}: can't open output ({e})")
            preset = cfg.presets.get(str(r["preset_id"]))
            size = out.stat().st_size
            if preset and preset.max_bytes and size > preset.max_bytes and "over_size_limit" not in str(r["flags"]):
                rep.failures.append(f"{tag}: {size / 1000:.0f} KB is over {preset.limit_label()} but not flagged")
            if preset and preset.resizes and f"{preset.width}x{preset.height}" != str(r["dimensions"]):
                rep.failures.append(f"{tag}: preset {preset.id} is {preset.width}x{preset.height}, "
                                    f"output is {r['dimensions']}")
        if "over_size_limit" in str(r["flags"]):
            rep.warnings.append(f"{tag}: over size limit ({r['file_size_kb']} KB) — needs override")
        if r.get("missing_sizes") and r["status"] == "active":
            key = f"{r['original_path']}/{r['original_filename']}"
            if key not in originals_checked:
                rep.warnings.append(f"{key}: missing sizes {r['missing_sizes']}")

        key = f"{r['original_path']}/{r['original_filename']}"
        if r["status"] == "active" and key not in originals_checked:
            originals_checked.add(key)
            src = resolve(roots, r["original_path"], str(r["original_filename"]))
            if not src or not src.exists():
                rep.warnings.append(f"{key}: original no longer there (moved or deleted?)")
            elif md5sum(src) != str(r["original_checksum"]):
                rep.warnings.append(f"{key}: original has changed since it was processed "
                                    f"(next run will ask what to do)")

    sources_active: dict[str, set] = {}
    for r in catalog.master:
        if r["status"] == "active":
            sources_active.setdefault(r["source_id"], set()).add(int(r["version"]))
    for sid, versions in sources_active.items():
        if len(versions) > 1:
            rep.failures.append(f"{sid}: more than one active version {sorted(versions)}")
    return rep
