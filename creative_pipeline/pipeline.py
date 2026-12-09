"""Scan → parse → review → plan → process → catalog."""
from __future__ import annotations

import csv
import hashlib
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import catalog as cat
from . import imaging, video
from .config import IMAGE_EXTS, VIDEO_EXTS, Config, Preset, Source
from .drivelinks import drive_id, link_for
from .metadata import FIELDS, Lookups, parse
from .naming import build_name, build_rel_dir, fit_descriptor, slugify, with_collision_suffix

IGNORED_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini", "Icon\r"}
DUP_ACTIONS = {"replace", "keep", "skip"}


class SourceWriteError(RuntimeError):
    """Raised if anything tries to write inside a source folder. Should never happen."""


@dataclass
class SourceFile:
    source: Source
    path: Path
    rel: str  # relative to the source folder, posix
    checksum: str = ""

    @property
    def original_path(self) -> str:
        parent = Path(self.rel).parent.as_posix()
        return self.source.name if parent == "." else f"{self.source.name}/{parent}"

    @property
    def key(self) -> str:
        return f"{self.original_path}/{self.path.name}"

    @property
    def media(self) -> str:
        return "video" if self.path.suffix.lower() in VIDEO_EXTS else "image"


@dataclass
class PlannedOutput:
    sf: SourceFile
    preset: Preset
    source_id: str
    version: int
    meta: dict[str, str]
    team: str
    metadata_source: str
    src_dims: tuple[int, int]
    out_dims: tuple[int, int]
    name: str
    rel_dir: str
    out_path: Path
    focal: tuple[float, float]
    upscaled: bool = False
    supersedes: list[str] = field(default_factory=list)  # asset_ids
    missing_sizes: list[str] = field(default_factory=list)  # presets this source can't fill
    video_info: video.VideoInfo | None = None


@dataclass
class RunResult:
    batch_id: str
    planned: list[PlannedOutput] = field(default_factory=list)
    already_done: int = 0
    review_added: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    written: list[dict] = field(default_factory=list)
    errors: int = 0
    over_limit: int = 0
    scanned: int = 0
    plan_csv: Path | None = None
    pending_file: Path | None = None


