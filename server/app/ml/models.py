"""Prediction engine (T6.2–T6.4, architechture.md §10).

    .venv\\Scripts\\python -m app.ml.models          (from server/; GitHub Actions runs it nightly)
    .venv\\Scripts\\python -m app.ml.models --dry-run  (train and evaluate only; writes nothing)

For each hazard with at least MIN_TRAIN_EVENTS real reports in the last year: build features,
score the rule-based baseline, fit a HistGradientBoostingClassifier on a train period, calibrate
it and choose model or baseline on a validation period, then score the choice once on an
untouched test period (split.py: 30-day gaps between the three).

With fewer real reports (the app runs on real Perak data only, no demo data), nothing is trained:
the rule-based baseline gives a *relative* risk. Each road's value is its percentile across
Perak, and risk levels come from percentile bands (RELATIVE_LEVELS). The API flags these
predictions as relative, so the app says "riskier than 97% of Perak roads", never "97% chance".
Training switches on by itself once there are enough real reports.

Then every Perak segment is predicted for 7 and 30 days, with top-3 factors for Medium risk and
above. The model card (model_versions) records the metrics and how much of the data is synthetic.
"""

import json
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import average_precision_score, brier_score_loss

from app.ml import features as F
from app.ml.common import connect, frame
from app.ml.split import DROPPED, TEST, TRAIN, VALID, choose_model, make_split, top_capture, wilson
from app.services.domain import risk_level

SEED = 7
HORIZONS = (7, 30)
NEG_KEEP = 0.10  # keep 10% of negatives, weighted ×10, so training stays a few hundred thousand rows
HISTORY_DAYS = 365
GAP_DAYS = max(HORIZONS)  # no 7/30-day outcome window crosses from one period into the next
VALID_SHARE = 0.2
TEST_SHARE = 0.2
BOOTSTRAP_ROUNDS = 200
REAL_POOL = 2000  # roads each real event is compared with, on the same day
REAL_MIN_EVENTS = 30  # fewer than this and the real-world check says "too few to judge"
REAL_TOP = 0.2  # share of riskiest roads a real event should land in (random: 20%)
REAL_HORIZON = 7
HAVE_WEATHER_DAYS = 300  # a cell needs this much observed weather for its roads to be compared
MAX_PROBABILITY = 0.95  # calibrated probabilities stop short of certainty (see train_hazard)
MIN_TRAIN_EVENTS = 30  # real reports of a hazard in the last year needed before training
# Relative mode: percentile across Perak → risk level.
RELATIVE_LEVELS = ((0.98, "VERY_HIGH"), (0.90, "HIGH"), (0.70, "MEDIUM"), (0.0, "LOW"))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --- baseline (T6.2): hand-set daily rates; only the overall level is fitted ------------------


def _clip(x, hi):
    return np.clip(np.nan_to_num(x), 0, hi)


BASELINE_TERMS = {
    "POTHOLE": lambda X: {
        "rain_7d": 0.6 * _clip(X.rain_7d / 100, 3),
        "adt_k": 0.35 * np.log1p(X.adt_k),
        "heavy_pct": 1.2 * X.heavy_pct,
        "potholes_90d": 0.5 * np.log1p(X.potholes_90d),
        "potholes_365d": 0.2 * np.log1p(X.potholes_365d),
        "class_federal": 0.2 * X.class_federal,
        "class_municipal": -0.35 * X.class_municipal,
    },
    "SINKHOLE": lambda X: {
        "karst": 1.5 * X.karst,
        "ex_mining": 1.0 * X.ex_mining,
        "sinkholes_cell_365d": 0.6 * np.log1p(X.sinkholes_cell_365d),
        "dry_wet_swing": 0.3 * _clip(X.dry_wet_swing, 3),
        "rain_max_hr_3d": 0.3 * _clip(X.rain_max_hr_3d / 30, 2),
    },
    "FALLEN_TREE": lambda X: {
        "forecast_gust_7d": 0.04 * (np.nan_to_num(X.forecast_gust_7d, nan=30) - 30),
        "tree_cover": 2.0 * X.tree_cover,
        "trees_cell_365d": 0.3 * np.log1p(X.trees_cell_365d),
        "intermonsoon_flag": 0.5 * X.intermonsoon_flag,
        "rain_3d": 0.2 * _clip(X.rain_3d / 50, 2),
    },
}


