"""The real scoring configuration, loaded once for the scoring and indicator tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from tb_prioritisation.configuration import load_scoring_configuration

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def scoring_configuration():
    return load_scoring_configuration(PROJECT_ROOT)
