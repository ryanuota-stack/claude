"""The master spreadsheet (.xlsx): Master, Review Queue, Issues, lookups, Presets, Run Log.

Opened once per run, written once per run (atomically) so a crash never leaves it half-saved.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

MASTER_COLS = [
    "asset_id", "source_id", "batch_id", "status", "flags", "missing_sizes",
    "original_filename", "original_path", "original_link", "original_drive_id",
    "original_checksum", "original_dimensions",
    "new_filename", "new_path", "new_link", "new_drive_id",
    "preset_id", "dimensions", "format", "file_size_kb", "quality", "version",
    "source_game", "target_game", "campaign", "incentive", "descriptor", "team", "tags",
    "metadata_source", "focal_x", "focal_y", "processed_at", "notes",
]

REVIEW_COLS = [
    "review_id", "reason", "original_filename", "original_path", "original_checksum",
    "missing_fields", "suggestions", "details",
    # owner fills in:
    "action", "source_game", "target_game", "campaign", "incentive", "descriptor", "team",
    "focal_x", "focal_y", "first_seen",
]

ISSUE_COLS = ["batch_id", "kind", "original_filename", "original_path", "original_checksum",
              "preset_id", "details", "logged_at"]
GAME_COLS = ["code", "display_name", "aliases"]
CAMPAIGN_COLS = ["slug", "display_name", "aliases", "active", "preset_group"]
PRESET_COLS = ["id", "media", "format", "width", "height", "fit", "max_size", "allow_upscale",
               "groups"]
RUNLOG_COLS = ["batch_id", "started_at", "duration_s", "mode", "scanned", "new_outputs",
               "already_done", "review", "skipped", "errors", "over_limit", "missing_sizes"]

TABS = {
    "Master": MASTER_COLS,
    "Review Queue": REVIEW_COLS,
    "Issues": ISSUE_COLS,
    "Games": GAME_COLS,
    "Campaigns": CAMPAIGN_COLS,
    "Presets": PRESET_COLS,
    "Run Log": RUNLOG_COLS,
}

LINK_COLS = {"original_link", "new_link"}


def _read_tab(wb, name: str, cols: list[str]) -> list[dict[str, Any]]:
    if name not in wb.sheetnames:
        return []
    ws = wb[name]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    out = []
    for r in rows[1:]:
        if r is None or all(v in (None, "") for v in r):
            continue
        d = {h: ("" if v is None else v) for h, v in zip(header, r) if h}
        for c in cols:
            d.setdefault(c, "")
        out.append(d)
    return out


class Catalog:
    def __init__(self, path: Path):
        self.path = path
        self.tabs: dict[str, list[dict[str, Any]]] = {t: [] for t in TABS}
        self.extra_cols: dict[str, list[str]] = {t: [] for t in TABS}
        if path.exists():
            wb = load_workbook(path, data_only=False)
            for t, cols in TABS.items():
                self.tabs[t] = _read_tab(wb, t, cols)
                if t in wb.sheetnames and wb[t].max_row >= 1:
                    hdr = [c.value for c in wb[t][1]]
                    self.extra_cols[t] = [h for h in hdr if h and h not in cols]
            wb.close()

    # --- convenience views ---
    @property
    def master(self) -> list[dict[str, Any]]:
        return self.tabs["Master"]

    @property
    def review(self) -> list[dict[str, Any]]:
        return self.tabs["Review Queue"]

    @property
    def issues(self) -> list[dict[str, Any]]:
        return self.tabs["Issues"]

    def next_id(self, prefix: str, column: str) -> int:
        best = 0
        for row in self.master:
            v = str(row.get(column) or "")
            if v.startswith(prefix):
                try:
                    best = max(best, int(v[len(prefix):]))
                except ValueError:
                    pass
        return best + 1

    # --- persistence ---
    def save(self) -> None:
        wb = Workbook()
        wb.remove(wb.active)
        for t, cols in TABS.items():
            ws = wb.create_sheet(t)
            all_cols = cols + self.extra_cols.get(t, [])
            ws.append(all_cols)
            for c in ws[1]:
                c.font = Font(bold=True)
            for row in self.tabs[t]:
                ws.append([_cell(row.get(c, "")) for c in all_cols])
                for cell in ws[ws.max_row]:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.data_type = "s"  # a file name is never a formula
            for ci, cname in enumerate(all_cols, start=1):
                if cname in LINK_COLS:
                    for ri in range(2, ws.max_row + 1):
                        cell = ws.cell(ri, ci)
                        if cell.value and str(cell.value).startswith(("http", "file:")):
                            cell.hyperlink = str(cell.value)
                            cell.style = "Hyperlink"
                width = max([len(str(cname))] + [len(str(r.get(cname, ""))) for r in self.tabs[t][:200]])
                ws.column_dimensions[get_column_letter(ci)].width = min(60, max(10, width + 2))
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = f"A1:{get_column_letter(len(all_cols))}{max(1, ws.max_row)}"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".~catalog-", suffix=".xlsx", dir=self.path.parent)
        os.close(fd)
        try:
            wb.save(tmp)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def _cell(v: Any) -> Any:
    if isinstance(v, (int, float)) or v is None:
        return v
    return str(v)


# --- pending writes (if saving the catalog fails after files were written) ---

def pending_path(state_dir: Path) -> Path:
    return state_dir / "pending_rows.json"


def write_pending(state_dir: Path, catalog_path: Path, tabs: dict[str, list[dict]]) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    p = pending_path(state_dir)
    p.write_text(json.dumps({"catalog_path": str(catalog_path), "tabs": tabs}, indent=1, default=str))
    return p


def load_pending(state_dir: Path) -> dict[str, list[dict]] | None:
    p = pending_path(state_dir)
    if not p.exists():
        return None
    return json.loads(p.read_text()).get("tabs")


def clear_pending(state_dir: Path) -> None:
    p = pending_path(state_dir)
    if p.exists():
        p.unlink()
