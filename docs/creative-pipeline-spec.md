# Spec: Creative Asset Pipeline (Resize · Compress · Rename · Catalog)

> **For Claude Code:** Build the tool described below. Anything marked `[DECISION NEEDED]` has a sensible default stated next to it — use the default unless the owner has filled it in. Ask before deviating from any rule in the "Hard rules" section.

---

## 1. Problem

Creatives arrive from multiple teams with inconsistent file names and folder structures. They're usually tied to a campaign or feature, but not always. We need to turn each incoming creative into a standardized set of resized, compressed, consistently named variants, stored in an organized folder **beside** the originals, and recorded in a master sheet so any file can be found later by its old name, new name, or tags.

## 2. Goals

1. Take source creatives dropped into a Google Drive folder and **never modify them**.
2. Produce resized + compressed variants for every required output size.
3. Rename outputs using a single, predictable naming convention built from: source game, target game, campaign, incentive type, and descriptor.
4. Write outputs into a sibling "processed" folder with a predictable structure.
5. Maintain one master Google Sheet that maps every source file to every output file, with tags for filtering.
6. Be safe to re-run: already-processed files are skipped, not duplicated.

## 3. Non-goals (v1)

- Video, GIF animation, or PSD/AI layered-file processing (log as `skipped_unsupported`).
- Smart/AI cropping (v1 uses focal point = center, with manual override).
- A web UI. v1 is a CLI.
- Deleting or moving anything in the source folder.

## 4. Hard rules

- **Sources are read-only.** The tool must never rename, move, overwrite, or delete a source file. Code must not call Drive update/delete on any file ID that originated in the source folder.
- **Dry run by default.** `run` without `--apply` only produces a plan (what would be created, named what, where). Nothing is written to Drive or the sheet until `--apply`.
- **No silent guessing on metadata.** If a required naming field can't be determined with confidence, the file goes to the Review Queue instead of being processed with a made-up value.
- **Never upscale silently.** If the source is smaller than a target size, skip that variant and log `skipped_too_small` (unless the preset allows upscaling).

---

## 5. How it works (end to end)

```
Drive: /Creatives/Inbox/...           (source — untouched)
           │
           ▼
   1. SCAN     list new/changed image files (by file ID + checksum)
   2. PARSE    derive metadata: source game, target game, campaign,
               incentive type, descriptor
   3. REVIEW   anything incomplete → "Review Queue" tab; owner fills in, re-run
   4. PLAN     compute every output: preset × source → name + path
   5. PROCESS  resize, compress, verify size limits
   6. UPLOAD   write to sibling processed folder
   7. CATALOG  append rows to master sheet
           │
           ▼
Drive: /Creatives/Inbox — Processed/...   (outputs)
Sheet: Creative Asset Master
```

### 5.1 Scan

- Input: one or more configured Drive folder IDs (recursive).
- Supported: `.jpg .jpeg .png .webp` (v1). Everything else is logged and skipped.
- A file is "new" if its Drive file ID isn't in the master sheet, or "changed" if its `md5Checksum` differs from the recorded one. Changed files get new outputs with a bumped version (`v02`); old outputs are kept and their rows marked `superseded`.

### 5.2 Parse metadata

Metadata comes from, in priority order:

1. **Manual override** — a row in the Review Queue tab the owner has filled in.
2. **Folder path** — e.g. `/Inbox/SummerSale/GameA_to_GameB/...` (rules configured in `config.yaml`).
3. **File name** — regex/keyword rules per team, configured in `config.yaml`.
4. **Lookup tables** — `Games` and `Campaigns` tabs map aliases to canonical codes (e.g. "Dragon Quest", "DQ", "dragonq" → `DRQ`).
5. *(Optional, behind a flag)* **LLM-assisted suggestion** — proposes values, but suggestions always land in the Review Queue for confirmation; never auto-applied.

| Field | Required | Example canonical values | Default if unknown |
|---|---|---|---|
| `source_game` | yes | `DRQ` | → Review Queue |
| `target_game` | yes | `SPC` | → Review Queue |
| `campaign` | yes | `summer-sale-2026` | → Review Queue |
| `incentive` | yes | `inc` / `noninc` | → Review Queue |
| `descriptor` | no | `hero-character`, `gameplay-01` | slugified original file stem |

`[DECISION NEEDED]` Is "source game" the game the creative *advertises* and "target game" the game it *runs inside* (or the reverse)? Spec assumes: **source = game being promoted, target = game/placement where the ad appears.**

