# creative-pipeline

Turns incoming creatives (images **and video**) into resized, compressed, consistently
named copies. It never touches the originals, and it records every file in one master
spreadsheet, so anyone can find an output from its original name, its new name or its tags.

```
Creatives/Inbox/...                 ← originals, never modified
Creatives/Inbox — Processed/...     ← outputs:  {campaign}/{source}_{target}/{preset}/
Creatives/Creative Asset Master.xlsx
```

Output names look like `DRQ_SPC_summer-sale-2026_inc_hero-shot_1080x1920_v01.jpg`.

**New here? Start with [TESTING.md](TESTING.md)**. It has a sandbox of sample files, so you
can try everything without touching real creatives. Teams sending files can use
[docs/intake-guide.md](docs/intake-guide.md).

See [docs/decisions.md](docs/decisions.md) for how v1 differs from the original
[spec](docs/creative-pipeline-spec.md).

## One-time setup (Mac)

1. Install [Homebrew](https://brew.sh) if you don't have it, then Python and ffmpeg:

   ```bash
   brew install python ffmpeg
   ```

2. Install [Google Drive for Desktop](https://www.google.com/drive/download/) and sign in.
   Your Drive appears in Finder under **Google Drive**. The real path is
   `~/Library/CloudStorage/GoogleDrive-<your account>/My Drive`.

3. Get the code and install it:

   ```bash
   git clone https://github.com/ryanuota-stack/claude.git creative-pipeline
   ```

   ```bash
   cd creative-pipeline && python3 -m venv .venv && source .venv/bin/activate && pip install -e .
   ```

4. Make your config and edit the paths at the top (`sources`, `catalog_path`):

   ```bash
   creative-pipeline init
   ```

   In Finder you can right-click a folder while holding Option and pick **Copy as Pathname**.

Next time, open Terminal and run `cd creative-pipeline && source .venv/bin/activate` first.

## Everyday use

```bash
creative-pipeline plan
```
A dry run: it shows what would be created and writes `plan.csv`. **Nothing changes.**

```bash
creative-pipeline run --apply
```
Does it for real.

```bash
creative-pipeline review
```
Lists files waiting for you in the **Review Queue** tab.

```bash
creative-pipeline status
```
Shows a summary of the last run.

```bash
creative-pipeline check
```
Audits every output: exact size, naming rules, size limits, and that originals are untouched.

```bash
creative-pipeline missing
```
Lists assets that couldn't get some sizes (e.g. no vertical).

Useful flags: `--folder TeamX` (one subfolder only), `--team teamx`, `--campaign summer-sale-2026`,
`--group compress-only` (no resizing, just compress + rename), `--limit 5`, `-v`.

### How files are understood

Each output name needs **source game, target game and campaign** (incentive is optional).
They're read from, in order:

1. what you typed in the **Review Queue** tab
2. the folder path, e.g. `Inbox/TeamX/Summer Sale/Dragon Quest to Space Colony/hero.png`
3. the file name, e.g. `DQ_to_SPC_summer-sale_incent_hero.mp4`
4. the **Games** and **Campaigns** tabs, which map nicknames to codes
   (`Dragon Quest`, `DQ` → `DRQ`)

If anything required is missing, the file is **not guessed at**. It goes to the Review Queue.
Fill in the blank columns, save the spreadsheet, and run again.

The team is the first folder under the Inbox (`Inbox/TeamX/...`).

### Duplicates and new versions

If a file has the same name as one already processed but different content, or the same
content under a new name, it goes to the Review Queue as `possible_duplicate`.
Set `action` to one of:

- `replace`: makes `v02` outputs and marks the `v01` rows `superseded`. Old files are kept.
- `keep`: treats it as a separate asset.
- `skip`: ignores it from now on.

### Size limits

Each preset has a size target (`max_kb` for images, `max_mb` for video). Quality is lowered
step by step until the file fits. If it can't fit without going below the quality floor
(JPEG q60 / video CRF 30), the file is still made but flagged **`over_size_limit`** with a
note saying it needs an override.

### Missing sizes

Sources are **never upscaled**. If a source is too small for a size, for example a 1920×1080
landscape video can't fill a 1080×1920 vertical without stretching, that size is **missing**
for that asset. The other sizes are still made. You'll see this in three places:

- the run summary: `MISSING SIZE  …/gameplay.mp4 — no vid-story-1080x1920: source 1920x1080 would need 1.78x upscaling`
- the `missing_sizes` column on that asset's Master rows, so you can filter for it
- the **Issues** tab, which you can also list with:

```bash
creative-pipeline missing --preset vid-story-1080x1920
```

If you do want stretching for a size, set `allow_upscale: true` on that preset. The output
is then made and flagged `upscaled`.

### The spreadsheet

| Tab | What it is |
|---|---|
| Master | one row per output: old + new name, links, size, quality, tags, status, flags |
| Review Queue | files waiting for you (missing info or possible duplicates) |
| Issues | missing sizes, skipped files (unsupported, skipped by you) and errors |
| Games / Campaigns | lookup tables you edit (codes, display names, aliases) |
| Presets | read-only copy of the sizes in `config.yaml` |
| Run Log | one row per run |

Close the spreadsheet before running with `--apply`. If it can't be saved, the rows are
kept in `~/.creative-pipeline/pending_rows.json` and written on the next run, so nothing
is lost from the catalog.

## Development

```bash
pip install -e '.[test]' && pytest
```
