# Decisions (v1) — overrides to the spec

Answers from the owner, and what the build does as a result. Where this file and
`creative-pipeline-spec.md` disagree, this file wins.

| # | Topic | Decision |
|---|---|---|
| 1 | Where it runs | Python CLI on the owner's Mac. Not an artifact: video needs ffmpeg and local files. |
| 2 | Drive access | **Google Drive for Desktop** folder, read/written as local files. Everything is owned by the owner's account; no Google API credentials or service account. |
| 3 | Output location | Sibling folder `<Inbox> — Processed` by default; any folder (e.g. `~/Downloads/...`) via `output:` in config. |
| 4 | Catalog | One `.xlsx` file ("Creative Asset Master") with tabs Master, Review Queue, Issues, Games, Campaigns, Presets, Run Log. Can live in Drive. A live Google Sheet is a later option. |
| 5 | Media | **Video is in scope** (mp4/mov/m4v/webm in → H.264 mp4 out). Most inputs are PNG and MP4. Animated images are skipped. |
| 6 | Resizing | Needed: incoming sizes ≠ wanted sizes. Presets without width/height compress + rename at the original size (`compress-only` group). |
| 7 | Size limits | Per preset (`max_kb` / `max_mb`), depends on the ask. If the limit can't be met at the lowest acceptable quality (JPEG/WebP q60, video CRF 30), the output is still made and flagged `over_size_limit` with a note that it needs an override. |
| 8 | Status vs flags | `status` = `active` / `superseded` only. Problems go in `flags` (`over_size_limit`, `upscaled`). Skips and errors (no output file) go to the **Issues** tab. |
| 9 | Changed / re-uploaded files | Same name + different content, or same content under a new name, is treated as a **possible duplicate** and goes to the Review Queue with `action` = `replace` (new version vN+1, old rows superseded, old files kept) / `keep` (separate asset) / `skip`. Nothing is versioned without that decision. |
| 10 | Manual metadata on new versions | Carried over from the previous version's Master rows, so a replaced file doesn't need re-entering. |
| 11 | rebuild-sheet | Dropped for v1. The original file name is on every Master row (searchable), and is also embedded in each output's file comment. |
| 12 | Focal point | Centre by default. Optional `focal_x` / `focal_y` (0–1) in the Review Queue row. |
| 13 | Team | First folder under the Inbox (`Inbox/<team>/...`), or `--team` per run. |
| 14 | Incentive | Optional field (`inc` / `noninc`); dropped from the name when unknown. |
| 15 | Transparent PNG → JPG | Flattened onto white (or the preset's `pad_color`). |
| 16 | Drive links | Read from Drive for Desktop's file ID attribute when present; otherwise a `file://` link that is upgraded to a Drive link on a later run once synced. |
| 17 | Too-small sources | Never upscaled. The size is recorded as **missing** for that asset (run summary, `missing_sizes` column on Master, Issues tab, `creative-pipeline missing`); other sizes are still made. |

Still open (owner will fill in later): real preset sizes/limits, the Games and Campaigns lists,
team naming patterns.