### 5.3 Review Queue

- A sheet tab listing files that couldn't be fully parsed, with the fields that are missing, any suggested values, and blank columns for the owner to fill in.
- On the next run, completed rows are applied and processed; the row is cleared from the queue.

### 5.4 Size presets

Defined in `config.yaml` and mirrored (read-only) to a `Presets` tab so non-engineers can see them.

```yaml
presets:
  - id: sq-1080        # [DECISION NEEDED] replace with real sizes
    width: 1080
    height: 1080
    fit: cover         # cover = fill & crop | contain = fit & pad
    format: jpg
    max_kb: 300
  - id: story-1080x1920
    width: 1080
    height: 1920
    fit: cover
    format: jpg
    max_kb: 500
  - id: banner-1200x628
    width: 1200
    height: 628
    fit: cover
    format: jpg
    max_kb: 200
preset_groups:          # optional: different campaigns/placements need different sets
  default: [sq-1080, story-1080x1920, banner-1200x628]
```

- `cover`: scale to fill, crop around focal point (default center; override per file via Review Queue `focal_x`/`focal_y` as 0–1 values).
- `contain`: scale to fit, pad with `pad_color` (default white, or transparent for PNG).
- Preserve transparency for PNG/WebP outputs. Strip EXIF/metadata, but convert to sRGB first.

### 5.5 Compression

- JPEG: start at quality 85, step down by 5 until under `max_kb`, floor at 60. If still over at 60, keep the 60 output and flag `over_size_limit` in the sheet.
- PNG: lossless optimize; optionally quantize (`pngquant`-style) if over `max_kb`.
- WebP: same quality loop as JPEG.
- Record final quality used and final file size for every output.

### 5.6 Naming convention

```
{source_game}_{target_game}_{campaign}_{incentive}_{descriptor}_{width}x{height}_v{NN}.{ext}
```

Example: `DRQ_SPC_summer-sale-2026_inc_hero-character_1080x1920_v01.jpg`

Rules:
- Game codes uppercase; everything else lowercase.
- Spaces and special characters → `-`. ASCII only. Max 150 chars (truncate `descriptor` first).
- `_` is the field separator, so it must never appear inside a field value.
- Collisions: if two different sources would produce the same name, append `-02`, `-03` to the descriptor.

`[DECISION NEEDED]` Field order is configurable in `config.yaml` as a template string; confirm this order before first real run.

### 5.7 Output folder structure

Created as a sibling of each configured source folder, named `{source folder name} — Processed`:

```
/Creatives/Inbox — Processed/
   └── {campaign}/
        └── {source_game}_{target_game}/
             └── {preset_id}/
                  └── <renamed files>
```

`[DECISION NEEDED]` Default above groups by campaign first. Alternative: group by game first. Make the path template configurable.

---

## 6. Master sheet

One Google Sheet: **"Creative Asset Master"**. Start with one master tab as the single source of truth; every other tab is either config or a *view* derived from Master with formulas (`FILTER`/`QUERY`), never a copy of the data.

### 6.1 Tab: `Master` (one row per output file)

| Column | Notes |
|---|---|
| `asset_id` | Stable ID for the output, e.g. `A-000123` |
| `source_id` | Stable ID shared by all outputs of the same source, e.g. `S-000045` |
| `batch_id` | Run identifier, e.g. `2026-12-08T14-30` |
| `status` | `active` / `superseded` / `over_size_limit` / `error` |
| `original_filename` | As received |
| `original_path` | Folder path in Drive |
| `original_link` | Clickable Drive link |
| `original_drive_id` | Drive file ID |
| `original_checksum` | md5 from Drive |
| `original_dimensions` | e.g. `2160x3840` |
| `new_filename` | Per naming convention |
| `new_path` | Folder path in Drive |
| `new_link` | Clickable Drive link |
| `new_drive_id` | Drive file ID |
| `preset_id` | e.g. `story-1080x1920` |
| `dimensions` | e.g. `1080x1920` |
| `format` | `jpg` / `png` / `webp` |
| `file_size_kb` | Final size |
| `quality` | Final compression quality |
| `source_game` | Canonical code |
| `target_game` | Canonical code |
| `campaign` | Canonical slug |
| `incentive` | `inc` / `noninc` |
| `descriptor` | Slug |
| `team` | Which team submitted it (from folder or config) |
| `tags` | Comma-separated, auto-built from the fields above plus any manual tags |
| `metadata_source` | `folder` / `filename` / `manual` / `llm-confirmed` |
| `processed_at` | ISO timestamp |
| `notes` | Free text |

