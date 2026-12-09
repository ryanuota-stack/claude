from creative_pipeline import sandbox
from creative_pipeline.catalog import Catalog
from creative_pipeline.check import run_checks
from creative_pipeline.config import load_config
from creative_pipeline.pipeline import Pipeline


def test_sandbox_runs_clean_and_check_catches_tampering(tmp_path):
    dest = sandbox.build(tmp_path / "sbx", with_video=False)
    cfg = load_config(dest / "config.yaml")
    Pipeline(cfg, log=lambda *_: None).run(apply=True, plan_csv=None)
    rep = run_checks(cfg)
    assert rep.ok, rep.failures
    names = [r["new_filename"] for r in Catalog(cfg.catalog_path).master]
    assert "DRQ_SPC_summer-sale-2026_noninc_banner-art_1080x1080_v01.jpg" in names
    assert any(n.startswith("FRM_DRQ_holiday-2026_poster-unicode-1_") for n in names)

    # break an output: check must notice
    row = Catalog(cfg.catalog_path).master[0]
    out = cfg.sources[0].output / row["new_path"].split("/", 1)[1] / row["new_filename"]
    out.unlink()
    assert not run_checks(cfg).ok
