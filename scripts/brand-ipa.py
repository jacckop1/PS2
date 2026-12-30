#!/usr/bin/env python3
"""Set the display name and bundle identifier in an unsigned PS2Apple IPA."""
from __future__ import annotations

import argparse
import os
import plistlib
import re
import tempfile
import zipfile
from pathlib import Path

BUNDLE_ID = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def brand_ipa(source: Path, app_name: str, bundle_id: str, output_dir: Path) -> Path:
    app_name = app_name.strip()
    bundle_id = bundle_id.strip()
    if not app_name or len(app_name) > 100 or any(ord(char) < 32 for char in app_name):
        raise ValueError("App name must be 1–100 characters and contain no control characters.")
    if len(bundle_id) > 255 or not BUNDLE_ID.fullmatch(bundle_id):
        raise ValueError("Bundle ID must use reverse-DNS form, such as com.example.ps2.game.")
    if not source.is_file() or source.suffix.lower() != ".ipa":
        raise ValueError("Input must be a generated .ipa file.")

    output_dir.mkdir(parents=True, exist_ok=True)
    file_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", app_name).strip(" .")[:120] or "PS2Game"
    short_name = re.sub(r"[^A-Za-z0-9._-]+", "-", app_name).strip(".-_")[:16] or "PS2Game"
    target = output_dir / f"{file_stem}.ipa"
    fd, temporary_name = tempfile.mkstemp(prefix=".ipa-brand-", suffix=".partial", dir=output_dir)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(source, "r") as original:
            candidates = [
                item.filename for item in original.infolist()
                if item.filename.startswith("Payload/") and item.filename.endswith(".app/Info.plist")
            ]
            if len(candidates) != 1:
                raise ValueError("Expected exactly one app Info.plist inside Payload/.")
            plist_path = candidates[0]
            metadata = plistlib.loads(original.read(plist_path))
            if not isinstance(metadata, dict):
                raise ValueError("The app Info.plist is malformed.")
            metadata["CFBundleDisplayName"] = app_name
            metadata["CFBundleName"] = short_name
            metadata["CFBundleIdentifier"] = bundle_id
            replacement = plistlib.dumps(metadata, fmt=plistlib.FMT_BINARY, sort_keys=False)

            with zipfile.ZipFile(temporary, "w", allowZip64=True) as branded:
                for entry in original.infolist():
                    content = replacement if entry.filename == plist_path else original.read(entry.filename)
                    branded.writestr(entry, content)

        with zipfile.ZipFile(temporary, "r") as branded:
            damaged = branded.testzip()
            if damaged:
                raise ValueError(f"IPA archive verification failed at {damaged}.")
            check = plistlib.loads(branded.read(plist_path))
            if (check.get("CFBundleIdentifier") != bundle_id
                    or check.get("CFBundleDisplayName") != app_name):
                raise ValueError("The IPA metadata did not retain the requested app identity.")

        os.replace(temporary, target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ipa", required=True, type=Path)
    parser.add_argument("--app-name", required=True)
    parser.add_argument("--bundle-id", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(brand_ipa(args.ipa, args.app_name, args.bundle_id, args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
