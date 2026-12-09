"""Derive naming metadata from folder path, file name, lookup tables and manual overrides."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .config import Config
from .naming import game_code, slugify

FIELDS = ("source_game", "target_game", "campaign", "incentive", "descriptor")


def _keys(value: str) -> set[str]:
    """Normalised lookup keys for an alias: 'Dragon Quest' -> {'dragon-quest', 'dragonquest'}."""
    s = slugify(value)
    return {k for k in (s, s.replace("-", "")) if k}


def _split_aliases(value: object) -> list[str]:
    if value is None:
        return []
    return [a.strip() for a in re.split(r"[,;\n]", str(value)) if a.strip()]


@dataclass
class Lookups:
    games: dict[str, str] = field(default_factory=dict)  # key -> code
    campaigns: dict[str, str] = field(default_factory=dict)  # key -> slug
    campaign_groups: dict[str, str] = field(default_factory=dict)  # slug -> preset group
    campaign_active: dict[str, bool] = field(default_factory=dict)
    ambiguous: set[str] = field(default_factory=set)

    @classmethod
    def build(cls, games: list[dict], campaigns: list[dict]) -> "Lookups":
        lk = cls()
        for row in games:
            code = game_code(row.get("code") or "")
            if not code:
                continue
            names = [code, row.get("display_name") or ""] + _split_aliases(row.get("aliases"))
            for n in names:
                for k in _keys(str(n)):
                    lk._add(lk.games, k, code, "game")
        for row in campaigns:
            slug = slugify(row.get("slug") or "")
            if not slug:
                continue
            names = [slug, row.get("display_name") or ""] + _split_aliases(row.get("aliases"))
            for n in names:
                for k in _keys(str(n)):
                    lk._add(lk.campaigns, k, slug, "campaign")
            if row.get("preset_group"):
                lk.campaign_groups[slug] = str(row["preset_group"]).strip()
            active = str(row.get("active") or "Y").strip().upper()
            lk.campaign_active[slug] = active not in ("N", "NO", "FALSE", "0")
        return lk

    def _add(self, table: dict[str, str], key: str, value: str, kind: str) -> None:
        if f"{kind}:{key}" in self.ambiguous:
            return
        if key in table and table[key] != value:
            del table[key]
            self.ambiguous.add(f"{kind}:{key}")
            return
        table[key] = value

    def game(self, raw: str) -> str | None:
        for k in _keys(raw):
            if k in self.games:
                return self.games[k]
        return None

    def campaign(self, raw: str) -> str | None:
        for k in _keys(raw):
            if k in self.campaigns:
                return self.campaigns[k]
        return None

    def campaigns_in(self, text: str) -> set[str]:
        """Campaigns whose alias appears as a whole dash-delimited run inside text."""
        hay = f"-{slugify(text)}-"
        found = set()
        for key, slug in self.campaigns.items():
            if "-" in key or len(key) >= 4:
                if f"-{key}-" in hay:
                    found.add(slug)
        return found

    def games_in(self, text: str) -> list[str]:
        hay = f"-{slugify(text)}-"
        found = []
        for key, code in self.games.items():
            if f"-{key}-" in hay and code not in found:
                found.append(code)
        return found


@dataclass
class ParseResult:
    meta: dict[str, str]
    team: str
    missing: list[str]
    suggestions: dict[str, str]
    metadata_source: str
    notes: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing


def _incentive_match(text: str, keywords: dict[str, list[str]]) -> tuple[str, str] | None:
    hay = f"-{slugify(text)}-"
    # longest keywords first so 'non-inc' wins over 'inc'
    pairs = sorted(
        ((slugify(k), canon) for canon, ks in keywords.items() for k in ks + [canon]),
        key=lambda p: -len(p[0]),
    )
    for key, canon in pairs:
        if key and f"-{key}-" in hay:
            return key, slugify(canon)
    return None


def _strip_run(slug: str, key: str) -> str:
    """Remove one whole dash-delimited run `key` from `slug`."""
    return f"-{slug}-".replace(f"-{key}-", "-", 1).strip("-")


def detect_incentive(text: str, keywords: dict[str, list[str]]) -> str | None:
    m = _incentive_match(text, keywords)
    return m[1] if m else None


def parse(
    rel_path: str,
    cfg: Config,
    lookups: Lookups,
    manual: dict[str, str] | None = None,
    team_override: str | None = None,
) -> ParseResult:
    p = PurePosixPath(rel_path)
    folder = str(p.parent) if str(p.parent) != "." else ""
    stem = p.stem

    raw: dict[str, str] = {}
    origin: dict[str, str] = {}
    stem_left = stem  # what's left of the file name once the parts we used are taken out
    for rule in cfg.rules:
        target = (folder + "/") if rule.applies_to == "path" else stem
        m = re.search(rule.pattern, target, flags=re.IGNORECASE)
        if not m:
            continue
        used = False
        for k, v in m.groupdict().items():
            if v and k not in raw:
                raw[k] = v.strip()
                origin[k] = "folder" if rule.applies_to == "path" else "filename"
                used = True
        if used and rule.applies_to == "filename" and "descriptor" not in m.groupdict():
            stem_left = stem_left.replace(m.group(0), " ", 1)

    team = team_override or raw.pop("team", "") or ""
    origin.pop("team", None)
    if not team and cfg.team_from_folder and len(p.parts) > 1:
        team = p.parts[0]
    team = slugify(team)

    meta: dict[str, str] = {}
    suggestions: dict[str, str] = {}
    notes: list[str] = []

    for gf in ("source_game", "target_game"):
        if gf in raw:
            code = lookups.game(raw[gf])
            if code:
                meta[gf] = code
            elif cfg.allow_unknown_games:
                meta[gf] = game_code(raw[gf])
            else:
                suggestions[gf] = raw[gf]
                notes.append(f"{gf} '{raw[gf]}' not in Games tab")

    if "campaign" in raw:
        slug = lookups.campaign(raw["campaign"])
        if slug:
            meta["campaign"] = slug
        elif cfg.allow_unknown_campaigns:
            meta["campaign"] = slugify(raw["campaign"])
        else:
            suggestions["campaign"] = slugify(raw["campaign"])
            notes.append(f"campaign '{raw['campaign']}' not in Campaigns tab")
    else:
        for where, text in (("folder", folder), ("filename", stem)):
            found = lookups.campaigns_in(text)
            if len(found) == 1:
                meta["campaign"] = found.pop()
                origin["campaign"] = where
                break
            if len(found) > 1:
                suggestions["campaign"] = ", ".join(sorted(found))
                notes.append("several campaigns match")
                break

    if "incentive" in raw:
        inc = detect_incentive(raw["incentive"], cfg.incentive_keywords)
        if inc:
            meta["incentive"] = inc
        else:
            suggestions["incentive"] = raw["incentive"]
    else:
        for where, text in (("filename", stem), ("folder", folder)):
            inc = detect_incentive(text, cfg.incentive_keywords)
            if inc:
                meta["incentive"] = inc
                origin["incentive"] = where
                break

    # Games we can see in the name but couldn't assign to a role: offer as suggestions only.
    seen = lookups.games_in(f"{folder}/{stem}")
    for gf in ("source_game", "target_game"):
        if gf not in meta and gf not in suggestions:
            unused = [g for g in seen if g not in meta.values()]
            if unused:
                suggestions[gf] = " or ".join(unused)

    if raw.get("descriptor"):
        meta["descriptor"] = slugify(raw["descriptor"])
    else:
        # Don't repeat in the descriptor what the name already says in its own fields.
        desc = slugify(stem_left)
        m = _incentive_match(stem_left, cfg.incentive_keywords) if origin.get("incentive") == "filename" else None
        if m:
            desc = _strip_run(desc, m[0])
        if origin.get("campaign") == "filename" and meta.get("campaign"):
            for key, slug in lookups.campaigns.items():
                if slug == meta["campaign"]:
                    desc = _strip_run(desc, key)
        meta["descriptor"] = desc or slugify(stem)
    if not meta["descriptor"]:
        meta["descriptor"] = "asset"

    source = "filename"
    if any(origin.get(f) == "folder" for f in FIELDS):
        source = "folder"

    if manual:
        used = False
        for f in FIELDS:
            v = (manual.get(f) or "").strip()
            if not v:
                continue
            used = True
            if f in ("source_game", "target_game"):
                meta[f] = lookups.game(v) or game_code(v)
            elif f == "campaign":
                meta[f] = lookups.campaign(v) or slugify(v)
            elif f == "incentive":
                meta[f] = detect_incentive(v, cfg.incentive_keywords) or slugify(v)
            else:
                meta[f] = slugify(v)
            suggestions.pop(f, None)
        if (manual.get("team") or "").strip():
            team = slugify(manual["team"])
        if used:
            source = manual.get("_source", "manual")

    missing = [f for f in cfg.required_fields if not meta.get(f)]
    return ParseResult(
        meta=meta,
        team=team,
        missing=missing,
        suggestions={k: v for k, v in suggestions.items() if k in missing or k not in meta},
        metadata_source=source,
        notes=notes,
    )