@dataclass
class Baseline:
    hazard: str
    level: float = 1e-4

    def _terms(self, X):
        return pd.DataFrame(BASELINE_TERMS[self.hazard](X.reset_index(drop=True)))

    def fit(self, X, y, w, horizon):
        target = np.average(y, weights=w)
        p = self.predict(X, horizon)
        self.level *= target / max(np.average(p, weights=w), 1e-9)  # match the observed base rate
        return self

    def predict(self, X, horizon):
        rate = self.level * np.exp(self._terms(X).sum(axis=1).to_numpy())
        return 1 - np.exp(-rate * np.asarray(horizon))

    def factors(self, X):
        return self._terms(X)


# --- training data -------------------------------------------------------------------------------


def training_rows(ctx: F.Context, hazard: str, rng: np.random.Generator):
    """Weekly snapshots × pilot segments, both horizons stacked, negatives downsampled."""
    t_grid = np.arange(30, len(ctx.days) - max(HORIZONS) - 1, 7)
    n = len(ctx.segs)
    seg_rows = np.repeat(np.arange(n), len(t_grid))
    t = np.tile(t_grid, n)
    parts = []
    for h in HORIZONS:
        y = F.labels(ctx, hazard, seg_rows, t, h)
        keep = y | (rng.random(len(y)) < NEG_KEEP)
        parts.append(
            pd.DataFrame(
                {
                    "seg": seg_rows[keep],
                    "t": t[keep],
                    "horizon": h,
                    "y": y[keep].astype(int),
                    "w": np.where(y[keep], 1.0, 1 / NEG_KEEP),
                }
            )
        )
    rows = pd.concat(parts, ignore_index=True)
    X = F.build(ctx, rows.seg.to_numpy(), rows.t.to_numpy())[F.FEATURES[hazard]]
    X["horizon"] = rows.horizon.to_numpy()
    return X, rows


class Calibrated:
    """Gradient boosting fitted on earlier months, then an isotonic map fitted on later months
    with the downsampling weights, so its probabilities match the true base rate directly."""

    def __init__(self, model, isotonic):
        self.model, self.isotonic = model, isotonic

    def predict_proba(self, X):
        p = self.isotonic.predict(self.model.predict_proba(X)[:, 1])
        return np.column_stack([1 - p, p])

    @property
    def estimator(self):
        return self.model


def evaluate(y, p, w) -> dict | None:
    """PR-AUC and Brier, weighted for the downsampled negatives. None when there is no hazard to find."""
    if (np.asarray(y) * np.asarray(w)).sum() == 0:
        return None
    return {
        "pr_auc": round(float(average_precision_score(y, p, sample_weight=w)), 4),
        "brier": round(float(brier_score_loss(y, p, sample_weight=w)), 5),
    }


def pr_auc_interval(y, p, w, seg, rng: np.random.Generator, rounds: int = BOOTSTRAP_ROUNDS) -> list[float] | None:
    """95% bootstrap interval for PR-AUC, resampling whole segments (rows of one road are correlated)."""
    _, inv = np.unique(seg, return_inverse=True)
    n = inv.max() + 1 if len(inv) else 0
    scores = []
    for _ in range(rounds if n else 0):
        mult = np.bincount(rng.integers(0, n, n), minlength=n)[inv]
        keep = mult > 0
        if y[keep].sum() == 0:
            continue
        scores.append(average_precision_score(y[keep], p[keep], sample_weight=(w * mult)[keep]))
    if len(scores) < rounds // 2:
        return None
    return [round(float(np.percentile(scores, 2.5)), 4), round(float(np.percentile(scores, 97.5)), 4)]


