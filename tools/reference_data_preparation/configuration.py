"""Settings for the one-time reference data preparation tool.

Everything that a person might reasonably want to change lives here or on the command line,
so that no value has to be edited inside the fetching or geometry code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# India's OpenStreetMap administrative levels are not applied consistently: the India wiki page
# places Block / Revenue Circle at admin_level 7, while several state pages place District at 5
# and Subdistrict at 6. The tool therefore searches a range of levels and decides by name and by
# containment rather than trusting a single level.
DISTRICT_ADMINISTRATIVE_LEVELS = (5, 6)
BLOCK_ADMINISTRATIVE_LEVELS = (6, 7, 8)

VILLAGE_PLACE_VALUES = ("village", "hamlet")

# OpenStreetMap tags that sometimes carry an official village code.
OFFICIAL_CODE_TAG_NAMES = (
    "ref:lgd",
    "census:code",
    "ref:census2011",
    "census_code",
    "ref:in:lgd",
)

HEALTH_FACILITY_TAG_FILTERS = (
    '["amenity"~"^(hospital|clinic|doctors|health_post|dispensary)$"]',
    '["healthcare"]',
)


@dataclass(frozen=True)
class StudyAreaConfiguration:
    """Which place on the map the tool prepares data for."""

    state_name: str = "Jharkhand"
    state_iso_code: str = "IN-JH"
    district_names: tuple[str, ...] = ("Ranchi", "Khunti")
    projected_coordinate_system: int = 32645  # UTM zone 45N, metres
    geographic_coordinate_system: int = 4326


@dataclass(frozen=True)
class PreparationConfiguration:
    """How the tool runs: endpoints, limits and where files are written."""

    study_area: StudyAreaConfiguration = field(default_factory=StudyAreaConfiguration)

    overpass_endpoint_url: str = "https://overpass-api.de/api/interpreter"
    overpass_timeout_seconds: int = 300
    overpass_maximum_attempts: int = 4
    overpass_retry_pause_seconds: float = 20.0
    request_user_agent: str = (
        "tb-village-prioritisation reference data preparation "
        "(one-time public data fetch; contact the project owner)"
    )

    villages_per_district: int = 100

    # Two village polygons count as neighbours when they come within this distance of each other,
    # measured in the projected coordinate system. A small tolerance absorbs rounding differences
    # that would otherwise make polygons sharing an edge appear not to touch.
    neighbour_touch_tolerance_metres: float = 1.0

    project_root: Path = Path(".")

    @property
    def cache_folder(self) -> Path:
        return self.project_root / "data" / "reference_cache"

    @property
    def village_master_folder(self) -> Path:
        return self.project_root / "data" / "source_drops" / "village_master"

    @property
    def health_facility_folder(self) -> Path:
        return self.project_root / "data" / "source_drops" / "health_facilities"

    @property
    def source_record_path(self) -> Path:
        return self.project_root / "docs" / "reference_data_sources.md"


class SourceUnavailableError(RuntimeError):
    """A required public data source could not be reached or returned nothing usable.

    The specification says to stop and report rather than invent village names, so every
    fetching step raises this instead of falling back to made-up data.
    """
