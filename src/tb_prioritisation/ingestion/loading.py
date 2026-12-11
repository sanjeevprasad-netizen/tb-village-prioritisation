"""Loading files into bronze exactly as received, then into silver once they have been checked.

Every statement here is written so that running it twice leaves the same database state. Bronze
inserts are keyed by the file load they came from, and silver writes are upserts, so a month that
is restated simply overwrites itself.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas

BRONZE_TABLE_FOR_SOURCE = {
    "village_master": "bronze.village_master_file_row",
    "health_facilities": "bronze.health_facility_file_row",
    "indicators_monthly": "bronze.village_measure_monthly_file_row",
    "cases_monthly": "bronze.tuberculosis_case_file_row",
}

BRONZE_COLUMNS_FOR_SOURCE = {
    "village_master": (
        "village_code", "village_name", "block_code", "block_name", "district_code",
        "district_name", "state_name", "population", "household_count",
        "scheduled_tribe_population_percentage", "scheduled_caste_population_percentage",
        "population_is_estimated", "latitude", "longitude", "boundary_source",
    ),
    "health_facilities": (
        "facility_name", "facility_type", "openstreetmap_identifier", "latitude", "longitude",
    ),
    "indicators_monthly": (
        "village_code", "reporting_month", "measure_code", "measure_value", "as_of_date",
    ),
    "cases_monthly": ("case_identifier", "notified_date", "latitude", "longitude"),
}

# Builds a valid MultiPolygon in EPSG:4326 from GeoJSON text, repairing it if it is broken.
_MULTIPOLYGON_FROM_GEOJSON = (
    "ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_GeomFromGeoJSON(%s)), 3))::"
    "geometry(MultiPolygon, 4326)"
)


# --- the file load log -------------------------------------------------------------------------

def start_file_load(
    connection, source_name: str, source_file_name: str, file_checksum: str, total_row_count: int
) -> int:
    """Record that a file is being loaded, and return its identifier."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO operations.file_load_log
                (source_name, source_file_name, file_checksum, total_row_count, load_status)
            VALUES (%s, %s, %s, %s, 'LOADED')
            ON CONFLICT (source_name, source_file_name, file_checksum)
            DO UPDATE SET loaded_at = now()
            RETURNING file_load_identifier
            """,
            (source_name, source_file_name, file_checksum, total_row_count),
        )
        return int(cursor.fetchone()[0])


def finish_file_load(
    connection, file_load_identifier: int, loaded_row_count: int, rejected_row_count: int
) -> None:
    load_status = (
        "LOADED"
        if rejected_row_count == 0
        else ("QUARANTINED" if loaded_row_count == 0 else "PARTIALLY_LOADED")
    )
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE operations.file_load_log
            SET loaded_row_count = %s, rejected_row_count = %s, load_status = %s
            WHERE file_load_identifier = %s
            """,
            (loaded_row_count, rejected_row_count, load_status, file_load_identifier),
        )


def already_loaded_files(connection) -> set[tuple[str, str, str]]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT source_name, source_file_name, file_checksum
            FROM operations.file_load_log
            WHERE load_status <> 'QUARANTINED'
            """
        )
        return {(str(a), str(b), str(c)) for a, b, c in cursor.fetchall()}


def update_watermark(connection, source_name: str, reporting_month: date | None) -> None:
    if reporting_month is None:
        return
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO operations.load_watermark (source_name, latest_reporting_month_loaded)
            VALUES (%s, %s)
            ON CONFLICT (source_name) DO UPDATE
            SET latest_reporting_month_loaded = GREATEST(
                    operations.load_watermark.latest_reporting_month_loaded,
                    EXCLUDED.latest_reporting_month_loaded),
                updated_at = now()
            """,
            (source_name, reporting_month),
        )


# --- bronze ------------------------------------------------------------------------------------

def load_rows_into_bronze(
    connection, source_name: str, frame: pandas.DataFrame, file_load_identifier: int,
    source_file_name: str,
) -> int:
    """Insert the file's rows as text, exactly as they were read."""
    table_name = BRONZE_TABLE_FOR_SOURCE[source_name]
    columns = BRONZE_COLUMNS_FOR_SOURCE[source_name]

    # A row that was already loaded from this same file load would be a repeat, so clear first.
    with connection.cursor() as cursor:
        cursor.execute(
            f"DELETE FROM {table_name} WHERE file_load_identifier = %s", (file_load_identifier,)
        )

    column_list = ", ".join(("file_load_identifier", "source_file_name", "source_row_number", *columns))
    placeholders = ", ".join(["%s"] * (3 + len(columns)))
    values = [
        (
            file_load_identifier,
            source_file_name,
            position + 2,
            *[
                None if column not in frame.columns or pandas.isna(row.get(column))
                else str(row.get(column))
                for column in columns
            ],
        )
        for position, row in enumerate(frame.to_dict("records"))
    ]
    with connection.cursor() as cursor:
        cursor.executemany(
            f"INSERT INTO {table_name} ({column_list}) VALUES ({placeholders})", values
        )
    return len(values)


