"""Writing the plain-language reason a village scored as it did. Section 8.4.

The explanation never mentions points or weights. A health worker being asked to visit a village
needs to know what is wrong there, not how the arithmetic was arranged; and a sentence about
weights invites an argument about the weights rather than about the village.

The text is built from the same factor rows the score is built from, so the two cannot disagree.
"""

from __future__ import annotations

from ..configuration import ScoringConfiguration

# Level words, strongest first, with the risk fraction at which each starts.
HIGHER_IS_WORSE_WORDS = (
    ("very_high", "very high"),
    ("high", "high"),
    ("moderate", "moderate"),
)
HIGHER_IS_BETTER_WORDS = (
    ("very_high", "very low"),
    ("high", "low"),
    ("moderate", "below target"),
)
LOWEST_WORD_HIGHER_IS_WORSE = "slightly raised"
LOWEST_WORD_HIGHER_IS_BETTER = "slightly below target"


def level_word_for(factor, configuration: ScoringConfiguration | None) -> str:
    """The word describing how far an indicator has gone, in the direction that is bad for it."""
    thresholds = (
        {"very_high": 0.75, "high": 0.50, "moderate": 0.25}
        if configuration is None
        else configuration.explanation_levels
    )
    risk_fraction = factor.risk_fraction or 0.0

    indicator_is_higher_is_worse = _higher_is_worse(factor)
    words = HIGHER_IS_WORSE_WORDS if indicator_is_higher_is_worse else HIGHER_IS_BETTER_WORDS
    for level_name, word in words:
        if risk_fraction >= thresholds[level_name]:
            return word
    return LOWEST_WORD_HIGHER_IS_WORSE if indicator_is_higher_is_worse else LOWEST_WORD_HIGHER_IS_BETTER


def _higher_is_worse(factor) -> bool:
    """Screening coverage is the one indicator where a high number is good."""
    return factor.indicator_code != "TB_SCREENING_COVERAGE"


def format_value(value: float | None) -> str:
    """Round a value for reading: whole numbers where that loses nothing, one decimal otherwise."""
    if value is None:
        return "no value"
    if abs(value - round(value)) < 0.05:
        return f"{round(value):g}"
    return f"{value:.1f}"


def format_value_with_unit(value: float | None, unit: str) -> str:
    """Join a value to its unit the way it is written: "9% of population", but "8.2 km"."""
    value_text = format_value(value)
    if unit.startswith("%"):
        return f"{value_text}{unit}"
    return f"{value_text} {unit}"


def build_explanation(score, configuration: ScoringConfiguration) -> str:
    """Return the explanation text for one village."""
    sentences: list[str] = []

    if score.is_insufficient:
        sentences.append("Too little data to rank this village.")

    contributing = [
        factor
        for factor in score.factors
        if not factor.is_missing and (factor.contribution_points or 0.0) > 0
    ]
    # Equal contributions are broken by the order the indicators appear in the configuration,
    # which is the order a reader of that file would expect.
    configuration_order = {code: position for position, code in enumerate(configuration.indicator_codes)}
    contributing.sort(
        key=lambda factor: (
            -(factor.contribution_points or 0.0),
            configuration_order.get(factor.indicator_code, 99),
        )
    )

    if not contributing:
        sentences.append("No indicator is above its low-risk level.")
    else:
        for factor in contributing[:3]:
            indicator = configuration.indicators[factor.indicator_code]
            level = level_word_for(factor, configuration)
            value_text = format_value_with_unit(factor.smoothed_value, factor.unit)
            sentence = f"{factor.label} ({value_text}) is {level}"
            if indicator.reference_text:
                sentence += f" compared with {indicator.reference_text}"
            sentences.append(sentence + ".")

    if score.missing_indicator_codes:
        present_count = len(configuration.indicator_codes) - len(score.missing_indicator_codes)
        sentences.append(
            f"Based on {present_count} of {len(configuration.indicator_codes)} indicators."
        )

    if score.stale_indicator_codes:
        stale_labels = [
            configuration.indicators[code].label for code in score.stale_indicator_codes
        ]
        sentences.append(f"Some data is out of date: {', '.join(stale_labels)}.")

    return " ".join(sentences)
