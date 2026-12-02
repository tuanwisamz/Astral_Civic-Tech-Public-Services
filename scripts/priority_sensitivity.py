"""How much the priority ranking depends on its weights (judge feedback: validate the weights).

    .venv\\Scripts\\python scripts\\priority_sensitivity.py [--top 50]

Read-only. For each pilot area it ranks every road with the default weight profile, then changes
one weight at a time (x0.5, x0.75, x1.25, x1.5, the others re-normalised) and ranks again. For
each change it reports how many of the top 10 and top 20 roads stay in the top 10 and top 20,
Kendall's tau over the default top roads, and whether the #1 road changes.
Writes data/raw/priority_sensitivity_<date>.csv (gitignored) and prints a summary.
"""

import argparse
import asyncio
import csv
from datetime import date

import common  # puts server/ on the path
from app.core import db
from app.queries import priority as ranking
from app.services.priority import COMPONENTS, normalise_weights

# Perak areas to test: the UTP focus area and two districts (Kinta around Ipoh, and Larut, Matang
# dan Selama around Taiping, newly loaded with every road).
AREAS = {
    "UTP": "s.pilot = 'UTP'",
    "KINTA": "s.district_id = (select id from districts where name = 'Kinta')",
    "LARUT": "s.district_id = (select id from districts where name = 'Larut, Matang dan Selama')",
}
PILOTS = tuple(AREAS)
FACTORS = (0.5, 0.75, 1.25, 1.5)
STABLE_TOP10 = 8  # "stable" = at least 8 of the top 10 stay in the top 10
ALL_ROADS = 100_000


def scaled(weights: dict[str, float], name: str, factor: float) -> dict[str, float]:
    w = normalise_weights(weights)
    return normalise_weights({**w, name: w[name] * factor})


def overlap(a: list, b: list, k: int) -> int:
    return len(set(a[:k]) & set(b[:k]))


def kendall_tau(base: list, other: list, k: int) -> float:
    """Tau-a between the two orders of the base top-k roads. A road missing from `other` counts
    as ranked after every road that is present."""
    roads = base[:k]
    where = {r: i for i, r in enumerate(other)}
    pos = [where.get(r, len(other)) for r in roads]
    n = len(roads)
    if n < 2:
        return 1.0
    score = 0
    for i in range(n):
        for j in range(i + 1, n):
            # In base, i is ahead of j. Agreement when other agrees; a tie (both missing) counts 0.
            score += (pos[i] < pos[j]) - (pos[i] > pos[j])
    return round(score / (n * (n - 1) / 2), 3)


def compare(base: list, other: list, top: int) -> dict:
    return {
        "top10_kept": overlap(base, other, 10),
        "top20_kept": overlap(base, other, 20),
        "kendall_tau": kendall_tau(base, other, top),
        "first_changed": bool(base and other and base[0] != other[0]),
    }


def stable_range(rows: list[dict], pilot: str, name: str) -> str:
    """The changes to one weight that keep the top 10 stable, as text for the summary."""
    ok = [r["factor"] for r in rows if r["pilot"] == pilot and r["weight"] == name and r["top10_kept"] >= STABLE_TOP10]
    if len(ok) == len(FACTORS):
        return "stable for every change tested (x0.5 to x1.5)"
    if not ok:
        return "changes the top 10 even at x0.75 or x1.25"
    return "stable at " + ", ".join(f"x{f}" for f in ok)


async def order(session, weights: dict[str, float], pilot: str) -> list[int]:
    items, _ = await ranking.rank(session, weights, "true", AREAS[pilot], {}, limit=ALL_ROADS)
    return [i["segment_id"] for i in items]


async def main(top: int) -> None:
    db.get_engine()
    rows = []
    async with db._sessionmaker() as session:
        profile = await ranking.default_profile(session)
        weights = normalise_weights(profile["weights"])
        print(f"Profile: {profile['name']}  " + "  ".join(f"{k} {v:.2f}" for k, v in weights.items()))
        for pilot in PILOTS:
            base = await order(session, weights, pilot)
            if not base:
                print(f"{pilot}: no ranked roads, skipped")
                continue
            print(f"\n{pilot}: {len(base):,} roads")
            print(f"  {'weight':<12}{'change':>7}{'top10':>7}{'top20':>7}{'tau':>8}  #1 changed")
            for name in COMPONENTS:
                for factor in FACTORS:
                    other = await order(session, scaled(weights, name, factor), pilot)
                    row = {
                        "pilot": pilot,
                        "roads": len(base),
                        "weight": name,
                        "factor": factor,
                        **compare(base, other, top),
                    }
                    rows.append(row)
                    print(
                        f"  {name:<12}{'x' + str(factor):>7}{row['top10_kept']:>5}/10{row['top20_kept']:>5}/20"
                        f"{row['kendall_tau']:>8}  {'yes' if row['first_changed'] else 'no'}"
                    )
    if not rows:
        print("Nothing ranked. Is segment_components refreshed?")
        return
    path = common.RAW / f"priority_sensitivity_{date.today():%Y%m%d}.csv"
    common.RAW.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nSummary (stable = at least {STABLE_TOP10} of the top 10 stay):")
    for pilot in sorted({r["pilot"] for r in rows}, key=PILOTS.index):
        print(f"  {pilot}")
        for name in COMPONENTS:
            print(f"    {name:<12}{stable_range(rows, pilot, name)}")
    print(f"\nWrote {path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--top", type=int, default=50, help="roads compared by Kendall's tau")
    asyncio.run(main(p.parse_args().top))
