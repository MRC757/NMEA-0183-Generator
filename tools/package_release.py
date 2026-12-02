"""
tools/package_release.py
Check version numbers agree and zip the PyInstaller build for release.

Usage (after `python -m PyInstaller nmea_tool.spec --clean --noconfirm`):
    python tools/package_release.py                 # zip dist/NMEA_Tool
    python tools/package_release.py --tag v1.2.0    # also check the git tag
    python tools/package_release.py --check-only    # just compare versions

The zip is written as dist/NMEA_Tool_v<version>_Windows_x64.zip with
forward-slash paths (portable to any unzip tool). When run on GitHub
Actions, the zip path and version are written to $GITHUB_OUTPUT.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def app_version() -> str:
    """Version from main.py (setApplicationVersion)."""
    text = open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
    m = re.search(r'setApplicationVersion\("([^"]+)"\)', text)
    if not m:
        sys.exit("main.py: setApplicationVersion(...) not found")
    return m.group(1)


def resource_version() -> str:
    """Version from version_info.txt (FileVersion), as major.minor.patch."""
    text = open(os.path.join(ROOT, "version_info.txt"), encoding="utf-8").read()
    m = re.search(r"FileVersion',\s*u'([\d.]+)'", text)
    if not m:
        sys.exit("version_info.txt: FileVersion not found")
    return ".".join(m.group(1).split(".")[:3])


def check_versions(tag: str | None) -> str:
    version = app_version()
    res = resource_version()
    problems = []
    if res != version:
        problems.append(f"version_info.txt says {res} but main.py says {version}")
    if tag and tag.lstrip("v") != version:
        problems.append(f"tag {tag} doesn't match the app version {version}")
    if problems:
        sys.exit("Version mismatch:\n  " + "\n  ".join(problems)
                 + "\nBump main.py and version_info.txt together, then tag v<version>.")
    return version


def make_zip(version: str) -> str:
    src = os.path.join(ROOT, "dist", "NMEA_Tool")
    if not os.path.isfile(os.path.join(src, "NMEA_Tool.exe")):
        sys.exit(f"No build found at {src}; run PyInstaller first.")
    out = os.path.join(ROOT, "dist", f"NMEA_Tool_v{version}_Windows_x64.zip")
    if os.path.exists(out):
        os.remove(out)
    base = os.path.dirname(src)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, _dirs, files in os.walk(src):
            for f in sorted(files):
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, base).replace(os.sep, "/"))
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
        if bad:
            sys.exit(f"Zip check failed at {bad}")
        names = z.namelist()
    for required in ("NMEA_Tool/NMEA_Tool.exe", "NMEA_Tool/_internal/LICENSE",
                     "NMEA_Tool/_internal/resources/map/north_america.bin"):
        if required not in names:
            sys.exit(f"Zip is missing {required}")
    print(f"Wrote {out} ({os.path.getsize(out) / 2**20:.1f} MB, {len(names)} files)")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Check versions and zip the build for release.")
    ap.add_argument("--tag", help="git tag being released, e.g. v1.2.0")
    ap.add_argument("--check-only", action="store_true", help="only compare versions")
    args = ap.parse_args()
    version = check_versions(args.tag)
    print(f"Version {version} (main.py and version_info.txt agree)")
    zip_path = None if args.check_only else make_zip(version)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"version={version}\n")
            if zip_path:
                f.write(f"zip={zip_path}\n")


if __name__ == "__main__":
    main()
