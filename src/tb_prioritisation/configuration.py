"""Reading the configuration files into objects the rest of the code can use.

Every number that decides a score lives in `config/scoring.yaml`, never in code. That is what
makes the claim "risk weights change through configuration only" checkable: the scoring module
has no numbers of its own to change.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class IndicatorDefinition:
    """One scoring indicator, exactly as the configuration describes it."""

    code: str
    label: str
    unit: str
    weight: float
    zero_risk_at: float
    full_risk_at: float
    smooth: str  # rate, proportion or none
    max_age_days: int
    reference_text: str | None = None

    @property
    def higher_is_worse(self) -> bool:
        """True when a larger value means more risk.

        The configuration says this implicitly: an indicator where being high is good, such as
        screening coverage, is written with zero_risk_at above full_risk_at.
        """
        return self.full_risk_at > self.zero_risk_at

    def risk_fraction(self, value: float | None) -> float | None:
        """Where a value sits between no risk and full risk, as a number from 0 to 1.

        The same formula works in both directions, because an indicator where higher is better
        has zero_risk_at above full_risk_at and the division flips the sign.
        """
        if value is None:
            return None
        span = self.full_risk_at - self.zero_risk_at
        if span == 0:
            return 0.0
        fraction = (value - self.zero_risk_at) / span
        return max(0.0, min(1.0, fraction))


@dataclass(frozen=True)
class ScoringConfiguration:
    indicators: dict[str, IndicatorDefinition]
    rate_prior_strength_thousand_people: float
    proportion_prior_strength_people: float
    window_months: int
    minimum_months_with_data: int
    bands: dict[str, float]
    minimum_coverage: float
    explanation_levels: dict[str, float]
    raw_text: str = ""

    @property
    def total_weight(self) -> float:
        return sum(indicator.weight for indicator in self.indicators.values())

    @property
    def indicator_codes(self) -> list[str]:
        """Indicator codes in configuration order, so output is always in the same order."""
        return list(self.indicators.keys())

    def band_for_score(self, score: float) -> str:
        """The highest band whose lower bound is at or below the score."""
        ordered_bands = sorted(self.bands.items(), key=lambda item: item[1])
        chosen_band = ordered_bands[0][0]
        for band_name, lower_bound in ordered_bands:
            if score >= lower_bound:
                chosen_band = band_name
        return chosen_band

    @property
    def configuration_hash(self) -> str:
        """A hash of the configuration text, so a change can trigger a full rescore."""
        return hashlib.sha256(self.raw_text.encode("utf-8")).hexdigest()


def load_scoring_configuration(project_root: Path = Path(".")) -> ScoringConfiguration:
    configuration_path = project_root / "config" / "scoring.yaml"
    raw_text = configuration_path.read_text(encoding="utf-8")
    return parse_scoring_configuration(raw_text)


def parse_scoring_configuration(raw_text: str) -> ScoringConfiguration:
    content = yaml.safe_load(raw_text)

    indicators = {
        code: IndicatorDefinition(
            code=code,
            label=settings["label"],
            unit=settings["unit"],
            weight=float(settings["weight"]),
            zero_risk_at=float(settings["zero_risk_at"]),
            full_risk_at=float(settings["full_risk_at"]),
            smooth=str(settings["smooth"]),
            max_age_days=int(settings["max_age_days"]),
            reference_text=settings.get("reference_text"),
        )
        for code, settings in content["indicators"].items()
    }

    return ScoringConfiguration(
        indicators=indicators,
        rate_prior_strength_thousand_people=float(
            content["smoothing"]["rate_prior_strength_thousand_people"]
        ),
        proportion_prior_strength_people=float(
            content["smoothing"]["proportion_prior_strength_people"]
        ),
        window_months=int(content["aggregation"]["window_months"]),
        minimum_months_with_data=int(content["aggregation"]["minimum_months_with_data"]),
        bands={name: float(bound) for name, bound in content["bands"].items()},
        minimum_coverage=float(content["minimum_coverage"]),
        explanation_levels={
            name: float(value) for name, value in content["explanation_levels"].items()
        },
        raw_text=raw_text,
    )