# --- silver: boundaries ------------------------------------------------------------------------

def load_district_boundaries(connection, geojson_path: Path) -> int:
    features = json.loads(geojson_path.read_text(encoding="utf-8"))["features"]
    with connection.cursor() as cursor:
        for feature in features:
            properties = feature["properties"]
            cursor.execute(
                f"""
                INSERT INTO silver.district
                    (district_code, district_name, state_name, boundary_polygon)
                VALUES (%s, %s, %s, {_MULTIPOLYGON_FROM_GEOJSON})
                ON CONFLICT (district_code) DO UPDATE
                SET district_name = EXCLUDED.district_name,
                    state_name = EXCLUDED.state_name,
                    boundary_polygon = EXCLUDED.boundary_polygon
                """,
                (
                    str(properties["district_code"]),
                    str(properties["district_name"]),
                    str(properties.get("state_name", "")),
                    json.dumps(feature["geometry"]),
                ),
            )
    return len(features)


def load_block_boundaries(connection, geojson_path: Path) -> int:
    features = json.loads(geojson_path.read_text(encoding="utf-8"))["features"]
    with connection.cursor() as cursor:
        for feature in features:
            properties = feature["properties"]
            cursor.execute(
                f"""
                INSERT INTO silver.block
                    (block_code, block_name, district_identifier, boundary_polygon)
                VALUES (
                    %s, %s,
                    (SELECT district_identifier FROM silver.district WHERE district_code = %s),
                    {_MULTIPOLYGON_FROM_GEOJSON})
                ON CONFLICT (block_code) DO UPDATE
                SET block_name = EXCLUDED.block_name,
                    district_identifier = EXCLUDED.district_identifier,
                    boundary_polygon = EXCLUDED.boundary_polygon
                """,
                (
                    str(properties["block_code"]),
                    str(properties["block_name"]),
                    str(properties["district_code"]),
                    json.dumps(feature["geometry"]),
                ),
            )
    return len(features)


def load_villages(
    connection, master_frame: pandas.DataFrame, village_boundaries_path: Path
) -> int:
    """Write silver.village from the master rows and the boundary file together."""
    features = json.loads(village_boundaries_path.read_text(encoding="utf-8"))["features"]
    geometry_for_code = {
        str(feature["properties"]["village_code"]): json.dumps(feature["geometry"])
        for feature in features
    }

    loaded_count = 0
    with connection.cursor() as cursor:
        for row in master_frame.to_dict("records"):
            village_code = str(row["village_code"]).strip()
            geometry_text = geometry_for_code.get(village_code)
            if geometry_text is None:
                continue
            cursor.execute(
                f"""
                INSERT INTO silver.village
                    (village_code, village_name, block_identifier, population, household_count,
                     scheduled_tribe_population_percentage, scheduled_caste_population_percentage,
                     population_is_estimated, centre_point, boundary_polygon, boundary_source)
                VALUES (
                    %s, %s,
                    (SELECT block_identifier FROM silver.block WHERE block_code = %s),
                    %s, %s, %s, %s, %s,
                    ST_SetSRID(ST_MakePoint(%s, %s), 4326),
                    {_MULTIPOLYGON_FROM_GEOJSON},
                    %s)
                ON CONFLICT (village_code) DO UPDATE
                SET village_name = EXCLUDED.village_name,
                    block_identifier = EXCLUDED.block_identifier,
                    population = EXCLUDED.population,
                    household_count = EXCLUDED.household_count,
                    scheduled_tribe_population_percentage =
                        EXCLUDED.scheduled_tribe_population_percentage,
                    scheduled_caste_population_percentage =
                        EXCLUDED.scheduled_caste_population_percentage,
                    population_is_estimated = EXCLUDED.population_is_estimated,
                    centre_point = EXCLUDED.centre_point,
                    boundary_polygon = EXCLUDED.boundary_polygon,
                    boundary_source = EXCLUDED.boundary_source
                """,
                (
                    village_code,
                    str(row["village_name"]),
                    str(row["block_code"]).strip(),
                    int(float(row["population"])),
                    None if pandas.isna(row.get("household_count")) else int(float(row["household_count"])),
                    _optional_number(row.get("scheduled_tribe_population_percentage")),
                    _optional_number(row.get("scheduled_caste_population_percentage")),
                    str(row.get("population_is_estimated", "False")).strip().lower() in ("true", "1"),
                    float(row["longitude"]),
                    float(row["latitude"]),
                    geometry_text,
                    str(row.get("boundary_source", "voronoi")),
                ),
            )
            loaded_count += 1
    return loaded_count