def _cross_fitted(raw, y, w, t) -> np.ndarray:
    """Calibrated validation scores where each half of the validation period is calibrated on the
    other half, so the Brier score used to choose the model isn't scored on its own fit."""
    first = t <= np.median(t)
    out = np.empty(len(raw))
    for fit, score in ((first, ~first), (~first, first)):
        if not score.any():
            continue
        if not fit.any() or y[fit].sum() == 0:
            out[score] = raw[score]
            continue
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=MAX_PROBABILITY)
        iso.fit(raw[fit], y[fit], sample_weight=w[fit])
        out[score] = iso.predict(raw[score])
    return out


def _day(ctx: F.Context, t: int) -> str:
    return ctx.days[t].date().isoformat()


def rules_only(hazard: str, events: int, synthetic_share: float) -> dict:
    """Too few real reports to train: the rule-based baseline, used as a relative risk."""
    stamp = date.today().strftime("%Y.%m.%d")
    log(f"{hazard}: {events} real reports in the last year (< {MIN_TRAIN_EVENTS}); rule-based relative risk")
    return {
        "hazard": hazard,
        "use_model": False,
        "relative": True,
        "model": None,
        "baseline": Baseline(hazard),
        "version": f"{hazard.lower()}-rules-{stamp}",
        "algorithm": "Rule-based (hand-set weights on real weather, traffic, geology and history); relative risk",
        "training_rows": 0,
        "synthetic_share": synthetic_share,
        "metrics": {
            "chosen": "rules",
            "mode": "relative",
            "real_reports_365d": events,
            "min_to_train": MIN_TRAIN_EVENTS,
        },
        "features": F.FEATURES[hazard],
    }


