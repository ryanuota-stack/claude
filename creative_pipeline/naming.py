"""Name builder: turns metadata into a predictable, safe file name."""
from __future__ import annotations

import re
import string
import unicodedata

UPPER_FIELDS = {"source_game", "target_game"}


def ascii_fold(value: str) -> str:
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def slugify(value: str) -> str:
    """Lowercase, ASCII only, anything not [a-z0-9] becomes '-'. Never contains '_'."""
    value = ascii_fold(str(value)).lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")


def game_code(value: str) -> str:
    value = ascii_fold(str(value)).upper()
    value = re.sub(r"[^A-Z0-9]+", "-", value)
    return value.strip("-")


def clean_field(name: str, value: object) -> str:
    if value is None:
        return ""
    if name in UPPER_FIELDS:
        return game_code(str(value))
    if isinstance(value, int):
        return str(value)
    return slugify(str(value))


def split_template(template: str, separator: str) -> list[str]:
    """Split on separator, ignoring separators inside {field} placeholders."""
    parts, buf, depth = [], "", 0
    for ch in template:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == separator and depth == 0:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    return parts


def _template_fields(template: str) -> list[str]:
    return [f for _, f, _, _ in string.Formatter().parse(template) if f]


def render(template: str, fields: dict[str, object], separator: str = "_") -> str:
    """Render a template; segments (split on separator) that render empty are dropped.

    So an unknown optional field such as incentive simply disappears from the name
    instead of leaving '__'.
    """
    parts = []
    for segment in split_template(template, separator):
        names = _template_fields(segment)
        values = {n: clean_field(n, fields.get(n)) for n in names}
        if names and all(values[n] == "" for n in names):
            continue
        parts.append(segment.format(**values))
    return separator.join(parts)


def build_name(
    template: str,
    meta: dict[str, object],
    width: int,
    height: int,
    version: int,
    ext: str,
    max_length: int = 150,
) -> str:
    """Build an output file name. Truncates descriptor first to fit max_length."""
    fields = dict(meta)
    fields["width"] = int(width)
    fields["height"] = int(height)
    fields["version"] = f"{int(version):02d}"
    descriptor = clean_field("descriptor", fields.get("descriptor")) or "asset"
    fields["descriptor"] = descriptor
    suffix = f".{ext.lstrip('.')}"
    name = render(template, fields) + suffix
    overflow = len(name) - max_length
    if overflow > 0:
        keep = len(descriptor) - overflow
        if keep < 1:
            raise ValueError(f"Cannot fit name within {max_length} chars: {name}")
        fields["descriptor"] = descriptor[:keep].rstrip("-") or descriptor[:1]
        name = render(template, fields) + suffix
    return name


def fit_descriptor(template: str, meta: dict[str, object], sizes: list[tuple[int, int, str]],
                   version: int, max_length: int = 150) -> str:
    """Shorten the descriptor once, for the longest name, so every size of an asset shares it."""
    desc = clean_field("descriptor", meta.get("descriptor")) or "asset"
    for w, h, ext in sizes:
        fields = {**meta, "descriptor": desc, "width": w, "height": h, "version": f"{int(version):02d}"}
        over = len(render(template, fields)) + len(ext) + 1 - max_length
        if over > 0:
            desc = desc[: max(1, len(desc) - over)].rstrip("-") or desc[:1]
    return desc


def with_collision_suffix(descriptor: str, n: int) -> str:
    """hero -> hero-02, hero-03 ..."""
    return descriptor if n <= 1 else f"{descriptor}-{n:02d}"


def build_rel_dir(template: str, meta: dict[str, object], preset_id: str) -> str:
    fields = dict(meta)
    fields["preset_id"] = preset_id
    parts = []
    for seg in split_template(template, "/"):
        rendered = render(seg, fields)
        if rendered:
            parts.append(rendered)
    return "/".join(parts)


def name_regex(template: str) -> re.Pattern[str]:
    """A regex that every generated name must match (used for validation/tests)."""
    pieces = []
    for segment in split_template(template, "_"):
        out = ""
        for literal, fname, _, _ in string.Formatter().parse(segment):
            out += re.escape(literal)
            if fname is None:
                continue
            if fname in UPPER_FIELDS:
                out += r"[A-Z0-9]+(?:-[A-Z0-9]+)*"
            elif fname in ("width", "height"):
                out += r"\d+"
            elif fname == "version":
                out += r"\d{2,}"
            else:
                out += r"[a-z0-9]+(?:-[a-z0-9]+)*"
        pieces.append(f"(?:{out})")
    # optional segments may be dropped: allow each segment-with-separator to be optional
    opt = "".join(f"(?:{p}_)?" for p in pieces[:-1]) + pieces[-1]
    return re.compile(rf"^{opt}\.(jpg|png|webp|mp4)$")
