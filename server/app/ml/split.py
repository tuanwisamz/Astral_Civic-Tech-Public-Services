"""Time-ordered train / validation / test split with gaps, and the small metrics that go with it
(architechture.md §10, CODEFEST judge feedback).

    | train | gap | validation | gap | test |

Each row is a snapshot day t with an outcome window (t, t + horizon]. The gap is at least the
longest horizon, so no outcome window in one part reaches the snapshot days of the next.
Validation picks the model and fits its calibration; test is scored once, after the choice, and
never feeds back into it. Numpy only, so CI tests it without scikit-learn.
"""

from dataclasses import dataclass

import numpy as np

TRAIN, VALID, TEST, DROPPED = 0, 1, 2, -1


@dataclass(frozen=True)
class Split:
    """Snapshot-day indices, all inclusive."""

    train_start: int
    train_end: int
    valid_start: int
    valid_end: int
    test_start: int
    test_end: int
    gap: int

    def assign(self, t: np.ndarray) -> np.ndarray:
        """TRAIN, VALID, TEST, or DROPPED (in a gap or outside the range) for each snapshot day."""
        t = np.asarray(t)
        part = np.full(t.shape, DROPPED, dtype=int)
        part[(t >= self.train_start) & (t <= self.train_end)] = TRAIN
        part[(t >= self.valid_start) & (t <= self.valid_end)] = VALID
        part[(t >= self.test_start) & (t <= self.test_end)] = TEST
        return part


def make_split(first_t: int, last_t: int, gap: int, valid_share: float = 0.2, test_share: float = 0.2) -> Split:
    """Cut [first_t, last_t] into train, validation and test, with `gap` empty days before
    validation and before test. The shares are of the days left after the two gaps."""
    usable = last_t - first_t + 1 - 2 * gap
    n_test = max(1, round(usable * test_share))
    n_valid = max(1, round(usable * valid_share))
    test_start = last_t - n_test + 1
    valid_end = test_start - gap - 1
    valid_start = valid_end - n_valid + 1
    train_end = valid_start - gap - 1
    if train_end < first_t:
        raise ValueError(f"Not enough days for a train/validation/test split with {gap}-day gaps")
    return Split(first_t, train_end, valid_start, valid_end, test_start, last_t, gap)


def choose_model(model: dict | None, baseline: dict) -> bool:
    """Use the trained model only if, on validation, it ranks better (PR-AUC) without being
    clearly worse calibrated (Brier). Takes validation metrics only; test never reaches here."""
    return model is not None and model["pr_auc"] > baseline["pr_auc"] and model["brier"] <= baseline["brier"] * 1.05


def top_capture(y: np.ndarray, p: np.ndarray, w: np.ndarray, share: float = 0.1) -> float | None:
    """Share of hazards (weighted) that fall in the top `share` of rows by predicted risk, the rows
    themselves weighted so downsampled negatives count at their true number. Random gives `share`."""
    y, p, w = np.asarray(y), np.asarray(p, dtype=float), np.asarray(w, dtype=float)
    positives = float((w * y).sum())
    if positives == 0:
        return None
    order = np.argsort(-p, kind="stable")
    cum = np.cumsum(w[order])
    top = order[cum <= share * cum[-1]]
    return round(float((w[top] * y[top]).sum()) / positives, 4)


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson interval for a proportion; stays sensible for small n."""
    if n == 0:
        return None
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return round(float(centre - half), 4), round(float(centre + half), 4)
