import pytest

from creative_pipeline.config import DEFAULT_NAME_TEMPLATE as T
from creative_pipeline.naming import (build_name, fit_descriptor, build_rel_dir, name_regex, slugify,
                                      with_collision_suffix)

META = {"source_game": "drq", "target_game": "Spc", "campaign": "Summer Sale 2026",
        "incentive": "inc", "descriptor": "Hero Character"}


def test_spec_example():
    assert build_name(T, META, 1080, 1920, 1, "jpg") == \
        "DRQ_SPC_summer-sale-2026_inc_hero-character_1080x1920_v01.jpg"


def test_optional_field_dropped():
    m = {**META, "incentive": ""}
    assert build_name(T, m, 1080, 1080, 2, "mp4") == \
        "DRQ_SPC_summer-sale-2026_hero-character_1080x1080_v02.mp4"


def test_slugify_rules():
    assert slugify("Ünïcodé  Hero_Shot!!") == "unicode-hero-shot"
    assert "_" not in slugify("a_b_c")
    assert slugify("__") == ""


def test_truncates_descriptor_first():
    m = {**META, "descriptor": "x" * 300}
    name = build_name(T, m, 1080, 1920, 1, "jpg", max_length=150)
    assert len(name) == 150
    assert name.startswith("DRQ_SPC_summer-sale-2026_inc_xxx")
    assert name.endswith("_1080x1920_v01.jpg")


def test_names_match_regex():
    rx = name_regex(T)
    assert rx.match(build_name(T, META, 1080, 1920, 1, "jpg"))
    assert rx.match(build_name(T, {**META, "incentive": None}, 10, 10, 12, "png"))
    assert not rx.match("drq_SPC_x_1x1_v01.jpg")


def test_collision_suffix():
    assert with_collision_suffix("hero", 1) == "hero"
    assert with_collision_suffix("hero", 2) == "hero-02"


def test_rel_dir():
    assert build_rel_dir("{campaign}/{source_game}_{target_game}/{preset_id}", META, "sq-1080") == \
        "summer-sale-2026/DRQ_SPC/sq-1080"


def test_long_descriptor_same_for_every_size():
    m = {**META, "descriptor": "really long name " * 20}
    sizes = [(1080, 1080, "jpg"), (1200, 628, "jpg"), (1080, 1920, "mp4")]
    d = fit_descriptor(T, m, sizes, 1, 150)
    names = [build_name(T, {**m, "descriptor": d}, w, h, 1, e) for w, h, e in sizes]
    assert all(len(n) <= 150 for n in names)
    assert len({n.split("_")[4] for n in names}) == 1