def train_hazard(ctx: F.Context, hazard: str, rng: np.random.Generator, synthetic_share: float) -> dict:
    X, rows = training_rows(ctx, hazard, rng)
    t_all = rows.t.to_numpy()
    sp = make_split(int(t_all.min()), int(t_all.max()), GAP_DAYS, VALID_SHARE, TEST_SHARE)
    part = sp.assign(t_all)
    tr, va, te = part == TRAIN, part == VALID, part == TEST
    y, w = rows.y.to_numpy(), rows.w.to_numpy()
    log(
        f"{hazard}: {len(X):,} rows; positives train {int(y[tr].sum())}, validation {int(y[va].sum())}, "
        f"test {int(y[te].sum())}; {GAP_DAYS}-day gaps, {int((part == DROPPED).sum()):,} rows dropped in gaps"
    )

    base = Baseline(hazard).fit(X[tr], y[tr], w[tr], X.horizon[tr])
    base_valid = evaluate(y[va], base.predict(X[va], X.horizon[va]), w[va])

    model, model_valid = None, None
    if y[tr].sum() >= 20 and y[va].sum() >= 5 and y[te].sum() >= 5:
        cols = list(X.columns)
        hgb = HistGradientBoostingClassifier(
            max_iter=250,
            learning_rate=0.06,
            max_leaf_nodes=31,
            l2_regularization=1.0,
            random_state=SEED,
            monotonic_cst=[1 if c == "horizon" else 0 for c in cols],
        )
        hgb.fit(X[tr], y[tr])
        raw_valid = hgb.predict_proba(X[va])[:, 1]
        model_valid = evaluate(y[va], _cross_fitted(raw_valid, y[va], w[va], t_all[va]), w[va])
        # Capped below 1: the top buckets are fitted on a handful of examples, and when they all
        # happened to be positive, isotonic returns a certainty no model has ("100% risk").
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=MAX_PROBABILITY)
        iso.fit(raw_valid, y[va], sample_weight=w[va])
        model = Calibrated(hgb, iso)
    use_model = base_valid is not None and choose_model(model_valid, base_valid)

    # Test: scored once, after the choice above, and only reported.
    p_base = base.predict(X[te], X.horizon[te])
    p_model = model.predict_proba(X[te])[:, 1] if model is not None else None
    base_test = evaluate(y[te], p_base, w[te])
    model_test = evaluate(y[te], p_model, w[te]) if p_model is not None else None
    p_chosen = p_model if use_model else p_base
    by_horizon = {}
    for h in HORIZONS:
        m = (X.horizon[te] == h).to_numpy()
        by_horizon[str(h)] = {
            **(evaluate(y[te][m], p_chosen[m], w[te][m]) or {}),
            "base_rate": round(float(np.average(y[te][m], weights=w[te][m])), 5) if m.any() else None,
            "top10_capture": top_capture(y[te][m], p_chosen[m], w[te][m]),
        }
    log(
        f"{hazard}: validation baseline {base_valid}, model {model_valid} -> chosen on validation: "
        f"{'model' if use_model else 'baseline'}; test baseline {base_test}, model {model_test}"
    )
    stamp = date.today().strftime("%Y.%m.%d")
    return {
        "hazard": hazard,
        "use_model": use_model,
        "relative": False,
        "model": model,
        "baseline": base,
        "version": f"{hazard.lower()}-{'hgb' if use_model else 'baseline'}-{stamp}",
        "algorithm": (
            "HistGradientBoostingClassifier, isotonic calibration and model choice on a validation period"
            if use_model
            else "Rule-based baseline (hand-set weights, fitted level)"
        ),
        "training_rows": int(tr.sum()),
        "synthetic_share": synthetic_share,
        "metrics": {
            # Top level: the untouched test period, model and baseline side by side.
            **(model_test or {}),
            "baseline_pr_auc": (base_test or {}).get("pr_auc"),
            "baseline_brier": (base_test or {}).get("brier"),
            "test_rows": int(te.sum()),
            "test_from": _day(ctx, sp.test_start),
            "chosen": "model" if use_model else "baseline",
            "selected_on": "validation",
            "split": {
                "train_from": _day(ctx, sp.train_start),
                "train_to": _day(ctx, sp.train_end),
                "valid_from": _day(ctx, sp.valid_start),
                "valid_to": _day(ctx, sp.valid_end),
                "test_from": _day(ctx, sp.test_start),
                "test_to": _day(ctx, sp.test_end),
                "gap_days": sp.gap,
            },
            "valid": {"model": model_valid, "baseline": base_valid},
            "test_by_horizon": by_horizon,
            "test_pr_auc_ci": pr_auc_interval(y[te], p_chosen, w[te], rows.seg.to_numpy()[te], rng),
            "top10_capture": top_capture(y[te], p_chosen, w[te]),
        },
        "features": F.FEATURES[hazard],
    }


# --- real-world check (judge feedback) ------------------------------------------------------------


def _score(tr: dict, X: pd.DataFrame) -> np.ndarray:
    return tr["model"].predict_proba(X)[:, 1] if tr["use_model"] else tr["baseline"].predict(X, X.horizon)