def md5sum(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:  # read-only
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def assert_writable(path: Path, cfg: Config) -> None:
    for s in cfg.sources:
        if _within(path, s.path):
            raise SourceWriteError(f"Refusing to write inside source folder: {path}")


def scan(cfg: Config, folder_filter: str | None = None) -> list[SourceFile]:
    files: list[SourceFile] = []
    for src in cfg.sources:
        if not src.path.is_dir():
            raise FileNotFoundError(f"Source folder not found: {src.path}")
        for p in sorted(src.path.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            rel = p.relative_to(src.path).as_posix()
            if any(part.startswith(".") or part.startswith("~$") for part in Path(rel).parts):
                continue
            if p.name in IGNORED_NAMES:
                continue
            if folder_filter and not (rel.startswith(folder_filter.strip("/") + "/") or rel == folder_filter):
                continue
            files.append(SourceFile(src, p, rel))
    return files


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _focal(row: dict | None) -> tuple[float, float]:
    def f(v):
        try:
            x = float(v)
            return x if 0 <= x <= 1 else 0.5
        except (TypeError, ValueError):
            return 0.5
    if not row:
        return (0.5, 0.5)
    return (f(row.get("focal_x")), f(row.get("focal_y")))


class Pipeline:
    def __init__(self, cfg: Config, log: Callable[[str], None] = print, verbose: bool = False):
        self.cfg = cfg
        self.log = log
        self.verbose = verbose

    # ------------------------------------------------------------------ setup
    def _load(self, apply: bool) -> cat.Catalog:
        catalog = cat.Catalog(self.cfg.catalog_path)
        pending = cat.load_pending(self.cfg.state_dir)
        if pending:
            if apply:
                self.log("Applying catalog rows saved from a previous run that failed to save…")
                self._apply_delta(catalog, pending)
            else:
                self.log("Note: there are unsaved catalog rows from a previous run; "
                         "they will be written on the next --apply run.")
                self._apply_delta(catalog, pending)  # in memory only, so the plan is accurate
        if not catalog.tabs["Games"] and self.cfg.seed_games:
            catalog.tabs["Games"] = [dict(r) for r in self.cfg.seed_games]
        if not catalog.tabs["Campaigns"] and self.cfg.seed_campaigns:
            catalog.tabs["Campaigns"] = [dict(r) for r in self.cfg.seed_campaigns]
        catalog.tabs["Presets"] = [
            {
                "id": p.id, "media": p.media, "format": p.format,
                "width": p.width or "source", "height": p.height or "source",
                "fit": p.fit if p.resizes else "", "max_size": p.limit_label(),
                "allow_upscale": "Y" if p.allow_upscale else "N",
                "groups": ", ".join(g for g, ids in self.cfg.preset_groups.items() if p.id in ids),
            }
            for p in self.cfg.presets.values()
        ]
        return catalog

    @staticmethod
    def _apply_delta(catalog: cat.Catalog, delta: dict) -> None:
        existing = {r["asset_id"] for r in catalog.master}
        catalog.master.extend(r for r in delta.get("master_new", []) if r["asset_id"] not in existing)
        sup = set(delta.get("superseded", []))
        for r in catalog.master:
            if r["asset_id"] in sup:
                r["status"] = "superseded"
        catalog.issues.extend(delta.get("issues_new", []))
        catalog.tabs["Run Log"].extend(delta.get("runlog_new", []))
        def rkey(r):
            return (f"{r['original_path']}/{r['original_filename']}", str(r["original_checksum"]))
        resolved = {tuple(x) for x in delta.get("review_resolved", [])}
        catalog.tabs["Review Queue"] = [r for r in catalog.review if rkey(r) not in resolved]
        have = {rkey(r) for r in catalog.review}
        catalog.review.extend(r for r in delta.get("review_new", []) if rkey(r) not in have)

    # ------------------------------------------------------------------ main
    def run(
        self,
        apply: bool = False,
        folder: str | None = None,
        campaign: str | None = None,
        team: str | None = None,
        group: str | None = None,
        limit: int | None = None,
        plan_csv: Path | None = Path("plan.csv"),
    ) -> RunResult:
        t0 = time.time()
        cfg = self.cfg
        batch_id = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        res = RunResult(batch_id)
        catalog = self._load(apply)
        lookups = Lookups.build(catalog.tabs["Games"], catalog.tabs["Campaigns"])

        by_key: dict[str, list[dict]] = {}
        by_sum: dict[str, list[dict]] = {}
        done: set[tuple[str, str]] = set()
        for r in catalog.master:
            k = f"{r['original_path']}/{r['original_filename']}"
            by_key.setdefault(k, []).append(r)
            by_sum.setdefault(str(r["original_checksum"]), []).append(r)
            done.add((k, str(r["original_checksum"])))
        review_by: dict[tuple[str, str], dict] = {
            (f"{r['original_path']}/{r['original_filename']}", str(r["original_checksum"])): r
            for r in catalog.review
        }
        logged_issues = {
            (f"{r['original_path']}/{r['original_filename']}", str(r["original_checksum"]),
             str(r.get("preset_id") or ""), r["kind"])
            for r in catalog.issues
        }
        owner_skipped = {(k, s) for (k, s, _, kind) in logged_issues if kind == "skipped_by_owner"}

        # descriptor ownership: (sg,tg,campaign,incentive,descriptor) -> source_id
        desc_owner: dict[tuple, str] = {}
        for r in catalog.master:
            dk = (r["source_game"], r["target_game"], r["campaign"], r["incentive"], r["descriptor"])
            desc_owner.setdefault(dk, r["source_id"])
        used_names = {str(r["new_filename"]) for r in catalog.master}

        next_source = catalog.next_id("S-", "source_id")
        resolved_review: list[tuple[str, str]] = []
        seen_sums_this_run: dict[str, SourceFile] = {}

        def issue(sf: SourceFile, kind: str, details: str, preset_id: str = "") -> None:
            k = (sf.key, sf.checksum, preset_id, kind)
            if k in logged_issues:
                return
            logged_issues.add(k)
            res.issues.append({
                "batch_id": batch_id, "kind": kind, "original_filename": sf.path.name,
                "original_path": sf.original_path, "original_checksum": sf.checksum,
                "preset_id": preset_id, "details": details, "logged_at": _now(),
            })

        def to_review(sf: SourceFile, reason: str, missing=(), suggestions=None, details="",
                      prefill: dict | None = None) -> None:
            if (sf.key, sf.checksum) in review_by:
                return  # already waiting
            row = {c: "" for c in cat.REVIEW_COLS}
            row.update({
                "review_id": f"R-{len(catalog.review) + len(res.review_added) + 1:05d}",
                "reason": reason, "original_filename": sf.path.name,
                "original_path": sf.original_path, "original_checksum": sf.checksum,
                "missing_fields": ", ".join(missing),
                "suggestions": "; ".join(f"{k}={v}" for k, v in (suggestions or {}).items()),
                "details": details, "first_seen": _now(),
            })
            for k, v in (prefill or {}).items():
                if k in row and v and not row[k]:
                    row[k] = v
            res.review_added.append(row)
            review_by[(sf.key, sf.checksum)] = row

        files = scan(cfg, folder)
        res.scanned = len(files)
        work_count = 0
        for sf in files:
            ext = sf.path.suffix.lower()
            if ext not in IMAGE_EXTS | VIDEO_EXTS:
                sf.checksum = ""
                issue(sf, "skipped_unsupported", f"file type {ext or '(none)'} not supported")
                continue
            try:
                sf.checksum = md5sum(sf.path)
            except OSError as e:
                issue(sf, "error", f"could not read file: {e}")
                res.errors += 1
                continue

            if (sf.key, sf.checksum) in done:
                res.already_done += 1
                continue
            if (sf.key, sf.checksum) in owner_skipped:
                continue
            if limit is not None and work_count >= limit:
                continue

            rrow = review_by.get((sf.key, sf.checksum))
            action = slugify(str(rrow.get("action") or "")) if rrow else ""

            # ---- duplicate / changed-file detection
            prior: list[dict] = []
            dup_reason = ""
            same_path = [r for r in by_key.get(sf.key, []) if str(r["original_checksum"]) != sf.checksum]
            same_sum = [r for r in by_sum.get(sf.checksum, []) if
                        f"{r['original_path']}/{r['original_filename']}" != sf.key]
            if same_path:
                prior = same_path
                dup_reason = "same file name as an already-processed file, but the content changed"
            elif same_sum:
                prior = same_sum
                first = same_sum[0]
                dup_reason = (f"identical content to already-processed "
                              f"{first['original_path']}/{first['original_filename']}")
            elif sf.checksum in seen_sums_this_run:
                other = seen_sums_this_run[sf.checksum]
                dup_reason = f"identical content to {other.key} (also new in this run)"
            seen_sums_this_run.setdefault(sf.checksum, sf)

            if dup_reason and action not in DUP_ACTIONS:
                prefill = {}
                if prior:
                    latest = max(prior, key=lambda r: int(r.get("version") or 1))
                    prefill = {f: latest.get(f, "") for f in FIELDS}
                    prefill["team"] = latest.get("team", "")
                to_review(sf, "possible_duplicate", details=dup_reason + ". Set action to "
                          "replace (new version), keep (treat as separate) or skip.", prefill=prefill)
                continue
            if action == "skip":
                issue(sf, "skipped_by_owner", "owner chose skip in Review Queue")
                resolved_review.append((sf.key, sf.checksum))
                continue

            # ---- metadata
            manual = None
            if rrow:
                manual = {f: str(rrow.get(f) or "") for f in FIELDS + ("team",)}
            replacing = action == "replace" and bool(prior)
            if replacing:
                latest = max(prior, key=lambda r: int(r.get("version") or 1))
                base = {f: str(latest.get(f) or "") for f in FIELDS + ("team",)}
                base["_source"] = str(latest.get("metadata_source") or "manual")
                for k, v in (manual or {}).items():
                    if v:
                        base[k] = v
                        base["_source"] = "manual"
                manual = base
            pr = parse(sf.rel, cfg, lookups, manual=manual, team_override=team)
            if not pr.complete:
                to_review(sf, "missing_metadata", pr.missing, pr.suggestions,
                          details="; ".join(pr.notes))
                continue
            if campaign and pr.meta.get("campaign") != slugify(campaign):
                continue
            if rrow:
                resolved_review.append((sf.key, sf.checksum))

            # ---- probe
            vinfo = None
            try:
                if sf.media == "video":
                    vinfo = video.probe_video(sf.path)
                    src_dims = (vinfo.width, vinfo.height)
                else:
                    src_dims = imaging.probe_image(sf.path)
            except imaging.UnsupportedMedia as e:
                issue(sf, "skipped_unsupported", str(e))
                continue
            except video.FFmpegMissing as e:
                issue(sf, "error", str(e))
                res.errors += 1
                continue

            grp = group or lookups.campaign_groups.get(pr.meta["campaign"]) or "default"
            try:
                presets = [p for p in cfg.group_presets(grp) if p.media == sf.media]
            except Exception as e:
                issue(sf, "error", str(e))
                res.errors += 1
                continue
            if not presets:
                issue(sf, "skipped_no_presets", f"preset group '{grp}' has no {sf.media} presets")
                continue

            # ---- identity, version, descriptor
            if replacing:
                latest = max(prior, key=lambda r: int(r.get("version") or 1))
                source_id = str(latest["source_id"])
                version = 1 + max(int(r.get("version") or 1) for r in catalog.master
                                  if r["source_id"] == source_id)
                supersedes = [r["asset_id"] for r in catalog.master
                              if r["source_id"] == source_id and r["status"] == "active"]
                meta = dict(pr.meta)  # descriptor carried over from the previous version
            else:
                source_id = f"S-{next_source:06d}"
                next_source += 1
                version = 1
                supersedes = []
                meta = dict(pr.meta)
                base_desc = meta["descriptor"]
                n = 1
                while True:
                    d = with_collision_suffix(base_desc, n)
                    dk = (meta["source_game"], meta["target_game"], meta["campaign"],
                          meta.get("incentive", ""), d)
                    if desc_owner.get(dk, source_id) == source_id:
                        desc_owner[dk] = source_id
                        meta["descriptor"] = d
                        break
                    n += 1
            focal = _focal(rrow)
            sizes = []
            for preset in presets:
                if sf.media == "video":
                    sizes.append((*video.output_size(vinfo, preset), preset.ext))
                elif preset.resizes:
                    sizes.append((preset.width, preset.height, preset.ext))
                else:
                    sizes.append((*src_dims, preset.ext))
            meta["descriptor"] = fit_descriptor(cfg.name_template, meta, sizes, version,
                                                cfg.max_name_length)

            work_count += 1
            missing: list[str] = []
            first_planned = len(res.planned)
            for preset in presets:
                if sf.media == "video":
                    out_dims = video.output_size(vinfo, preset)
                elif preset.resizes:
                    out_dims = (preset.width, preset.height)
                else:
                    out_dims = src_dims
                upscaled = False
                if preset.resizes and imaging.is_upscale(*src_dims, preset.width, preset.height, preset.fit):
                    if not preset.allow_upscale:
                        missing.append(preset.id)
                        issue(sf, "missing_size",
                              f"no {preset.id}: source {src_dims[0]}x{src_dims[1]} would need "
                              f"{imaging.scale_factor(*src_dims, preset.width, preset.height, preset.fit):.2f}x "
                              f"upscaling for {preset.width}x{preset.height} "
                              f"(set allow_upscale on the preset to allow)", preset.id)
                        continue
                    upscaled = True
                name = build_name(cfg.name_template, meta, out_dims[0], out_dims[1], version,
                                  preset.ext, cfg.max_name_length)
                if name in used_names:
                    issue(sf, "error", f"output name {name} already used", preset.id)
                    res.errors += 1
                    continue
                used_names.add(name)
                rel_dir = build_rel_dir(cfg.path_template, meta, preset.id)
                out_path = sf.source.output / rel_dir / name
                res.planned.append(PlannedOutput(
                    sf=sf, preset=preset, source_id=source_id, version=version, meta=meta,
                    team=pr.team, metadata_source=pr.metadata_source, src_dims=src_dims,
                    out_dims=out_dims, name=name, rel_dir=rel_dir, out_path=out_path, focal=focal,
                    upscaled=upscaled, supersedes=supersedes, video_info=vinfo,
                ))
            for po in res.planned[first_planned:]:
                po.missing_sizes = missing

        if plan_csv:
            res.plan_csv = self._write_plan(plan_csv, res)

        if not apply:
            self._print_summary(res, apply=False)
            return res

        # ------------------------------------------------------------------ apply
        superseded: set[str] = set()
        next_asset = catalog.next_id("A-", "asset_id")
        with tempfile.TemporaryDirectory(prefix="creative-pipeline-") as tmpdir:
            tmp = Path(tmpdir)
            image_cache: dict[Path, Any] = {}
            for i, po in enumerate(res.planned, 1):
                self.log(f"[{i}/{len(res.planned)}] {po.sf.key} → {po.name}")
                try:
                    row = self._produce(po, tmp, image_cache)
                except Exception as e:  # one bad file never stops the batch
                    res.errors += 1
                    res.issues.append({
                        "batch_id": batch_id, "kind": "error", "original_filename": po.sf.path.name,
                        "original_path": po.sf.original_path, "original_checksum": po.sf.checksum,
                        "preset_id": po.preset.id, "details": f"{type(e).__name__}: {e}",
                        "logged_at": _now(),
                    })
                    self.log(f"   ERROR: {e}")
                    continue
                finally:
                    if i == len(res.planned) or res.planned[i].sf is not po.sf:
                        image_cache.clear()
                row["asset_id"] = f"A-{next_asset:06d}"
                next_asset += 1
                row["batch_id"] = batch_id
                if "over_size_limit" in row["flags"]:
                    res.over_limit += 1
                superseded.update(po.supersedes)
                res.written.append(row)

        self._backfill_links(catalog)
        duration = round(time.time() - t0, 1)
        runlog = {
            "batch_id": batch_id, "started_at": datetime.fromtimestamp(t0).isoformat(timespec="seconds"),
            "duration_s": duration, "mode": "apply", "scanned": res.scanned,
            "new_outputs": len(res.written), "already_done": res.already_done,
            "review": len(res.review_added), "skipped": sum(1 for x in res.issues if x["kind"].startswith("skipped")),
            "errors": res.errors, "over_limit": res.over_limit,
            "missing_sizes": sum(1 for x in res.issues if x["kind"] == "missing_size"),
        }
        delta = {
            "master_new": res.written, "superseded": sorted(superseded),
            "issues_new": res.issues, "runlog_new": [runlog],
            "review_resolved": [list(x) for x in resolved_review], "review_new": res.review_added,
        }
        # Write the delta first, so it's never lost if saving the spreadsheet fails.
        pending_file = cat.write_pending(cfg.state_dir, cfg.catalog_path, delta)
        resolved_keys = set(resolved_review)
        catalog.tabs["Review Queue"] = [
            r for r in catalog.review
            if (f"{r['original_path']}/{r['original_filename']}", str(r["original_checksum"]))
            not in resolved_keys
        ]
        catalog.review.extend(res.review_added)
        catalog.master.extend(res.written)
        for r in catalog.master:
            if r["asset_id"] in superseded:
                r["status"] = "superseded"
        catalog.issues.extend(res.issues)
        catalog.tabs["Run Log"].append(runlog)
        try:
            catalog.save()
            cat.clear_pending(cfg.state_dir)
        except Exception as e:
            res.pending_file = pending_file
            self.log(f"WARNING: could not save {cfg.catalog_path} ({e}). Rows kept in "
                     f"{pending_file}; they'll be written on the next run.")
        self._print_summary(res, apply=True)
        return res

    # ------------------------------------------------------------------ helpers
    def _produce(self, po: PlannedOutput, tmp: Path, cache: dict) -> dict:
        cfg = self.cfg
        assert_writable(po.out_path, cfg)
        if po.out_path.exists():
            raise FileExistsError(f"{po.out_path} already exists; not overwriting")
        comment = f"original_filename={po.sf.path.name}; source_id={po.source_id}; checksum={po.sf.checksum}"
        work = tmp / po.name
        quality = ""
        over = False
        if po.preset.media == "video":
            vr = video.transcode(po.sf.path, work, po.video_info, po.preset, po.focal,
                                 cfg.video_crf, cfg.video_encoder_preset, cfg.audio_bitrate, comment)
            size, quality, over = vr.size, vr.quality, vr.over_limit
        else:
            if po.sf.path not in cache:
                cache[po.sf.path] = imaging.load_image(po.sf.path)
            img = imaging.render(cache[po.sf.path], po.preset, po.focal)
            enc = imaging.compress(img, po.preset.format, po.preset.max_bytes, cfg.jpeg_quality, comment)
            work.write_bytes(enc.data)
            size, quality, over = enc.size, enc.quality, enc.over_limit
        po.out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work), str(po.out_path))

        flags = []
        notes = []
        if over:
            flags.append("over_size_limit")
            notes.append(f"Could not reach {po.preset.limit_label()} at the lowest allowed quality "
                         f"({quality}); needs an override decision.")
        if po.upscaled:
            flags.append("upscaled")
        src_id = drive_id(po.sf.path)
        new_id = drive_id(po.out_path)
        m = po.meta
        tags = [m.get("source_game"), m.get("target_game"), m.get("campaign"), m.get("incentive"),
                po.team, po.preset.id, po.preset.format, po.preset.media]
        return {
            "source_id": po.source_id, "status": "active", "flags": ", ".join(flags),
            "missing_sizes": ", ".join(po.missing_sizes),
            "original_filename": po.sf.path.name, "original_path": po.sf.original_path,
            "original_link": link_for(po.sf.path, src_id), "original_drive_id": src_id,
            "original_checksum": po.sf.checksum,
            "original_dimensions": f"{po.src_dims[0]}x{po.src_dims[1]}",
            "new_filename": po.name,
            "new_path": f"{po.sf.source.output.name}/{po.rel_dir}",
            "new_link": link_for(po.out_path, new_id), "new_drive_id": new_id,
            "preset_id": po.preset.id, "dimensions": f"{po.out_dims[0]}x{po.out_dims[1]}",
            "format": po.preset.format, "file_size_kb": round(size / 1000, 1), "quality": quality,
            "version": po.version,
            "source_game": m.get("source_game", ""), "target_game": m.get("target_game", ""),
            "campaign": m.get("campaign", ""), "incentive": m.get("incentive", ""),
            "descriptor": m.get("descriptor", ""), "team": po.team,
            "tags": ", ".join(t for t in tags if t),
            "metadata_source": po.metadata_source,
            "focal_x": po.focal[0] if po.focal != (0.5, 0.5) else "",
            "focal_y": po.focal[1] if po.focal != (0.5, 0.5) else "",
            "processed_at": _now(), "notes": " ".join(notes),
        }

    def _backfill_links(self, catalog: cat.Catalog) -> None:
        """Drive IDs appear after Drive for Desktop syncs; fill links in on later runs."""
        roots = {s.name: s.path for s in self.cfg.sources}
        outs = {s.output.name: s.output for s in self.cfg.sources}
        for r in catalog.master:
            for prefix, table, name_col in (("original", roots, "original_filename"),
                                             ("new", outs, "new_filename")):
                if r.get(f"{prefix}_drive_id"):
                    continue
                path_parts = str(r.get(f"{prefix}_path") or "").split("/", 1)
                base = table.get(path_parts[0])
                if not base:
                    continue
                p = base / (path_parts[1] if len(path_parts) > 1 else "") / str(r[name_col])
                if p.exists():
                    fid = drive_id(p)
                    if fid:
                        r[f"{prefix}_drive_id"] = fid
                        r[f"{prefix}_link"] = link_for(p, fid)

    def _write_plan(self, path: Path, res: RunResult) -> Path:
        for s in self.cfg.sources:
            if _within(path, s.path):
                raise SourceWriteError("plan.csv must not be written inside a source folder")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["action", "original", "preset", "source_size", "output_size", "new_filename",
                        "output_folder", "version", "metadata_source", "details"])
            for po in res.planned:
                w.writerow(["create" if po.version == 1 else f"new version (supersedes {len(po.supersedes)})",
                            po.sf.key, po.preset.id, f"{po.src_dims[0]}x{po.src_dims[1]}",
                            f"{po.out_dims[0]}x{po.out_dims[1]}", po.name,
                            f"{po.sf.source.output.name}/{po.rel_dir}", po.version,
                            po.metadata_source, "upscaled" if po.upscaled else ""])
            for r in res.review_added:
                w.writerow(["review", f"{r['original_path']}/{r['original_filename']}", "", "", "", "",
                            "", "", "", f"{r['reason']}: {r['missing_fields'] or r['details']}"])
            for r in res.issues:
                w.writerow([r["kind"], f"{r['original_path']}/{r['original_filename']}",
                            r["preset_id"], "", "", "", "", "", "", r["details"]])
        return path

    def _print_summary(self, res: RunResult, apply: bool) -> None:
        log = self.log
        if not apply:
            log("DRY RUN — nothing has been written. Re-run with --apply to do it.\n")
            for po in res.planned[:200] if self.verbose else res.planned[:40]:
                log(f"  create  {po.sf.key}  →  {po.sf.source.output.name}/{po.rel_dir}/{po.name}")
            shown = 200 if self.verbose else 40
            if len(res.planned) > shown:
                log(f"  … and {len(res.planned) - shown} more (see plan.csv)")
        for r in res.review_added:
            log(f"  REVIEW  {r['original_path']}/{r['original_filename']}  "
                f"({r['reason']}: {r['missing_fields'] or r['details']})")
        for r in res.issues:
            if r["kind"] == "missing_size":
                log(f"  MISSING SIZE         {r['original_path']}/{r['original_filename']} — {r['details']}")
            elif r["kind"] != "skipped_by_owner":
                log(f"  {r['kind'].upper():<20} {r['original_path']}/{r['original_filename']} "
                    f"{r['preset_id']} {r['details']}")
        for r in res.written:
            if "over_size_limit" in r["flags"]:
                log(f"  OVER SIZE LIMIT      {r['new_filename']} ({r['file_size_kb']} KB at quality "
                    f"{r['quality']}) — needs override")
        log("")
        verb = "Created" if apply else "Would create"
        log(f"{verb} {len(res.written) if apply else len(res.planned)} outputs · "
            f"{res.already_done} files already done · {len(res.review_added)} sent to review · "
            f"{sum(1 for x in res.issues if x['kind'] == 'missing_size')} sizes missing · "
            f"{sum(1 for x in res.issues if x['kind'].startswith('skipped'))} skipped · "
            f"{res.errors} errors" + (f" · {res.over_limit} over size limit" if apply else ""))
        if res.plan_csv:
            log(f"Plan written to {res.plan_csv}")
