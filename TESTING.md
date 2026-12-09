# Testing the pipeline

Work through four phases, from fake files on your Mac to real files in Drive. Nothing in
phases 1–3 touches real creatives. Each phase takes about 10–20 minutes.

Setup first: follow **One-time setup (Mac)** in the [README](README.md).

---

## Phase 1: sandbox on your Mac (fake files)

Create a test folder full of sample files:

```bash
creative-pipeline sandbox ~/Desktop/creative-pipeline-test
```

```bash
cd ~/Desktop/creative-pipeline-test
```

Look at the plan first. It changes nothing:

```bash
creative-pipeline plan
```

Then do it for real, and verify the results:

```bash
creative-pipeline run --apply
```

```bash
creative-pipeline check
```

`check` should end with **"all passed"**. Then open `Creatives/2 Processed` in Finder and
`Creatives/Creative Asset Master.xlsx` in Excel or Numbers, and tick through this list.

Every sample image is a test card: a grid, a red cross-hair in the centre and a yellow
border. If the cross is in the middle of an output, the crop is centred. If a yellow edge
is missing, that side was cropped.

| # | Sample (in `1 Inbox/`) | What should happen | ✓ |
|---|---|---|---|
| 01 | `TeamA/Summer Sale/Dragon Quest to Space Colony/Hero Shot INCENT.png` (4000×4000) | 3 images named `DRQ_SPC_summer-sale-2026_inc_hero-shot_<size>_v01.jpg`. Games and campaign come from the folders, `inc` from the file name. Cross centred. | ☐ |
| 02 | `…/gameplay 01.mp4` (landscape 1920×1080) | Square + landscape videos made. **Vertical missing** (`missing_sizes` column, Issues tab). | ☐ |
| 03 | `…/Vertical Trailer.mp4` (1080×1920) | Square + vertical made. **Landscape missing**. | ☐ |
| 04 | `…/Logo Transparent.png` | JPG outputs with the transparent area turned **white**. | ☐ |
| 05 | `…/tiny icon.png` (300×300) | **Nothing made.** All 3 sizes listed as missing (never stretched). | ☐ |
| 06 | `TeamB/DQ_to_SPC_summersale_non-inc_banner art.jpg` | Everything read from the file name: `DRQ_SPC_summer-sale-2026_noninc_banner-art_…`. Vertical missing (too short). | ☐ |
| 07 | `TeamB/final_v3_FINAL.jpg` | **Not processed.** Waiting in the **Review Queue** tab (nothing to go on). | ☐ |
| 08 | `TeamB/Holiday/FT to DQ/Pôster Ünïcode #1!.png` | Odd characters cleaned: `FRM_DRQ_holiday-2026_poster-unicode-1_…`. Aliases worked (`FT` → `FRM`, `Holiday` → `holiday-2026`). | ☐ |
| 09 | `TeamB/Holiday/FT to DQ/really long … .jpg` | Names cut to ≤150 characters, **same descriptor on every size**. | ☐ |
| 10 | `TeamC/…/Hero Shot INCENT.png` (same name as 01, other team) | No clash: becomes `hero-shot-02`. Team column says `teamc`. | ☐ |
| 11 | `TeamC/layers.psd` | Skipped as unsupported (Issues tab). | ☐ |
| – | `1 Inbox` folder | **Unchanged.** Same files, same names. | ☐ |
| – | Run `creative-pipeline run --apply` again | `Created 0 outputs`. Nothing new in the folder or spreadsheet. | ☐ |

### Phase 1b: review, duplicates and versions

1. **Fill in the Review Queue.** In the spreadsheet's Review Queue tab, on the
   `final_v3_FINAL.jpg` row, type `FT`, `DQ`, `holiday` and `Final Hero` into
   source_game, target_game, campaign and descriptor. Save and close the spreadsheet, then:

   ```bash
   creative-pipeline run --apply
   ```

   ☐ It becomes `FRM_DRQ_holiday-2026_final-hero_…_v01.jpg`, and its row leaves the queue.