def real_check(
    conn, trained: dict[str, dict], rng: np.random.Generator, events: pd.DataFrame | None = None
) -> dict[str, dict]:
    """Real hazards from past news (real_events, scripts/backfill_news.py), never used in training.
    Each one is scored on the day before it happened, with past data only, and ranked against the
    same random set of roads on that day. A useful model puts real hazards on its riskiest roads
    more often than chance: the share in the top 20% should beat 20%.
    `events` (hazard_type, event_date, segment_id) replaces real_events, for testing the mechanics."""
    empty = {
        "n": 0,
        "enough": False,
        "median_percentile": None,
        "top20_share": None,
        "top20_ci": None,
        "baseline_top20_share": None,
    }
    if events is None and frame(conn, "select to_regclass('public.real_events') is null as missing").missing.iloc[0]:
        log("real_events table missing: run migrate.py; skipping the real-world check")
        return {h: dict(empty) for h in trained}
    ev = (
        events
        if events is not None
        else frame(
            conn,
            """
        select hazard_type, event_date, segment_id from real_events
        where event_date between current_date - 365 and current_date - 1""",
        )
    )
    if ev.empty:
        return {h: dict(empty) for h in trained}
    have = frame(
        conn,
        "select cell_id from weather_daily where not is_forecast group by cell_id having count(*) >= %(n)s",
        {"n": HAVE_WEATHER_DAYS},
    ).cell_id
    segs = F.segments(conn, pilots_only=False)
    segs = segs[segs.cell_id.isin(set(have))]
    total = ev.groupby("hazard_type").size()
    ev = ev[ev.segment_id.isin(set(segs.id))].reset_index(drop=True)
    if ev.empty:
        return {h: {**empty, "excluded_no_weather": int(total.get(h, 0))} for h in trained}
    pool_ids = rng.choice(segs.id.to_numpy(), size=min(REAL_POOL, len(segs)), replace=False)
    use = segs[segs.id.isin(set(pool_ids) | set(ev.segment_id))].reset_index(drop=True)
    day_before = pd.to_datetime(ev.event_date) - pd.Timedelta(days=1)
    ctx = F.load(conn, use, day_before.min().date(), day_before.max().date())
    t_all = (day_before - ctx.days[0]).dt.days.to_numpy()
    pos = pd.Series(np.arange(len(use)), index=use.id)
    pool_rows = pos[pool_ids].to_numpy()
    out = {}
    for hazard, tr in trained.items():
        mask = (ev.hazard_type == hazard).to_numpy()
        n = int(mask.sum())
        excluded = int(total.get(hazard, 0)) - n
        if n == 0:
            out[hazard] = {**empty, "excluded_no_weather": excluded}
            continue
        ts = t_all[mask]
        ut = np.unique(ts)
        seg_rows = np.concatenate([np.repeat(pool_rows, len(ut)), pos[ev.segment_id[mask]].to_numpy()])
        t_rows = np.concatenate([np.tile(ut, len(pool_rows)), ts])
        X = F.build(ctx, seg_rows, t_rows)[F.FEATURES[hazard]]
        X["horizon"] = REAL_HORIZON
        col = np.searchsorted(ut, ts)
        shares = {}
        for name, p in (("chosen", _score(tr, X)), ("baseline", tr["baseline"].predict(X, X.horizon))):
            k = len(pool_rows) * len(ut)
            pool_p = p[:k].reshape(len(pool_rows), len(ut))[:, col]
            ev_p = p[k:]
            pct = (pool_p < ev_p).mean(axis=0) + 0.5 * (pool_p == ev_p).mean(axis=0)
            shares[name] = (pct, int((pct >= 1 - REAL_TOP).sum()))
        pct, hits = shares["chosen"]
        out[hazard] = {
            "n": n,
            "enough": n >= REAL_MIN_EVENTS,
            "horizon_days": REAL_HORIZON,
            "pool": len(pool_rows),
            "excluded_no_weather": excluded,
            "median_percentile": round(float(np.median(pct)), 4),
            "top20_share": round(hits / n, 4),
            "top20_ci": wilson(hits, n),
            "baseline_top20_share": round(shares["baseline"][1] / n, 4),
        }
        log(f"{hazard}: real-world check on {n} news hazards: {out[hazard]}")
    return out


# --- prediction (T6.4) ---------------------------------------------------------------------------


def top_factors(contrib: pd.DataFrame, X: pd.DataFrame, k: int = 3) -> list[list[list]]:
    """The k features pushing risk up the most, with their raw values (labels come from i18n).
    Stored compact as [feature, value, direction] (migration 0006); the API expands them.
    Vectorised: one argsort and two gathers, no per-row pandas access."""
    names = list(contrib.columns)
    vals = contrib.to_numpy()
    raw = np.nan_to_num(X[names].to_numpy(dtype=float))
    order = np.argsort(-vals, axis=1)[:, :k]
    rows = np.arange(len(vals))[:, None]
    picked_vals, picked_raw = vals[rows, order], raw[rows, order]
    picked_raw = np.where(np.abs(picked_raw) < 10, np.round(picked_raw, 2), np.round(picked_raw))
    return [
        [[names[j], float(v), 1 if c >= 0 else -1] for j, v, c in zip(o, r, cv, strict=True)]
        for o, r, cv in zip(order, picked_raw, picked_vals, strict=True)
    ]


