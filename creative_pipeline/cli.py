"""Command line: creative-pipeline plan | run [--apply] | review | status | init."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from .catalog import Catalog
from .config import ConfigError, load_config
from .pipeline import Pipeline

DEFAULT_CONFIG = "config.yaml"


def _config_path(args) -> str:
    return args.config or os.environ.get("CREATIVE_PIPELINE_CONFIG") or DEFAULT_CONFIG


def _add_run_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--folder", help="only this subfolder (relative to the source folder)")
    p.add_argument("--campaign", help="only files whose campaign is this slug")
    p.add_argument("--team", help="set the team for every file in this run")
    p.add_argument("--group", help="preset group to use (default: campaign's group, else 'default')")
    p.add_argument("--limit", type=int, help="process at most N new source files")
    p.add_argument("--plan-file", default="plan.csv", help="where to write the plan (default plan.csv)")
    p.add_argument("--verbose", "-v", action="store_true")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="creative-pipeline", description=__doc__)
    ap.add_argument("--config", "-c", help=f"config file (default: $CREATIVE_PIPELINE_CONFIG or {DEFAULT_CONFIG})")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    _add_run_flags(sub.add_parser("plan", help="dry run: show what would be created (changes nothing)"))
    run = sub.add_parser("run", help="process files (dry run unless --apply)")
    run.add_argument("--apply", action="store_true", help="actually write files and the catalog")
    _add_run_flags(run)
    sub.add_parser("review", help="list files waiting in the Review Queue")
    sub.add_parser("status", help="summary of the last run")
    miss = sub.add_parser("missing", help="list files that couldn't produce some sizes (e.g. no vertical)")
    miss.add_argument("--preset", help="only this size, e.g. vid-story-1080x1920")
    sub.add_parser("check", help="audit every output against the catalog and the rules")
    sb = sub.add_parser("sandbox", help="make a test folder full of sample files to try everything on")
    sb.add_argument("dest", nargs="?", default="~/Desktop/creative-pipeline-test")
    sb.add_argument("--step2", action="store_true",
                    help="simulate a team re-sending a file and someone uploading a copy")
    sb.add_argument("--no-video", action="store_true", help="skip sample videos")
    init = sub.add_parser("init", help="copy the example config here to get started")
    init.add_argument("dest", nargs="?", default=DEFAULT_CONFIG)

    args = ap.parse_args(argv)

    if args.cmd == "init":
        src = Path(__file__).resolve().parent.parent / "config.example.yaml"
        dest = Path(args.dest)
        if dest.exists():
            print(f"{dest} already exists; not overwriting.")
            return 1
        shutil.copy(src, dest)
        print(f"Wrote {dest}. Edit the folder paths at the top, then run: creative-pipeline plan")
        return 0

    if args.cmd == "sandbox":
        from . import sandbox
        dest = Path(args.dest).expanduser()
        if args.step2:
            changed = sandbox.step2(dest)
            print("Changed in the Inbox:\n  " + "\n  ".join(changed))
            print(f"\nNow run:  creative-pipeline -c \"{dest / 'config.yaml'}\" run --apply")
            return 0
        try:
            sandbox.build(dest, with_video=not args.no_video)
        except FileExistsError as e:
            print(e, file=sys.stderr)
            return 1
        if not args.no_video and not shutil.which("ffmpeg"):
            print("Note: ffmpeg not found, so no sample videos were made (brew install ffmpeg).")
        print(f"Sandbox ready in {dest}\n")
        print(f"  cd \"{dest}\"")
        print("  creative-pipeline plan            # look first, changes nothing")
        print("  creative-pipeline run --apply     # do it")
        print("  creative-pipeline check           # verify every output")
        print("\nThen follow TESTING.md for the rest of the steps.")
        return 0

    try:
        cfg = load_config(_config_path(args))
    except ConfigError as e:
        print(f"Config problem: {e}", file=sys.stderr)
        return 2

    if args.cmd in ("plan", "run"):
        apply = args.cmd == "run" and args.apply
        pipe = Pipeline(cfg, verbose=args.verbose)
        try:
            res = pipe.run(apply=apply, folder=args.folder, campaign=args.campaign, team=args.team,
                           group=args.group, limit=args.limit,
                           plan_csv=Path(args.plan_file) if args.plan_file else None)
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            return 2
        return 1 if res.errors else 0

    if args.cmd == "check":
        from .check import run_checks
        rep = run_checks(cfg)
        for w in rep.warnings:
            print(f"  NOTE  {w}")
        for f in rep.failures:
            print(f"  FAIL  {f}")
        print(f"\nChecked {rep.checked} outputs: "
              + ("all passed." if rep.ok else f"{len(rep.failures)} problem(s)."))
        return 0 if rep.ok else 1

    catalog = Catalog(cfg.catalog_path)
    if args.cmd == "review":
        if not catalog.review:
            print("Review Queue is empty.")
            return 0
        print(f"{len(catalog.review)} file(s) waiting in the Review Queue of {cfg.catalog_path}:\n")
        for r in catalog.review:
            need = r["missing_fields"] or "action (replace / keep / skip)"
            print(f"  {r['review_id']}  {r['original_path']}/{r['original_filename']}")
            print(f"      {r['reason']} — fill in: {need}")
            if r.get("suggestions"):
                print(f"      suggestions: {r['suggestions']}")
            if r.get("details"):
                print(f"      {r['details']}")
        print("\nFill in the columns in the sheet, save it, then run again.")
        return 0

    if args.cmd == "missing":
        superseded = {(r["original_path"], r["original_filename"], str(r["original_checksum"]))
                      for r in catalog.master if r["status"] == "superseded"}
        by_file: dict[str, list[str]] = {}
        for r in catalog.issues:
            if r["kind"] != "missing_size" or (args.preset and r["preset_id"] != args.preset):
                continue
            if (r["original_path"], r["original_filename"], str(r["original_checksum"])) in superseded:
                continue  # an older version; the current one may be fine
            by_file.setdefault(f"{r['original_path']}/{r['original_filename']}", []).append(r["details"])
        if not by_file:
            print("No missing sizes.")
            return 0
        print(f"{len(by_file)} file(s) are missing sizes:\n")
        for f, details in sorted(by_file.items()):
            print(f"  {f}")
            for d in details:
                print(f"      {d}")
        return 0

    if args.cmd == "status":
        runs = catalog.tabs["Run Log"]
        if not runs:
            print("No runs recorded yet.")
            return 0
        last = runs[-1]
        print(f"Last run {last['batch_id']} ({last['duration_s']}s): {last['new_outputs']} outputs, "
              f"{last['already_done']} already done, {last['review']} to review, "
              f"{last['skipped']} skipped, {last['errors']} errors, {last['over_limit']} over size limit, "
              f"{last.get('missing_sizes') or 0} sizes missing")
        active = sum(1 for r in catalog.master if r["status"] == "active")
        print(f"Catalog: {len(catalog.master)} outputs ({active} active), "
              f"{len(catalog.review)} waiting for review, {cfg.catalog_path}")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