2. **Simulate a team re-sending a file, and someone uploading a copy:**

   ```bash
   creative-pipeline sandbox . --step2
   ```

   ```bash
   creative-pipeline run --apply
   ```

   ☐ Both land in the Review Queue as `possible_duplicate`. The changed Hero Shot is
   pre-filled with its old details.

3. In the Review Queue, set `action` to `replace` on Hero Shot and `skip` on
   `banner copy.jpg`. Save, close, run again.

   ☐ Hero Shot gets `…_v02.jpg` files, and its v01 rows are marked `superseded`.
   The v01 files are still in the folder.<br>
   ☐ `banner copy.jpg` makes nothing and doesn't come back on later runs.

4. Run `creative-pipeline check` again. It should still say **all passed**.

To start over at any point, delete `~/Desktop/creative-pipeline-test` and run the
sandbox command again.

---

## Phase 2: try your own conventions

This is where you settle the naming and formatting. Edit
`~/Desktop/creative-pipeline-test/config.yaml`, delete the `Creatives` folder, run
`creative-pipeline sandbox ~/Desktop/creative-pipeline-test-2`, copy your edited
`config.yaml` over the new one, and run again. Things to try:

| Want to test | Change in config.yaml |
|---|---|
| Different field order in names | `naming.template` |
| Group folders by game instead of campaign | `output_path_template: "{source_game}_{target_game}/{campaign}/{preset_id}"` |
| Your real sizes and size limits | `presets` (`width`, `height`, `max_kb` / `max_mb`) |
| A size that adds bars instead of cropping | `fit: contain` on that preset |
| Compress + rename only, no resizing | `creative-pipeline run --apply --group compress-only` |
| Add a game or campaign alias | The **Games** / **Campaigns** tabs in the spreadsheet (no config change) |
| Over-size flag | Set a tiny `max_kb` (e.g. `5`) and check the row is flagged `over_size_limit` |

☐ Naming template agreed · ☐ folder layout agreed · ☐ real sizes and limits entered

---

## Phase 3: sandbox inside Google Drive

Same as phase 1, but inside Drive, to check that syncing and links work. Use the path from
Finder (Option + right-click the folder → **Copy as Pathname**):

```bash
creative-pipeline sandbox "/Users/<you>/Library/CloudStorage/GoogleDrive-<account>/My Drive/Pipeline Test"
```

Then `cd` into it and run `plan`, `run --apply` and `check`, as before.

☐ Outputs appear in Drive on the web.<br>
☐ After Drive has synced, run once more. The `new_link` / `original_link` columns switch
from `file://…` to `https://drive.google.com/…` links that open the right files.

---

## Phase 4: real files (copies)

**Don't point it at the real Inbox yet.** Copy 10–20 real creatives into a test Inbox,
including some messy ones: bad names, duplicates, small files and long videos.

1. Create the folders `My Drive/Pipeline Real Test/1 Inbox/<Team>/<Campaign>/<Source> to <Target>/`
   and drop in the copies.
2. Copy your phase 2 `config.yaml` next to it and point `sources`, `output` and `catalog_path` at it.
3. Fill in the real **Games** and **Campaigns** tabs. On the first run they're created from
   the `games:` / `campaigns:` lists in config, or you can add them in the spreadsheet afterwards.
4. Run `plan` and read `plan.csv`. Does every proposed name look right?
5. Run `run --apply`, then `check`, then watch real videos at full size to judge quality.

☐ Names correct for real files · ☐ video quality acceptable · ☐ file sizes under limits
(or flagged) · ☐ processing time OK for a typical batch

### Test the handoff to the creative tool
Give the person running the creative tool the `2 Processed` folder and the spreadsheet.

☐ Their tool can find and read the files in that layout.<br>
☐ If it reads metadata from the names, it can split them on `_`: field 1 = source game,
2 = target game, 3 = campaign, then incentive (when present), descriptor, size, version.<br>
☐ They only pick up `active` rows and the latest version.

When every box is ticked, point `sources` at the real Inbox.
