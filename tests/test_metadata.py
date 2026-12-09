from creative_pipeline.config import load_config
from creative_pipeline.metadata import Lookups, detect_incentive, parse


def _setup(workspace):
    cfg = load_config(workspace["config"])
    return cfg, Lookups.build(cfg.seed_games, cfg.seed_campaigns)


def test_alias_lookup(workspace):
    _, lk = _setup(workspace)
    for raw in ("Dragon Quest", "DQ", "dragonq", "dragon-quest", "DRQ", "dragonquest"):
        assert lk.game(raw) == "DRQ"
    assert lk.game("Unknown") is None
    assert lk.campaign("Summer Sale") == "summer-sale-2026"


def test_ambiguous_alias_dropped():
    lk = Lookups.build([{"code": "AAA", "aliases": "x1"}, {"code": "BBB", "aliases": "x1"}], [])
    assert lk.game("x1") is None
    assert lk.game("AAA") == "AAA"


def test_parse_from_folder(workspace):
    cfg, lk = _setup(workspace)
    pr = parse("TeamX/Summer Sale/Dragon Quest to Space Colony/Hero Shot INCENT.png", cfg, lk)
    assert pr.complete
    assert pr.meta["source_game"] == "DRQ" and pr.meta["target_game"] == "SPC"
    assert pr.meta["campaign"] == "summer-sale-2026"
    assert pr.meta["incentive"] == "inc"
    assert pr.meta["descriptor"] == "hero-shot"
    assert pr.team == "teamx"
    assert pr.metadata_source == "folder"


def test_parse_from_filename(workspace):
    cfg, lk = _setup(workspace)
    pr = parse("TeamY/DQ_to_spacecol_summersale_non-inc_gameplay.mp4", cfg, lk)
    assert pr.complete, pr.missing
    assert pr.meta["incentive"] == "noninc"
    assert pr.metadata_source == "filename"
    assert pr.meta["descriptor"] == "gameplay"  # games, campaign, incentive not repeated


def test_unknown_goes_to_review_with_suggestions(workspace):
    cfg, lk = _setup(workspace)
    pr = parse("TeamX/random_banner.png", cfg, lk)
    assert set(pr.missing) == {"source_game", "target_game", "campaign"}
    pr = parse("TeamX/Summer Sale/Mystery Game to DQ/a.png", cfg, lk)
    assert pr.missing == ["source_game"]
    assert pr.suggestions["source_game"] == "Mystery Game"


def test_manual_override_wins(workspace):
    cfg, lk = _setup(workspace)
    pr = parse("TeamX/random_banner.png", cfg, lk,
               manual={"source_game": "dq", "target_game": "SPC", "campaign": "summer sale"})
    assert pr.complete
    assert pr.meta["source_game"] == "DRQ"
    assert pr.metadata_source == "manual"


def test_incentive_keywords():
    kw = {"inc": ["inc", "incent"], "noninc": ["noninc", "non-inc", "non-incent"]}
    assert detect_incentive("hero_NON-INCENT_v2", kw) == "noninc"
    assert detect_incentive("hero_incent", kw) == "inc"
    assert detect_incentive("princess", kw) is None
