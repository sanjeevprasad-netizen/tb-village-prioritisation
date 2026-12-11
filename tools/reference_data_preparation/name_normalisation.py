"""Turning village and block names into a form that can be compared across sources.

Census spellings and OpenStreetMap spellings of the same village differ in case, punctuation,
accents and spacing. Normalisation removes those differences and nothing else: it never drops
words, because dropping a word such as "Kalan" or "Khurd" would merge two genuinely different
villages that sit next to each other.
"""

from __future__ import annotations

import re
import unicodedata

_NON_ALPHANUMERIC_PATTERN = re.compile(r"[^A-Z0-9]+")


def normalise_name(raw_name: str | None) -> str:
    """Return a comparable form of a place name, or an empty string when there is no name."""
    if raw_name is None:
        return ""
    decomposed_text = unicodedata.normalize("NFKD", str(raw_name))
    ascii_text = decomposed_text.encode("ascii", "ignore").decode("ascii")
    upper_case_text = ascii_text.upper()
    spaced_text = _NON_ALPHANUMERIC_PATTERN.sub(" ", upper_case_text)
    return " ".join(spaced_text.split())


def normalise_official_code(raw_code: str | None) -> str:
    """Return a comparable form of an official code.

    Census village codes are numeric and are written with and without leading zeros by different
    publishers, so leading zeros are removed. Codes that are not purely numeric are kept as they
    are, apart from surrounding whitespace.
    """
    if raw_code is None:
        return ""
    code_text = str(raw_code).strip()
    if not code_text:
        return ""
    if code_text.replace(".", "").isdigit():
        # Some spreadsheet exports turn codes into floating point numbers, as in "343001.0".
        if code_text.endswith(".0"):
            code_text = code_text[:-2]
        return code_text.lstrip("0") or "0"
    return code_text
