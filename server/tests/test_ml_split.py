"""The ML evaluation split (judge feedback): ordered parts, gaps as long as the longest horizon,
no outcome window crossing into the next part, and the choice made on validation only."""

import inspect

import numpy as np
import pytest

from app.ml import split
from app.ml.split import DROPPED, TEST, TRAIN, VALID, choose_model, make_split, top_capture, wilson

HORIZONS = (7, 30)
GAP = max(HORIZONS)


@pytest.fixture
def sp():
    # The real training grid: snapshot days 30..333 of a 365-day year, weekly.
    return make_split(30, 333, GAP)


def test_parts_are_ordered_and_separate(sp):
    assert sp.train_start <= sp.train_end < sp.valid_start <= sp.valid_end < sp.test_start <= sp.test_end
    assert sp.test_end == 333


def test_gaps_are_at_least_the_longest_horizon(sp):
    assert sp.valid_start - sp.train_end - 1 >= GAP
    assert sp.test_start - sp.valid_end - 1 >= GAP


@pytest.mark.parametrize("h", HORIZONS)
def test_no_outcome_window_reaches_the_next_part(sp, h):
    t = np.arange(30, 334)
    part = sp.assign(t)
    # An outcome window is (t, t + h]; its last day must come before the next part's first snapshot.
    assert (t[part == TRAIN] + h).max() < sp.valid_start
    assert (t[part == VALID] + h).max() < sp.test_start


def test_gap_days_are_dropped(sp):
    part = sp.assign(np.arange(30, 334))
    assert (part == DROPPED).sum() == 2 * GAP
    assert {TRAIN, VALID, TEST} <= set(part.tolist())


def test_too_short_a_range_is_refused():
    with pytest.raises(ValueError):
        make_split(0, 61, GAP)  # 2 days left after two 30-day gaps


def test_choice_only_takes_validation_metrics():
    assert list(inspect.signature(choose_model).parameters) == ["model", "baseline"]
    base = {"pr_auc": 0.20, "brier": 0.010}
    assert choose_model({"pr_auc": 0.25, "brier": 0.0104}, base)
    assert not choose_model({"pr_auc": 0.25, "brier": 0.0110}, base)  # clearly worse calibrated
    assert not choose_model({"pr_auc": 0.19, "brier": 0.005}, base)
    assert not choose_model(None, base)


def test_train_hazard_never_chooses_on_test():
    pytest.importorskip("sklearn")  # CI installs the API dependencies only
    from app.ml import models

    src = inspect.getsource(models.train_hazard)
    assert "choose_model(model_valid, base_valid)" in src


def test_top_capture_counts_downsampled_negatives_at_full_weight():
    y = np.array([1, 0, 0, 0])
    p = np.array([0.9, 0.8, 0.1, 0.0])
    w = np.array([1.0, 1.0, 10.0, 10.0])
    # Total weight 22; the top 10% is 2.2 weight, so the two highest rows: the hazard is caught.
    assert top_capture(y, p, w, 0.1) == 1.0
    assert top_capture(np.zeros(4), p, w) is None


def test_wilson_interval():
    lo, hi = wilson(6, 30)
    assert 0.09 < lo < 0.2 < hi < 0.39
    assert wilson(0, 0) is None


def test_split_module_needs_only_numpy():
    imports = {line.split()[1] for line in inspect.getsource(split).splitlines() if line.startswith("import ")}
    assert imports <= {"numpy"}
