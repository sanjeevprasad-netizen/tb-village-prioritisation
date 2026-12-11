"""Settings for the synthetic data generator.

Every number that shapes the generated data lives here rather than inside the generation code,
so that a different scenario can be produced without editing logic.

This tool stands in for the external source systems that would send monthly files in a real
deployment. The pipeline never imports it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

MEASURE_CODES = (
    "PEOPLE_SCREENED",
    "PRESUMPTIVE_CASES",
    "CONFIRMED_CASES",
    "SCREENED_CONTACTS",
    "ASHA_WORKER_COUNT",
)


@dataclass(frozen=True)
class HiddenRiskConfiguration:
    """How each village's underlying, unobserved risk is built.

    The generated measures all follow from this one quantity, which is what makes the data
    coherent: a village far from a facility has more cases, less screening and more contacts,
    the way a real underserved village would.
    """

    facility_distance_weight: float = 0.4
    scheduled_tribe_share_weight: float = 0.3
    spatially_smooth_weight: float = 0.3
    noise_standard_deviation: float = 0.1


@dataclass(frozen=True)
class CaseConfiguration:
    state_confirmed_rate_per_thousand_per_year: float = 1.8
    hidden_risk_effect_on_case_rate: float = 0.5
    # The spread of the negative binomial around its mean. Smaller means more variable;
    # 3 gives month-to-month variation that looks like real notification counts.
    negative_binomial_shape: float = 3.0


@dataclass(frozen=True)
class PlantedClusterConfiguration:
    """The answer key the spatial tests check detection against."""

    case_counts: tuple[int, ...] = (35, 25, 18, 10)
    minimum_separation_metres: float = 8_000.0
    spread_metres_lowest: float = 400.0
    spread_metres_highest: float = 600.0
    within_last_months: int = 6


@dataclass(frozen=True)
class MeasureConfiguration:
    yearly_screening_share_lowest: float = 0.05
    yearly_screening_share_highest: float = 0.30
    presumptive_rate_per_thousand_lowest: float = 8.0
    presumptive_rate_per_thousand_highest: float = 25.0
    contact_probability_lowest: float = 0.01
    contact_probability_highest: float = 0.10
    people_per_asha_worker_lowest: int = 700
    people_per_asha_worker_highest: int = 1300
    monthly_variation_standard_deviation: float = 0.25


@dataclass(frozen=True)
class DeliberateProblemConfiguration:
    """Problems put into the data on purpose, so the pipeline's handling of them can be seen."""

    missing_value_share: float = 0.05
    villages_made_insufficient: int = 5
    insufficient_recent_months: int = 6
    stale_village_share: float = 0.10
    stale_age_months: int = 6


@dataclass(frozen=True)
class GenerationConfiguration:
    end_month: date
    month_count: int = 24
    random_seed: int = 42
    project_root: Path = Path(".")
    inject_bad_rows: bool = False

    hidden_risk: HiddenRiskConfiguration = field(default_factory=HiddenRiskConfiguration)
    cases: CaseConfiguration = field(default_factory=CaseConfiguration)
    planted_clusters: PlantedClusterConfiguration = field(
        default_factory=PlantedClusterConfiguration
    )
    measures: MeasureConfiguration = field(default_factory=MeasureConfiguration)
    problems: DeliberateProblemConfiguration = field(
        default_factory=DeliberateProblemConfiguration
    )

    projected_coordinate_system: int = 32645
    geographic_coordinate_system: int = 4326

    @property
    def village_master_folder(self) -> Path:
        return self.project_root / "data" / "source_drops" / "village_master"

    @property
    def health_facility_folder(self) -> Path:
        return self.project_root / "data" / "source_drops" / "health_facilities"

    @property
    def indicators_folder(self) -> Path:
        return self.project_root / "data" / "source_drops" / "indicators_monthly"

    @property
    def cases_folder(self) -> Path:
        return self.project_root / "data" / "source_drops" / "cases_monthly"

    @property
    def planted_truth_folder(self) -> Path:
        return self.project_root / "data" / "planted_truth"


class GeneratorInputError(RuntimeError):
    """The reference data the generator needs is missing or does not line up."""