Both old and new names live on every row, so a search for either finds it. The tag fields also live in their own columns so standard sheet filters work without parsing `tags`.

### 6.2 Supporting tabs

| Tab | Type | Purpose |
|---|---|---|
| `Review Queue` | Input | Files needing manual metadata (see 5.3) |
| `Games` | Config | `code`, `display_name`, `aliases` (comma-separated) |
| `Campaigns` | Config | `slug`, `display_name`, `aliases`, `active` (Y/N), `preset_group` |
| `Presets` | Read-only mirror | What sizes exist and their limits |
| `Run Log` | Output | One row per run: batch_id, counts (new, skipped, errors, review), duration |
| `By Campaign` / `By Game` | View | Formula-driven filtered views of `Master` — add later as needed |

### 6.3 Sheet write rules

- Append only to `Master`; never reorder or delete rows. Supersede by updating `status`.
- Batch writes (one API call per run, or per 500 rows) to stay under Sheets rate limits.
- Freeze header row; enable filter on header.

---

## 7. Technical approach

- **Language:** Python 3.11+, packaged as a CLI (`creative-pipeline`).
- **Libraries:** `google-api-python-client` + `google-auth` (Drive v3, Sheets v4), `Pillow` (resize/encode), `PyYAML`, `typer` (CLI), `pytest`.
- **Auth:** `[DECISION NEEDED]` Service account with the source/output folders and sheet shared to it (default, best for automation) vs. user OAuth. Credentials path via env var, never committed.
- **Working files:** download sources to a temp dir, process locally, upload outputs, clean up temp dir.
- **Config:** `config.yaml` for folder IDs, sheet ID, presets, parsing rules, naming/path templates. Lookup tables (Games, Campaigns) live in the sheet so the team can edit them without touching code.

### 7.1 CLI

```
creative-pipeline plan            # dry run: scan + parse + plan, prints table & writes plan.csv
creative-pipeline run --apply     # do it for real
creative-pipeline review          # list what's waiting in Review Queue
creative-pipeline status          # summary of last run from Run Log
creative-pipeline rebuild-sheet   # re-derive Master from Drive outputs (recovery)
```

Flags: `--folder <id>` (limit scope), `--campaign <slug>`, `--limit N`, `--verbose`.

### 7.2 Error handling

- One bad file never stops the batch. Log it, write an `error` row with the reason, continue.
- Retry Drive/Sheets calls with exponential backoff on 429/5xx.
- If the sheet write fails after uploads succeed, write a local `pending_rows.json` and retry it on the next run so the catalog never silently misses files.

---

## 8. Acceptance criteria

1. Running `plan` on a test folder makes **zero** changes in Drive or the sheet.
2. After `run --apply`, every source file is byte-identical and in its original location.
3. Each processable source has exactly one output per preset in its group, at exact target dimensions, under `max_kb` (or flagged).
4. All output names match the naming regex; no duplicates.
5. Master has one row per output with working links to both original and new files.
6. Re-running immediately creates **no** new files or rows.
7. Changing a source file and re-running creates `v02` outputs and marks `v01` rows `superseded`.
8. A file with an unrecognizable name lands in Review Queue; filling the row and re-running processes it.
9. Unit tests cover: name builder, metadata parser rules, alias lookup, crop math, compression loop.

## 9. Build order (milestones)

1. Local-only core: resize, compress, name builder, against a local folder. Tests.
2. Config + metadata parsing + Review Queue as a local CSV.
3. Drive integration (read sources, create sibling folders, upload).
4. Sheets integration (Master, lookup tabs, Review Queue, Run Log).
5. Idempotency, versioning, and recovery (`rebuild-sheet`).
6. *(Optional)* LLM-assisted metadata suggestions; scheduled runs.

## 10. Open questions for the owner

1. Real list of output sizes, formats, and file-size limits (per placement/network?).
2. Confirm source vs. target game meaning (5.2) and naming field order (5.6).
3. Are there more incentive types than `inc` / `noninc`?
4. Output folder: group by campaign first or by game first?
5. Who runs this — one person on demand, or on a schedule?
6. Initial list of games (codes + aliases) and active campaigns to seed the lookup tabs.
7. Any team naming patterns we already know, so parsing rules can be pre-written?
