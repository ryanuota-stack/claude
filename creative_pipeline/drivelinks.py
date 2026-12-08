"""Best-effort Google Drive links for files inside a Google Drive for Desktop folder.

Drive for Desktop tags each synced file with its Drive item ID in an extended attribute.
If the attribute isn't there (not a Drive folder, or not synced yet) we fall back to a
file:// link and fill in the Drive link on a later run.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

XATTR = "com.google.drivefs.item-id#S"


def drive_id(path: Path) -> str:
    try:
        if hasattr(os, "getxattr"):
            return os.getxattr(path, XATTR).decode("utf-8").strip()
        if sys.platform == "darwin":
            out = subprocess.run(["xattr", "-p", XATTR, str(path)], capture_output=True, text=True,
                                 timeout=5)
            return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""
    return ""


def link_for(path: Path, file_id: str = "") -> str:
    if file_id:
        return f"https://drive.google.com/file/d/{file_id}/view"
    return path.resolve().as_uri()