def explain(trained: dict, X: pd.DataFrame) -> pd.DataFrame:
    if not trained["use_model"]:
        return trained["baseline"].factors(X)
    import shap  # heavy import, only needed when a trained model is active

    est = trained["model"].estimator
    values = shap.TreeExplainer(est).shap_values(X)
    values = values[1] if isinstance(values, list) else values
    return pd.DataFrame(values, columns=X.columns).drop(columns=["horizon"])


def predict_all(conn, trained: dict[str, dict]) -> pd.DataFrame:
    segs = F.segments(conn, pilots_only=False)
    today = date.today()
    ctx = F.load(conn, segs, today, today)
    rows = np.arange(len(segs))
    base = F.build(ctx, rows, np.zeros(len(segs), dtype=int))
    out = []
    for hazard, tr in trained.items():
        for h in HORIZONS:
            X = base[F.FEATURES[hazard]].copy()
            X["horizon"] = h
            p = tr["model"].predict_proba(X)[:, 1] if tr["use_model"] else tr["baseline"].predict(X, h)
            if tr.get("relative"):
                p = pd.Series(p).rank(pct=True, method="average").to_numpy()  # percentile across Perak
                levels = np.array([relative_level(v) for v in p])
            else:
                levels = np.array([risk_level(v) for v in p])
            # Reasons only where someone looks: Medium risk and above (saves most of the table's space).
            shown = levels != "LOW"
            factors = [[] for _ in range(len(p))]
            if shown.any():
                for i, f in zip(
                    np.flatnonzero(shown),
                    top_factors(explain(tr, X[shown]), X[shown].drop(columns=["horizon"])),
                    strict=True,
                ):
                    factors[i] = f
            out.append(
                pd.DataFrame(
                    {
                        "segment_id": segs.id.to_numpy(),
                        "hazard_type": hazard,
                        "horizon_days": h,
                        "probability": np.round(p, 4),
                        "risk_level": levels,
                        "top_factors": factors,
                        "model_version": tr["version"],
                    }
                )
            )
        log(f"predicted {hazard}")
    return pd.concat(out, ignore_index=True)


def relative_level(percentile: float) -> str:
    return next(level for floor, level in RELATIVE_LEVELS if percentile >= floor)


def write(conn, preds: pd.DataFrame, trained: dict[str, dict]) -> None:
    now = datetime.now(UTC)
    cols = "segment_id, hazard_type, horizon_days, probability, risk_level, top_factors, model_version, generated_at"
    with conn.cursor() as cur:
        # Stage, then truncate and insert: truncate frees the old rows' space at once, which a delete
        # doesn't (500 MB cap), and the table is only locked for the final insert, not the upload.
        cur.execute("create temp table predictions_stage (like predictions) on commit drop")
        with cur.copy(f"copy predictions_stage ({cols}) from stdin") as cp:
            for r in preds.itertuples():
                cp.write_row(
                    (
                        r.segment_id,
                        r.hazard_type,
                        r.horizon_days,
                        float(r.probability),
                        r.risk_level,
                        json.dumps(r.top_factors),
                        r.model_version,
                        now,
                    )
                )
        cur.execute("truncate predictions")
        cur.execute(f"insert into predictions ({cols}) select {cols} from predictions_stage")
        for tr in trained.values():
            cur.execute("update model_versions set is_active = false where hazard_type = %s", (tr["hazard"],))
            cur.execute(
                """
                insert into model_versions (version, hazard_type, algorithm, trained_at, training_rows,
                                            synthetic_share, metrics, features, limitations, is_active)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, true)
                on conflict (version) do update set algorithm = excluded.algorithm, trained_at = excluded.trained_at,
                    training_rows = excluded.training_rows, synthetic_share = excluded.synthetic_share,
                    metrics = excluded.metrics, features = excluded.features, limitations = excluded.limitations,
                    is_active = true""",
                (
                    tr["version"],
                    tr["hazard"],
                    tr["algorithm"],
                    now,
                    tr["training_rows"],
                    tr["synthetic_share"],
                    json.dumps(tr["metrics"]),
                    tr["features"],
                    limitations(tr),
                ),
            )
    conn.commit()
    with conn.cursor() as cur:
        # concurrently: the dashboard and priority list keep reading the old rows meanwhile
        cur.execute("refresh materialized view concurrently segment_components")
    conn.commit()


