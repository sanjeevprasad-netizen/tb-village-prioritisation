"""Finding the files waiting to be loaded, and deciding which of them are new.

A file is identified by its name together with the checksum of its contents. That pair is what
makes re-running safe: the same file dropped twice is loaded once, while a corrected file with
the same name has a different checksum and is treated as new work.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# Which folder holds which source, and what its file names have to look like.
SOURCE_FOLDER_NAMES = {
    "village_master": "village_master",
    "health_facilities": "health_facilities",
    "indicators_monthly": "indicators_monthly",
    "cases_monthly": "cases_monthly",
}

FILE_NAME_PATTERNS = {
    "village_master": re.compile(r"^village_master\.csv$"),
    "village_boundaries": re.compile(r"^village_boundaries\.geojson$"),
    "block_boundaries": re.compile(r"^block_boundaries\.geojson$"),
    "district_boundaries": re.compile(r"^district_boundaries\.geojson$"),
    "health_facilities": re.compile(r"^health_facilities\.csv$"),
    "indicators_monthly": re.compile(r"^indicators_(\d{4})_(\d{2})\.csv$"),
    "cases_monthly": re.compile(r"^cases_(\d{4})_(\d{2})\.csv$"),
}


@dataclass(frozen=True)
class DiscoveredFile:
    source_name: str
    path: Path
    checksum: str
    reporting_month: date | None

    @property
    def file_name(self) -> str:
        return self.path.name


def compute_checksum(path: Path) -> str:
    """Return a checksum of the file's contents, read in blocks so large files are not held whole."""
    digest = hashlib.sha256()
    with path.open("rb") as file_object:
        for block in iter(lambda: file_object.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def reporting_month_from_file_name(source_name: str, file_name: str) -> date | None:
    """Return the month a monthly file is for, taken from its name."""
    pattern = FILE_NAME_PATTERNS.get(source_name)
    if pattern is None:
        return None
    match = pattern.match(file_name)
    if match is None or not match.groups():
        return None
    return date(int(match.group(1)), int(match.group(2)), 1)


def source_name_for_file(path: Path) -> str | None:
    """Work out which source a file belongs to, from its folder and its name."""
    folder_name = path.parent.name
    candidate_names = []
    if folder_name == "village_master":
        candidate_names = [
            "village_master", "village_boundaries", "block_boundaries", "district_boundaries",
        ]
    elif folder_name in SOURCE_FOLDER_NAMES:
        candidate_names = [folder_name]

    for source_name in candidate_names:
        if FILE_NAME_PATTERNS[source_name].match(path.name):
            return source_name
    return None


def discover_files(source_drop_folder: Path) -> tuple[list[DiscoveredFile], list[tuple[Path, str]]]:
    """Return the files that can be loaded, and the ones whose names do not fit any pattern.

    A file with an unexpected name is reported rather than ignored: silently skipping it would
    mean a month of data quietly never arriving.
    """
    discovered: list[DiscoveredFile] = []
    unrecognised: list[tuple[Path, str]] = []

    for folder_name in SOURCE_FOLDER_NAMES.values():
        folder = source_drop_folder / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file() or path.name.startswith("."):
                continue
            source_name = source_name_for_file(path)
            if source_name is None:
                unrecognised.append(
                    (path, f"the file name '{path.name}' does not match any expected pattern")
                )
                continue
            discovered.append(
                DiscoveredFile(
                    source_name=source_name,
                    path=path,
                    checksum=compute_checksum(path),
                    reporting_month=reporting_month_from_file_name(source_name, path.name),
                )
            )
    return discovered, unrecognised


def select_files_not_yet_loaded(
    discovered_files: list[DiscoveredFile],
    already_loaded: set[tuple[str, str, str]],
) -> list[DiscoveredFile]:
    """Keep only files whose name and checksum are not already in the file load log."""
    return [
        discovered_file
        for discovered_file in discovered_files
        if (discovered_file.source_name, discovered_file.file_name, discovered_file.checksum)
        not in already_loaded
    ]
