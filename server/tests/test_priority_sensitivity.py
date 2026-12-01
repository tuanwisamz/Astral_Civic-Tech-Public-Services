"""The maths of scripts/priority_sensitivity.py (no database)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
ps = pytest.importorskip("priority_sensitivity")


def test_scaling_one_weight_keeps_the_total_at_one():
    from app.services.priority import DEFAULT_WEIGHTS

    w = ps.scaled(DEFAULT_WEIGHTS, "safety", 1.5)
    assert abs(sum(w.values()) - 1) < 1e-9 and w["safety"] > DEFAULT_WEIGHTS["safety"]
    assert w["usage"] / w["severity"] == pytest.approx(DEFAULT_WEIGHTS["usage"] / DEFAULT_WEIGHTS["severity"])


def test_kendall_tau_and_overlap():
    base = list(range(10))
    assert ps.kendall_tau(base, base, 10) == 1.0
    assert ps.kendall_tau(base, base[::-1], 10) == -1.0
    swapped = [1, 0, *range(2, 10)]
    assert ps.kendall_tau(base, swapped, 10) == round(1 - 2 / 45, 3)
    assert ps.overlap(base, [*range(5), 20, 21, 22, 23, 24], 10) == 5


def test_compare_flags_a_new_first_road_and_missing_roads_rank_last():
    base = [1, 2, 3]
    assert ps.compare(base, [2, 1, 3], 3)["first_changed"] is True
    assert ps.kendall_tau(base, [1, 2], 3) == 1.0  # road 3 missing: still after 1 and 2
