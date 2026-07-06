#!/usr/bin/env python3
"""Pack plugin zip compatible with AstrBot v4.20.1 unzip (namelist[0] must be root dir)."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGE_NAME = "menstrual_cycle_companion"
STAGE = ROOT / STAGE_NAME
DIST = ROOT / "dist"
ZIP_PATH = DIST / f"{STAGE_NAME}.zip"

INCLUDE = [
    "main.py",
    "metadata.yaml",
    "_conf_schema.json",
    "requirements.txt",
    "README.md",
    "docs",
    "mcc",
    "pages",
]

REQUIRED_IN_MIDDLEWARE = (
    "sync_config_entries",
    "period_start_on",
    "apply_period_entry",
    "config_sync",
)


def stage_files() -> None:
    import shutil

    if DIST.exists():
        shutil.rmtree(DIST)
    STAGE.mkdir(parents=True)

    for item in INCLUDE:
        src = ROOT / item
        if not src.exists():
            raise FileNotFoundError(f"Missing required path: {item}")
        dest = STAGE / item
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)

    middleware = STAGE / "mcc" / "middleware.py"
    text = middleware.read_text(encoding="utf-8")
    for snippet in REQUIRED_IN_MIDDLEWARE:
        if snippet not in text:
            raise RuntimeError(f"mcc/middleware.py missing '{snippet}'")


def build_zip() -> None:
    root_prefix = f"{STAGE_NAME}/"
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # AstrBot updator uses namelist()[0] as the plugin root folder name.
        zf.writestr(root_prefix, "")

        for path in sorted(STAGE.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(STAGE).as_posix()
            arcname = f"{root_prefix}{rel}"
            zf.write(path, arcname)

    with zipfile.ZipFile(ZIP_PATH, "r") as zf:
        first = zf.namelist()[0]
        if first.replace("\\", "/") != root_prefix:
            raise RuntimeError(
                f"Zip first entry must be '{root_prefix}', got '{first}'"
            )


def main() -> int:
    stage_files()
    build_zip()
    print(f"Packed: {ZIP_PATH}")
    print("Zip layout (first entry is root folder):")
    print(f"  {STAGE_NAME}/")
    print(f"  {STAGE_NAME}/main.py")
    print(f"  {STAGE_NAME}/mcc/...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
