#!/usr/bin/env python3
"""Prepare one PS2 ISO from a direct image, ZIP, RAR, or 7z download."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

MAX_ISO = 9_000_000_000
BLOCK = 8 * 1024 * 1024
BASE_ARGS = ["-sccUTF-8", "-spd", "-pPS2Apple-no-password"]


def iso_image(path: Path) -> bool:
    if path.stat().st_size < 17 * 2048 or path.stat().st_size % 2048:
        return False
    with path.open("rb") as stream:
        for sector in range(16, 64):
            stream.seek(sector * 2048)
            header = stream.read(7)
            if header == b"\x01CD001\x01":
                return True
            if header == b"\xffCD001\x01":
                break
    return False


def is_archive(path: Path) -> bool:
    with path.open("rb") as stream:
        magic = stream.read(8)
    return magic.startswith((
        b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08",
        b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07",
    ))


def find_7zip() -> str:
    for candidate in (shutil.which("7z"), shutil.which("7zz"),
                      str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe")):
        if candidate and Path(candidate).is_file():
            return candidate
    raise ValueError("7-Zip is required to open ZIP, RAR, and 7z archives.")


def find_member(tool: str, archive: Path, requested: str) -> tuple[str, int]:
    result = subprocess.run(
        [tool, "l", "-slt", "-ba", *BASE_ARGS, "--", str(archive)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise ValueError("7-Zip could not list the archive. Use a complete, non-password-protected archive.")
    candidates: list[tuple[str, int]] = []
    record: dict[str, str] = {}
    for line in [*result.stdout.splitlines(), ""]:
        if not line.strip():
            name = record.get("Path", "")
            size = record.get("Size", "")
            if (name.lower().endswith(".iso") and record.get("Folder") != "+"
                    and size.isascii() and size.isdecimal()
                    and not any(ord(c) < 32 for c in name)):
                candidates.append((name, int(size)))
            record = {}
        elif " = " in line:
            key, value = line.split(" = ", 1)
            record[key] = value
    return select_member(candidates, requested)


def select_member(candidates: list[tuple[str, int]], requested: str) -> tuple[str, int]:
    if requested:
        normalized = requested.replace("\\", "/").casefold()
        candidates = [entry for entry in candidates
                      if entry[0].replace("\\", "/").casefold() == normalized]
    if not candidates:
        raise ValueError("No matching .iso was found in the archive.")
    if len(candidates) != 1:
        names = "\n".join(repr(name) for name, _ in candidates[:20])
        raise ValueError(f"Multiple ISO images found. Supply the exact iso_member path:\n{names}")
    name, size = candidates[0]
    if not 17 * 2048 <= size <= MAX_ISO:
        raise ValueError("The selected ISO exceeds the 9 GB limit or is too small.")
    return name, size


def extract_one(tool: str, archive: Path, member: str, size: int, output: Path) -> None:
    # Stream only the selected member to our fixed filename, never create archive paths.
    if shutil.disk_usage(output.parent).free < size + 2 * 1024**3:
        raise ValueError("Not enough runner disk space for this ISO and the build.")
    written = 0
    with tempfile.TemporaryFile() as errors, output.open("xb") as target:
        with subprocess.Popen(
            [tool, "x", "-so", "-y", "-bsp0", *BASE_ARGS, "-i!" + member, "--", str(archive)],
            stdout=subprocess.PIPE, stderr=errors,
        ) as process:
            try:
                assert process.stdout is not None
                while chunk := process.stdout.read(BLOCK):
                    written += len(chunk)
                    if written > size or written > MAX_ISO:
                        raise ValueError("Extracted ISO exceeded its declared size.")
                    target.write(chunk)
                if process.wait() != 0 or written != size:
                    raise ValueError("ISO extraction failed or the archive is incomplete.")
            finally:
                if process.poll() is None:
                    process.kill()



def extract_zip(archive: Path, output: Path, requested: str) -> None:
    with zipfile.ZipFile(archive) as zipped:
        candidates = [(info.filename, info.file_size) for info in zipped.infolist()
                      if not info.is_dir() and info.filename.lower().endswith(".iso")
                      and not any(ord(c) < 32 for c in info.filename)]
        name, size = select_member(candidates, requested)
        if shutil.disk_usage(output.parent).free < size + 2 * 1024**3:
            raise ValueError("Not enough runner disk space for this ISO and the build.")
        print(f"Extracting {name!r} ({size / 1024**3:.2f} GiB)")
        written = 0
        with zipped.open(name) as source, output.open("xb") as target:
            while chunk := source.read(BLOCK):
                written += len(chunk)
                if written > size or written > MAX_ISO:
                    raise ValueError("Extracted ISO exceeded its declared size.")
                target.write(chunk)
        if written != size:
            raise ValueError("ZIP extraction failed or the archive is incomplete.")

def prepare(source: Path, output: Path, member: str) -> None:
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_ISO:
        raise ValueError("Download must be a non-empty file of at most 9 GB.")
    if output.exists():
        raise ValueError("The output ISO path already exists.")
    if iso_image(source):
        source.replace(output)
        print("Direct ISO detected; download reused without copying.")
        return
    if not is_archive(source):
        raise ValueError("Expected a PS2 ISO or a complete ZIP, RAR, or 7z archive.")
    try:
        if zipfile.is_zipfile(source):
            extract_zip(source, output, member)
        else:
            tool = find_7zip()
            name, size = find_member(tool, source, member)
            print(f"Extracting {name!r} ({size / 1024**3:.2f} GiB)")
            extract_one(tool, source, name, size, output)
        if not iso_image(output):
            raise ValueError("The extracted file is not a 2048-byte-sector ISO 9660 image.")
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    source.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--member", default="")
    args = parser.parse_args()
    start = time.monotonic()
    try:
        prepare(args.source, args.output, args.member)
    except (ValueError, OSError, zipfile.BadZipFile, RuntimeError) as error:
        parser.exit(1, f"ISO preparation failed: {error}\n")
    print(f"ISO ready in {time.monotonic() - start:.1f} seconds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
