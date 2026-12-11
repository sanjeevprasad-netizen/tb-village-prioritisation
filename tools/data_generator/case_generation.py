"""Generating individual TB cases: background notifications and four planted clusters.

Background cases follow each village's hidden risk and are scattered inside its boundary. The
planted clusters are tight groups added on top, and the file recording which case belongs to
which cluster is the answer key the spatial tests measure detection against. The pipeline never
reads that file.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy
from shapely.geometry import Point
from shapely.strtree import STRtree

from .configuration import GenerationConfiguration
from .village_context import VillageContext

CASE_NAMESPACE = uuid.UUID("4f6b0f4e-0b3e-4a3a-9a0a-9f3b1c2d4e5f")


@dataclass
class GeneratedCase:
    case_identifier: str
    village_code: str
    notified_date: date
    longitude: float
    latitude: float
    planted_cluster_number: int | None = None


@dataclass
class CaseCollection:
    cases: list[GeneratedCase] = field(default_factory=list)

    def counts_by_village_and_month(self) -> dict[tuple[str, date], int]:
        counts: dict[tuple[str, date], int] = {}
        for case in self.cases:
            key = (case.village_code, _first_of_month(case.notified_date))
            counts[key] = counts.get(key, 0) + 1
        return counts


def _first_of_month(day: date) -> date:
    return date(day.year, day.month, 1)


def _days_in_month(month_start: date) -> int:
    next_month = (
        date(month_start.year + 1, 1, 1)
        if month_start.month == 12
        else date(month_start.year, month_start.month + 1, 1)
    )
    return (next_month - month_start).days


def _deterministic_case_identifier(village_code: str, month_start: date, sequence: int) -> str:
    """A UUID derived from the case's own details, so the same seed gives the same identifiers."""
    return str(uuid.uuid5(CASE_NAMESPACE, f"{village_code}|{month_start.isoformat()}|{sequence}"))


def random_points_in_polygon(
    polygon, count: int, random_generator: numpy.random.Generator
) -> list[Point]:
    """Draw points uniformly inside a polygon by sampling its bounding box and rejecting misses."""
    if count <= 0:
        return []
    minimum_x, minimum_y, maximum_x, maximum_y = polygon.bounds
    collected: list[Point] = []
    attempts = 0
    maximum_attempts = max(1000, count * 200)
    while len(collected) < count and attempts < maximum_attempts:
        batch_size = max(count - len(collected), 16)
        sample_x = random_generator.uniform(minimum_x, maximum_x, batch_size)
        sample_y = random_generator.uniform(minimum_y, maximum_y, batch_size)
        for x_value, y_value in zip(sample_x, sample_y):
            candidate = Point(float(x_value), float(y_value))
            if polygon.contains(candidate):
                collected.append(candidate)
                if len(collected) == count:
                    break
        attempts += batch_size
    while len(collected) < count:
        # A polygon so thin that rejection sampling keeps missing: fall back to a point that is
        # certainly inside it, rather than losing the case.
        collected.append(polygon.representative_point())
    return collected


def reporting_months(end_month: date, month_count: int) -> list[date]:
    """The months to generate, oldest first, ending at end_month."""
    months: list[date] = []
    year, month = end_month.year, end_month.month
    for _ in range(month_count):
        months.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(months))


def generate_background_cases(
    context: VillageContext,
    configuration: GenerationConfiguration,
    months: list[date],
    random_generator: numpy.random.Generator,
) -> CaseCollection:
    """Draw each village's monthly case count and place every case inside its boundary."""
    case_settings = configuration.cases
    populations = context.populations
    expected_per_month = (
        populations
        / 1000.0
        * case_settings.state_confirmed_rate_per_thousand_per_year
        / 12.0
        * numpy.exp(case_settings.hidden_risk_effect_on_case_rate * context.hidden_risk)
    )

    shape = case_settings.negative_binomial_shape
    collection = CaseCollection()
    geometries = list(context.frame.geometry)
    village_codes = context.village_codes

    for month_start in months:
        day_count = _days_in_month(month_start)
        for position, village_code in enumerate(village_codes):
            mean_count = float(expected_per_month[position])
            # A negative binomial with this shape has the wanted mean and realistic spread.
            success_probability = shape / (shape + mean_count) if mean_count > 0 else 1.0
            case_count = int(random_generator.negative_binomial(shape, success_probability))
            if case_count == 0:
                continue
            points = random_points_in_polygon(geometries[position], case_count, random_generator)
            day_offsets = random_generator.integers(0, day_count, case_count)
            for sequence, (point, day_offset) in enumerate(zip(points, day_offsets)):
                longitude, latitude = context.to_longitude_latitude(point)
                collection.cases.append(
                    GeneratedCase(
                        case_identifier=_deterministic_case_identifier(
                            village_code, month_start, sequence
                        ),
                        village_code=village_code,
                        notified_date=month_start + timedelta(days=int(day_offset)),
                        longitude=longitude,
                        latitude=latitude,
                    )
                )
    return collection


