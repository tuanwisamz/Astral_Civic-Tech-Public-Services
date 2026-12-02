"""Estimates used where real data doesn't exist yet: traffic volume (no RTVM census counts) and
relative risk (too few real reports to train a model). No database."""

import pytest

from app.ml import models
from app.services.traffic import BANDS, estimate_adt


def test_expressways_sit_in_the_top_band():
    assert estimate_adt("motorway", "EXPRESSWAY", None, urban=False) == BANDS[5]


def test_urban_and_wider_roads_carry_more():
    for highway in ("trunk", "primary", "secondary", "tertiary", "residential"):
        assert estimate_adt(highway, "MUNICIPAL", None, urban=True) >= estimate_adt(
            highway, "MUNICIPAL", None, urban=False
        )
    assert estimate_adt("primary", "STATE", 4, urban=False) > estimate_adt("primary", "STATE", 2, urban=False)


def test_the_official_class_sets_a_floor():
    # A federal route tagged as a minor road in OSM still carries at least 1,000-3,000 a day.
    assert estimate_adt("residential", "FEDERAL", None, urban=False) == BANDS[3]
    assert estimate_adt("residential", "MUNICIPAL", None, urban=False) == BANDS[1]


def test_unknown_road_types_get_a_middle_band():
    assert estimate_adt(None, "UNKNOWN", None, urban=False) == BANDS[2]


@pytest.mark.parametrize(
    "pct,level", [(0.99, "VERY_HIGH"), (0.98, "VERY_HIGH"), (0.95, "HIGH"), (0.75, "MEDIUM"), (0.5, "LOW")]
)
def test_relative_risk_levels_follow_percentile_bands(pct, level):
    assert models.relative_level(pct) == level


def test_too_few_real_reports_means_rules_not_a_trained_model():
    tr = models.rules_only("POTHOLE", events=4, synthetic_share=0.0)
    assert tr["relative"] and not tr["use_model"] and tr["metrics"]["mode"] == "relative"
    assert "-rules-" in tr["version"]  # the API flags these predictions as relative by this name
    text = models.limitations(tr)
    assert "only 4 real reports" in text and "not a probability" in text
