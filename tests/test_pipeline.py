"""End-to-end tests mapped to the spec's acceptance criteria."""
import hashlib
from pathlib import Path

import pytest
from openpyxl import load_workbook
from PIL import Image

from creative_pipeline.catalog import Catalog
from creative_pipeline.config import DEFAULT_NAME_TEMPLATE, load_config
from creative_pipeline.naming import name_regex
from creative_pipeline.pipeline import Pipeline, SourceWriteError, assert_writable

from .conftest import HAS_FFMPEG, make_image, make_video, needs_ffmpeg


def snapshot(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): (hashlib.md5(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def run(ws, apply, **kw):
    cfg = load_config(ws["config"])
    logs = []
    res = Pipeline(cfg, log=logs.append).run(apply=apply, plan_csv=ws["tmp"] / "plan.csv", **kw)
    return res, logs


def seed(ws):
    good = ws["inbox"] / "TeamX" / "Summer Sale" / "Dragon Quest to Space Colony"
    make_image(good / "Hero Shot.png", (2160, 3840), noise=True)
    make_image(good / "small.jpg", (800, 1200))
    make_image(ws["inbox"] / "TeamY" / "mystery.jpg", (2000, 2000))
    (ws["inbox"] / "TeamY" / "notes.psd").write_bytes(b"not an image")
    if HAS_FFMPEG:
        make_video(good / "gameplay.mp4", (1280, 720))


def test_plan_changes_nothing(workspace):  # AC1
    seed(workspace)
    before = snapshot(workspace["root"])
    res, _ = run(workspace, apply=False)
    assert res.planned
    assert snapshot(workspace["root"]) == before
    assert not workspace["catalog"].exists() and not workspace["out"].exists()


def test_apply_end_to_end(workspace):
    seed(workspace)
    before = snapshot(workspace["inbox"])
    res, logs = run(workspace, apply=True)
    assert snapshot(workspace["inbox"]) == before  # AC2: sources byte-identical, same place

    cat = Catalog(workspace["catalog"])
    rows = cat.master
    by_src = {}
    for r in rows:
        by_src.setdefault(r["original_filename"], []).append(r)

    # AC3: one output per preset at exact size, under limit or flagged
    hero = by_src["Hero Shot.png"]
    assert sorted(r["preset_id"] for r in hero) == ["sq-1080", "story-1080x1920"]
    for r in rows:
        out = workspace["root"] / r["new_path"] / r["new_filename"]
        assert out.exists()
        if r["format"] == "jpg":
            with Image.open(out) as im:
                assert f"{im.width}x{im.height}" == r["dimensions"]
        limit = {"sq-1080": 300, "story-1080x1920": 500, "vid-sq-480": 5000}[r["preset_id"]]
        assert r["file_size_kb"] <= limit or "over_size_limit" in r["flags"]
        assert r["status"] == "active"

    # never upscale silently: small.jpg (800x1200) skipped for both presets
    assert "small.jpg" not in by_src
    kinds = {(i["original_filename"], i["kind"]) for i in cat.issues}
    assert ("small.jpg", "missing_size") in kinds
    assert ("notes.psd", "skipped_unsupported") in kinds

    # AC4: names match the regex, no duplicates
    rx = name_regex(DEFAULT_NAME_TEMPLATE)
    names = [r["new_filename"] for r in rows]
    assert all(rx.match(n) for n in names) and len(names) == len(set(names))
    assert "DRQ_SPC_summer-sale-2026_hero-shot_1080x1920_v01.jpg" in names

    # AC5: links to both original and new
    for r in rows:
        assert r["original_link"] and r["new_link"]
        assert Path(r["new_link"].replace("file://", "").replace("%20", " ")).name  # well-formed

    # AC8 (part 1): unrecognisable name lands in review
    assert [r["original_filename"] for r in cat.review] == ["mystery.jpg"]

    if HAS_FFMPEG:
        vid = by_src["gameplay.mp4"]
        assert [r["preset_id"] for r in vid] == ["vid-sq-480"]
        assert vid[0]["dimensions"] == "480x480"

    # sheet formatting
    wb = load_workbook(workspace["catalog"])
    assert wb["Master"].freeze_panes == "A2" and wb["Master"].auto_filter.ref
    assert {"Master", "Review Queue", "Issues", "Games", "Campaigns", "Presets", "Run Log"} <= set(wb.sheetnames)


@needs_ffmpeg
def test_landscape_video_reports_missing_vertical(workspace):
    import yaml
    c = yaml.safe_load(workspace["config"].read_text())
    c["presets"].append({"id": "vid-story-480x854", "width": 480, "height": 854, "fit": "cover",
                         "format": "mp4", "max_mb": 5})
    c["preset_groups"]["default"].append("vid-story-480x854")
    workspace["config"].write_text(yaml.safe_dump(c))
    make_video(workspace["inbox"] / "T" / "Summer Sale" / "DQ to SPC" / "land.mp4", (1280, 720))
    res, logs = run(workspace, apply=True)
    rows = Catalog(workspace["catalog"]).master
    assert [r["preset_id"] for r in rows] == ["vid-sq-480"]  # square made, vertical not
    assert rows[0]["missing_sizes"] == "vid-story-480x854"
    assert any("MISSING SIZE" in line and "no vid-story-480x854" in line for line in logs)

    import contextlib
    import io

    from creative_pipeline.cli import main
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        main(["-c", str(workspace["config"]), "missing", "--preset", "vid-story-480x854"])
    assert "land.mp4" in out.getvalue() and "1.19x upscaling" in out.getvalue()


def test_rerun_is_idempotent(workspace):  # AC6
    seed(workspace)
    run(workspace, apply=True)
    out_before = snapshot(workspace["out"])
    n_master = len(Catalog(workspace["catalog"]).master)
    n_issues = len(Catalog(workspace["catalog"]).issues)
    res, _ = run(workspace, apply=True)
    assert res.planned == [] and res.written == []
    assert snapshot(workspace["out"]) == out_before
    cat = Catalog(workspace["catalog"])
    assert len(cat.master) == n_master
    assert len(cat.issues) == n_issues  # skipped files aren't logged again
    assert len(cat.review) == 1


def _fill_review(ws, filename, **values):
    cat = Catalog(ws["catalog"])
    for r in cat.review:
        if r["original_filename"] == filename:
            r.update(values)
    cat.save()


def test_review_then_process(workspace):  # AC8
    seed(workspace)
    run(workspace, apply=True)
    _fill_review(workspace, "mystery.jpg", source_game="dq", target_game="SPC",
                 campaign="summer sale", incentive="non-inc", descriptor="Mystery Art",
                 focal_x=0.5, focal_y=0.1)
    res, _ = run(workspace, apply=True)
    cat = Catalog(workspace["catalog"])
    rows = [r for r in cat.master if r["original_filename"] == "mystery.jpg"]
    assert len(rows) == 2
    assert all(r["metadata_source"] == "manual" for r in rows)
    assert any(r["new_filename"] == "DRQ_SPC_summer-sale-2026_noninc_mystery-art_1080x1080_v01.jpg"
               for r in rows)
    assert all(r["team"] == "teamy" for r in rows)
    assert cat.review == []


def test_changed_source_asks_then_versions(workspace):  # AC7 (with owner confirmation, per owner)
    seed(workspace)
    run(workspace, apply=True)
    hero = workspace["inbox"] / "TeamX" / "Summer Sale" / "Dragon Quest to Space Colony" / "Hero Shot.png"
    make_image(hero, (2160, 3840), color=(10, 200, 10))  # same name, new content
    res, _ = run(workspace, apply=True)
    assert res.written == []
    cat = Catalog(workspace["catalog"])
    dup = [r for r in cat.review if r["reason"] == "possible_duplicate"]
    assert len(dup) == 1 and dup[0]["source_game"] == "DRQ"  # pre-filled from v01

    _fill_review(workspace, "Hero Shot.png", action="replace")
    res, _ = run(workspace, apply=True)
    cat = Catalog(workspace["catalog"])
    hero_rows = [r for r in cat.master if r["original_filename"] == "Hero Shot.png"]
    v1 = [r for r in hero_rows if r["version"] == 1]
    v2 = [r for r in hero_rows if r["version"] == 2]
    assert len(v1) == len(v2) == 2
    assert all(r["status"] == "superseded" for r in v1)
    assert all(r["status"] == "active" and r["new_filename"].endswith("_v02.jpg") for r in v2)
    assert {r["source_id"] for r in hero_rows} == {v1[0]["source_id"]}
    for r in v1:  # old outputs kept
        assert (workspace["root"] / r["new_path"] / r["new_filename"]).exists()


def test_duplicate_content_skip_and_keep(workspace):
    seed(workspace)
    run(workspace, apply=True)
    src = workspace["inbox"] / "TeamX" / "Summer Sale" / "Dragon Quest to Space Colony" / "Hero Shot.png"
    copy = src.with_name("Hero Shot copy.png")
    copy.write_bytes(src.read_bytes())
    run(workspace, apply=True)
    cat = Catalog(workspace["catalog"])
    assert any(r["original_filename"] == "Hero Shot copy.png" and r["reason"] == "possible_duplicate"
               for r in cat.review)
    _fill_review(workspace, "Hero Shot copy.png", action="skip")
    res, _ = run(workspace, apply=True)
    assert res.written == []
    res, _ = run(workspace, apply=True)  # stays skipped, isn't asked again
    cat = Catalog(workspace["catalog"])
    assert not any(r["original_filename"] == "Hero Shot copy.png" for r in cat.review)


def test_descriptor_collision_gets_suffix(workspace):
    a = workspace["inbox"] / "TeamX" / "Summer Sale" / "DQ to SPC"
    b = workspace["inbox"] / "TeamZ" / "Summer Sale" / "DQ to SPC"
    make_image(a / "hero.jpg", (2160, 3840), color=(1, 2, 3))
    make_image(b / "hero.jpg", (2160, 3840), color=(9, 9, 9))
    run(workspace, apply=True)
    names = sorted(r["new_filename"] for r in Catalog(workspace["catalog"]).master)
    assert "DRQ_SPC_summer-sale-2026_hero_1080x1080_v01.jpg" in names
    assert "DRQ_SPC_summer-sale-2026_hero-02_1080x1080_v01.jpg" in names


def test_over_limit_flagged(workspace):
    import yaml
    c = yaml.safe_load(workspace["config"].read_text())
    c["presets"][0]["max_kb"] = 1
    workspace["config"].write_text(yaml.safe_dump(c))
    make_image(workspace["inbox"] / "T" / "Summer Sale" / "DQ to SPC" / "noisy.png", (2000, 2000), noise=True)
    res, _ = run(workspace, apply=True)
    row = next(r for r in Catalog(workspace["catalog"]).master if r["preset_id"] == "sq-1080")
    assert "over_size_limit" in row["flags"] and row["quality"] == "60"
    assert "override" in row["notes"]


def test_catalog_save_failure_is_recovered(workspace, monkeypatch):
    seed(workspace)
    orig = Catalog.save
    monkeypatch.setattr(Catalog, "save", lambda self: (_ for _ in ()).throw(PermissionError("locked")))
    res, logs = run(workspace, apply=True)
    assert res.pending_file and res.pending_file.exists()
    monkeypatch.setattr(Catalog, "save", orig)
    res2, _ = run(workspace, apply=True)
    assert res2.written == []  # nothing re-made
    cat = Catalog(workspace["catalog"])
    assert len(cat.master) == len(res.written)
    assert not res.pending_file.exists()


def test_refuses_to_write_in_source(workspace):
    cfg = load_config(workspace["config"])
    with pytest.raises(SourceWriteError):
        assert_writable(workspace["inbox"] / "x.jpg", cfg)


def test_output_inside_source_rejected(workspace):
    from creative_pipeline.config import ConfigError
    workspace["write"](sources=[{"path": str(workspace["inbox"]), "output": str(workspace["inbox"] / "out")}])
    with pytest.raises(ConfigError):
        load_config(workspace["config"])
