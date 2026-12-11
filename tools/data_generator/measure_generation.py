"""Generating the monthly reported measures for every village.

Each measure follows the village's hidden risk, so an underserved village shows fewer people
screened, more presumptive cases and more contact exposure at the same time. Villages are placed
along each range by their rank in hidden risk, which spreads them evenly across the range the
configuration asks for instead of bunching them in the middle.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy
import pandas

from .case_generation import CaseCollection
from .configuration import GenerationConfiguration
from .village_context import VillageContext


def rank_fraction(values: numpy.ndarray) -> numpy.ndarray:
    """Return each value's position in the sorted order, from 0 for the lowest to 1 for the highest."""
    if len(values) == 1:
        return numpy.zeros(1, dtype=float)
    order = numpy.argsort(numpy.argsort(values))
    return order.astype(float) / float(len(values) - 1)


def _last_day_of_month(month_start: date) -> date:
    next_month = (
        date(month_start.year + 1, 1, 1)
        if month_start.month == 12
        else date(month_start.year, month_start.month + 1, 1)
    )
    return next_month - timedelta(days=1)


def generate_measures(
    context: VillageContext,
    configuration: GenerationConfiguration,
    months: list[date],
    case_collection: CaseCollection,
    random_generator: numpy.random.Generator,
) -> pandas.DataFrame:
    """Return one row per village, month and measure, before any problems are injected."""
    settings = configuration.measures
    populations = context.populations
    village_codes = context.village_codes
    risk_position = rank_fraction(context.hidden_risk)

    # Screening coverage is worst where risk is highest, so the fraction is reversed.
    yearly_screening_share = settings.yearly_screening_share_highest - risk_position * (
        settings.yearly_screening_share_highest - settings.yearly_screening_share_lowest
    )
    yearly_presumptive_rate = settings.presumptive_rate_per_thousand_lowest + risk_position * (
        settings.presumptive_rate_per_thousand_highest
        - settings.presumptive_rate_per_thousand_lowest
    )
    contact_probability = settings.contact_probability_lowest + risk_position * (
        settings.contact_probability_highest - settings.contact_probability_lowest
    )

    people_per_asha_worker = random_generator.uniform(
        settings.people_per_asha_worker_lowest,
        settings.people_per_asha_worker_highest,
        len(village_codes),
    )
    asha_worker_count = numpy.maximum(1, numpy.round(populations / people_per_asha_worker))

    case_counts = case_collection.counts_by_village_and_month()

    rows: list[dict] = []
    for month_start in months:
        month_end = _last_day_of_month(month_start)
        monthly_variation = random_generator.lognormal(
            0.0, settings.monthly_variation_standard_deviation, len(village_codes)
        )
        for position, village_code in enumerate(village_codes):
            people_screened = int(
                round(
                    populations[position]
                    * yearly_screening_share[position]
                    / 12.0
                    * monthly_variation[position]
                )
            )
            presumptive_cases = int(
                round(
                    populations[position]
                    / 1000.0
                    * yearly_presumptive_rate[position]
                    / 12.0
                    * monthly_variation[position]
                )
            )
            screened_contacts = (
                int(random_generator.binomial(people_screened, contact_probability[position]))
                if people_screened > 0
                else 0
            )
            confirmed_cases = case_counts.get((village_code, month_start), 0)

            for measure_code, measure_value in (
                ("PEOPLE_SCREENED", people_screened),
                ("PRESUMPTIVE_CASES", presumptive_cases),
                ("CONFIRMED_CASES", confirmed_cases),
                ("SCREENED_CONTACTS", screened_contacts),
                ("ASHA_WORKER_COUNT", int(asha_worker_count[position])),
            ):
                rows.append(
                    {
                        "village_code": village_code,
                        "reporting_month": month_start,
                        "measure_code": measure_code,
                        "measure_value": float(measure_value),
                        "as_of_date": month_end,
                    }
                )

    return pandas.DataFrame(rows)
