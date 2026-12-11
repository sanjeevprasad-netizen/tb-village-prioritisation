"""Reference data the validation rules need, read once per run.

Village polygons are loaded into memory and queried with a spatial index rather than asking the
database about each case in turn. One run has hundreds of cases, and a round trip each would cost
far more than holding two hundred polygons.
"""

from __future__ import annotations

from dataclasses import dataclass

import geopandas
import pandas
from shapely.geometry import Point
from shapely.strtree import STRtree


@dataclass
class StudyAreaReference:
    village_frame: geopandas.GeoDataFrame  # village_code, population, geometry (EPSG:4326)

    @property
    def village_codes(self) -> set[str]:
        return set(self.village_frame["village_code"])

    @property
    def populations(self) -> dict[str, float]:
        return dict(
            zip(self.village_frame["village_code"], self.village_frame["population"].astype(float))
        )

    def make_village_locator(self):
        """Return a function from longitude and latitude to a village code, or None."""
        geometries = list(self.village_frame.geometry)
        village_codes = list(self.village_frame["village_code"])
        if not geometries:
            return lambda longitude, latitude: None
        spatial_index = STRtree(geometries)

        def locate(longitude: float, latitude: float) -> str | None:
            point = Point(longitude, latitude)
            for candidate_position in spatial_index.query(point):
                position = int(candidate_position)
                if geometries[position].contains(point):
                    return village_codes[position]
            return None

        return locate


def load_study_area_reference(connection) -> StudyAreaReference:
    """Read the study villages from silver, as the validation rules need them."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village_code, population, ST_AsText(boundary_polygon)
            FROM silver.village
            ORDER BY village_code
            """
        )
        rows = cursor.fetchall()

    if not rows:
        return StudyAreaReference(
            village_frame=geopandas.GeoDataFrame(
                {"village_code": [], "population": [], "geometry": []},
                geometry="geometry",
                crs="EPSG:4326",
            )
        )

    from shapely import from_wkt

    frame = pandas.DataFrame(rows, columns=["village_code", "population", "boundary_text"])
    village_frame = geopandas.GeoDataFrame(
        {
            "village_code": frame["village_code"].astype(str),
            "population": frame["population"],
        },
        geometry=[from_wkt(text) for text in frame["boundary_text"]],
        crs="EPSG:4326",
    )
    return StudyAreaReference(village_frame=village_frame)


def load_previous_measure_averages(connection, reporting_month) -> dict[tuple[str, str], float]:
    """Return each village and measure's average over the 12 months before the given month.

    Used by the warning rule that flags a value more than five times the recent average.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village.village_code,
                   measure.measure_code,
                   AVG(measure.measure_value)::float
            FROM silver.village_measure_monthly AS measure
            JOIN silver.village AS village
              ON village.village_identifier = measure.village_identifier
            WHERE measure.reporting_month >= (%s::date - INTERVAL '12 months')
              AND measure.reporting_month < %s::date
              AND measure.measure_value IS NOT NULL
            GROUP BY village.village_code, measure.measure_code
            """,
            (reporting_month, reporting_month),
        )
        return {
            (str(village_code), str(measure_code)): float(average)
            for village_code, measure_code, average in cursor.fetchall()
        }


def load_case_counts(connection, reporting_month) -> dict[tuple[str, str], int]:
    """Return how many cases are loaded for each village in the given month."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village.village_code, COUNT(*)
            FROM silver.tuberculosis_case AS tuberculosis_case
            JOIN silver.village AS village
              ON village.village_identifier = tuberculosis_case.village_identifier
            WHERE tuberculosis_case.reporting_month = %s::date
            GROUP BY village.village_code
            """,
            (reporting_month,),
        )
        month_text = str(reporting_month)
        return {
            (str(village_code), month_text): int(count) for village_code, count in cursor.fetchall()
        }