def choose_planted_cluster_villages(
    context: VillageContext, configuration: GenerationConfiguration
) -> list[int]:
    """Pick four villages, two per district, each at least the minimum distance from the others.

    Villages are considered in code order and the first that is far enough from those already
    chosen is taken, so the choice is the same on every run.
    """
    settings = configuration.planted_clusters
    frame = context.frame
    chosen_positions: list[int] = []
    chosen_points: list[Point] = []

    for district_name in sorted(set(frame["district_name"])):
        wanted_in_district = len(settings.case_counts) // 2
        taken_in_district = 0
        district_positions = [
            position
            for position, name in enumerate(frame["district_name"])
            if name == district_name
        ]
        # Larger villages first, so a cluster has room and a population to belong to.
        district_positions.sort(
            key=lambda position: (-float(frame["population"].iloc[position]),
                                  str(frame["village_code"].iloc[position]))
        )
        for position in district_positions:
            if taken_in_district >= wanted_in_district:
                break
            candidate_point = frame["centre_point"].iloc[position]
            if any(
                candidate_point.distance(existing) < settings.minimum_separation_metres
                for existing in chosen_points
            ):
                continue
            chosen_positions.append(position)
            chosen_points.append(candidate_point)
            taken_in_district += 1

    if len(chosen_positions) < len(settings.case_counts):
        raise ValueError(
            f"Only {len(chosen_positions)} villages are far enough apart to hold "
            f"{len(settings.case_counts)} planted clusters at least "
            f"{settings.minimum_separation_metres / 1000:.0f} km apart."
        )
    return chosen_positions


def generate_planted_clusters(
    context: VillageContext,
    configuration: GenerationConfiguration,
    months: list[date],
    random_generator: numpy.random.Generator,
) -> list[GeneratedCase]:
    """Add four tight groups of cases, which the clustering and hotspot tests must find."""
    settings = configuration.planted_clusters
    chosen_positions = choose_planted_cluster_villages(context, configuration)
    recent_months = months[-settings.within_last_months :]

    study_area_geometries = list(context.frame.geometry)
    study_area_index = STRtree(study_area_geometries)
    village_codes = context.village_codes

    planted_cases: list[GeneratedCase] = []
    for cluster_number, (position, case_count) in enumerate(
        zip(chosen_positions, settings.case_counts), start=1
    ):
        village_polygon = study_area_geometries[position]
        centre_point = random_points_in_polygon(village_polygon, 1, random_generator)[0]
        spread_metres = float(
            random_generator.uniform(settings.spread_metres_lowest, settings.spread_metres_highest)
        )

        placed = 0
        attempts = 0
        while placed < case_count and attempts < case_count * 200:
            attempts += 1
            offset_x, offset_y = random_generator.normal(0.0, spread_metres, 2)
            candidate = Point(centre_point.x + offset_x, centre_point.y + offset_y)
            containing_positions = [
                int(candidate_position)
                for candidate_position in study_area_index.query(candidate)
                if study_area_geometries[int(candidate_position)].contains(candidate)
            ]
            if not containing_positions:
                # Outside every study village: the pipeline would reject it, so try again.
                continue
            containing_position = containing_positions[0]
            month_start = recent_months[int(random_generator.integers(0, len(recent_months)))]
            day_offset = int(random_generator.integers(0, _days_in_month(month_start)))
            longitude, latitude = context.to_longitude_latitude(candidate)
            planted_cases.append(
                GeneratedCase(
                    case_identifier=_deterministic_case_identifier(
                        f"PLANTED{cluster_number}", month_start, placed
                    ),
                    village_code=village_codes[containing_position],
                    notified_date=month_start + timedelta(days=day_offset),
                    longitude=longitude,
                    latitude=latitude,
                    planted_cluster_number=cluster_number,
                )
            )
            placed += 1

        if placed < case_count:
            raise ValueError(
                f"Only {placed} of {case_count} cases could be placed for planted cluster "
                f"{cluster_number}; its village may be too small for the chosen spread."
            )
    return planted_cases