def limitations(tr: dict) -> str:
    parts = []
    if tr.get("relative"):
        parts.append(
            f"Rule-based: only {tr['metrics']['real_reports_365d']} real reports of this hazard in Perak in the last "
            f"year, fewer than the {MIN_TRAIN_EVENTS} needed to train. The rules use real weather, traffic estimates, "
            "geology and report history. Risk is relative (a road's rank across Perak), not a probability."
        )
    elif tr["synthetic_share"] >= 0.5:
        parts.append(f"Only {1 - tr['synthetic_share']:.0%} of the training rows are real reports; accuracy will change as more come in.")
    if not tr.get("relative"):
        parts.append("Trained on Perak's roads, using real reports and weather.")
    if tr["hazard"] == "SINKHOLE":
        parts.append(
            "Limestone and old mining land combine approximate hand-drawn outlines with OpenStreetMap features, "
            "not JMG survey data."
        )
    if not tr["use_model"] and not tr.get("relative"):
        parts.append("The trained model did not beat this baseline on the validation period, so the baseline is used.")
    rc = tr["metrics"].get("real_check") or {}
    if rc.get("enough"):
        parts.append(
            f"On {rc['n']} real hazards from past news, {rc['top20_share']:.0%} were on the riskiest 20% of roads "
            "(random would be 20%); news covers busy roads more, so this is a rough check."
        )
    elif rc.get("n"):
        parts.append(f"Only {rc['n']} real hazards from the news so far: too few to check real-world accuracy.")
    else:
        parts.append("Not yet checked against real hazard records.")
    return " ".join(parts)


def main(dry_run: bool = False) -> None:
    rng = np.random.default_rng(SEED)
    with connect() as conn:
        share = frame(
            conn,
            """
            select coalesce(avg(case when is_synthetic then 1.0 else 0.0 end), 0) as s from incidents
            where status not in ('REJECTED', 'DUPLICATE')""",
        ).s.iloc[0]
        counts = frame(
            conn,
            """
            select hazard_type, count(*) as n from incidents
            where status not in ('REJECTED', 'DUPLICATE') and reported_at > now() - interval '365 days'
            group by hazard_type""",
        )
        events = dict(zip(counts.hazard_type, counts.n.astype(int), strict=True))
        trained = {
            h: rules_only(h, events.get(h, 0), float(share)) for h in F.HAZARDS if events.get(h, 0) < MIN_TRAIN_EVENTS
        }
        if len(trained) < len(F.HAZARDS):  # enough real reports for at least one hazard: train it
            segs = F.segments(conn, pilots_only=True)
            end = date.today() - timedelta(days=1)
            ctx = F.load(conn, segs, end - timedelta(days=HISTORY_DAYS - 1), end)
            log(f"{len(segs):,} Perak segments, {len(ctx.days)} days; synthetic share {float(share):.0%}")
            for h in F.HAZARDS:
                if h not in trained:
                    trained[h] = train_hazard(ctx, h, rng, float(share))
        trained = {h: trained[h] for h in F.HAZARDS}
        for hazard, check in real_check(conn, trained, rng).items():
            trained[hazard]["metrics"]["real_check"] = check
        if dry_run:  # evaluate only: nothing is written
            for tr in trained.values():
                log(f"{tr['hazard']} metrics: {json.dumps(tr['metrics'])}")
            return
        preds = predict_all(conn, trained)
        write(conn, preds, trained)
        log(f"wrote {len(preds):,} predictions; risk levels: {preds.risk_level.value_counts().to_dict()}")


if __name__ == "__main__":
    import sys

    main(dry_run="--dry-run" in sys.argv)