def _optional_number(value) -> float | None:
    if value is None or pandas.isna(value) or str(value).strip() == "":
        return None
    return float(value)


def load_health_facilities(
    connection, frame: pandas.DataFrame, file_load_identifier: int
) -> int:
    loaded_count = 0
    with connection.cursor() as cursor:
        for row in frame.to_dict("records"):
            cursor.execute(
                """
                INSERT INTO silver.health_facility
                    (facility_name, facility_type, openstreetmap_identifier, location_point,
                     file_load_identifier)
                VALUES (%s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s)
                ON CONFLICT (openstreetmap_identifier) DO UPDATE
                SET facility_name = EXCLUDED.facility_name,
                    facility_type = EXCLUDED.facility_type,
                    location_point = EXCLUDED.location_point,
                    file_load_identifier = EXCLUDED.file_load_identifier,
                    loaded_at = now()
                """,
                (
                    str(row["facility_name"]),
                    str(row["facility_type"]),
                    int(float(row["openstreetmap_identifier"])),
                    float(row["longitude"]),
                    float(row["latitude"]),
                    file_load_identifier,
                ),
            )
            loaded_count += 1
    return loaded_count


# --- silver: facts -----------------------------------------------------------------------------

def upsert_measures(connection, frame: pandas.DataFrame, file_load_identifier: int) -> int:
    """Write the month's measures, overwriting any earlier statement of the same keys."""
    if frame.empty:
        return 0
    values = [
        (
            str(row["village_code"]).strip(),
            str(row["measure_code"]).strip(),
            str(row["reporting_month"]).strip(),
            None if _is_blank(row.get("measure_value")) else float(row["measure_value"]),
            str(row["as_of_date"]).strip(),
            file_load_identifier,
        )
        for row in frame.to_dict("records")
    ]
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO silver.village_measure_monthly
                (village_identifier, measure_code, reporting_month, measure_value, as_of_date,
                 file_load_identifier, updated_at)
            VALUES (
                (SELECT village_identifier FROM silver.village WHERE village_code = %s),
                %s, %s::date, %s, %s::date, %s, now())
            ON CONFLICT (village_identifier, measure_code, reporting_month) DO UPDATE
            SET measure_value = EXCLUDED.measure_value,
                as_of_date = EXCLUDED.as_of_date,
                file_load_identifier = EXCLUDED.file_load_identifier,
                updated_at = now()
            """,
            values,
        )
    return len(values)


def upsert_cases(connection, frame: pandas.DataFrame, file_load_identifier: int) -> int:
    """Write the month's cases, assigning each to the village its point falls in.

    The village is decided here with ST_Contains rather than trusting the column carried from
    validation, so the database remains the single authority on where a case is.
    """
    if frame.empty:
        return 0
    values = [
        (
            str(row["case_identifier"]).strip(),
            float(row["longitude"]),
            float(row["latitude"]),
            str(row["notified_date"]).strip(),
            file_load_identifier,
        )
        for row in frame.to_dict("records")
    ]
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO silver.tuberculosis_case
                (case_identifier, village_identifier, location_point, notified_date,
                 reporting_month, file_load_identifier)
            VALUES (
                %s::uuid,
                (SELECT village_identifier FROM silver.village
                 WHERE ST_Contains(boundary_polygon, ST_SetSRID(ST_MakePoint(%s, %s), 4326))
                 LIMIT 1),
                ST_SetSRID(ST_MakePoint(%s, %s), 4326),
                %s::date,
                date_trunc('month', %s::date)::date,
                %s)
            ON CONFLICT (case_identifier) DO UPDATE
            SET village_identifier = EXCLUDED.village_identifier,
                location_point = EXCLUDED.location_point,
                notified_date = EXCLUDED.notified_date,
                reporting_month = EXCLUDED.reporting_month,
                file_load_identifier = EXCLUDED.file_load_identifier
            """,
            [
                (identifier, longitude, latitude, longitude, latitude, notified_date,
                 notified_date, load_identifier)
                for identifier, longitude, latitude, notified_date, load_identifier in values
            ],
        )
    return len(values)


def _is_blank(value) -> bool:
    return value is None or pandas.isna(value) or str(value).strip() == ""
