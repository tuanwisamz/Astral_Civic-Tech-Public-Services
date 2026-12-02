"""Load test (judge point 6): how fast the API answers with 1, 10 and 25 people using it at once.

    1. Start the API on localhost as a Perak officer (server/.env: APP_ENV=development,
       DEV_AUTH_ROLE=officer, DEV_AUTH_STATE=A), with no --reload:
           cd server && ..\\.venv\\Scripts\\uvicorn app.main:app --port 8000
    2. .venv\\Scripts\\python scripts\\load_test.py [--seconds 30] [--users 1 10 25] [--skip dashboard]

GET requests only, so nothing is written. Each simulated person opens a screen, waits 1 s and
opens the next: the map around UTP (roads, then hazards), the priority list for Perak Tengah,
the dashboard, and the health check. Each person sends its own X-Forwarded-For address so the
per-person rate limits apply as they would for real people (uvicorn trusts it from 127.0.0.1).

Targets, spec NFR-02: map area queries under 500 ms; a district's priority ranking under 5 s.
Writes data/raw/load_test_<date>.csv.
"""

import argparse
import asyncio
import csv
import statistics
import time
from datetime import date

import httpx
from common import RAW

UTP_VIEW = "100.93,4.35,101.01,4.42"  # about 9 x 8 km around UTP: one phone or laptop screen
STEPS = (1, 10, 25)
THINK_S = 1.0
TARGET_MS = {"map_segments": 500, "map_incidents": 500, "priority": 5000}


def screens(district_id: str) -> list[tuple[str, str]]:
    return [
        ("map_segments", f"/map/segments?bbox={UTP_VIEW}&zoom=14"),
        ("map_incidents", f"/map/incidents?bbox={UTP_VIEW}"),
        ("priority", f"/priority?state=A&district={district_id}&limit=50"),
        ("dashboard", "/dashboard/summary?state=A"),
        ("health", "/health"),
    ]


async def person(client: httpx.AsyncClient, n: int, plan, stop_at: float, out: list) -> None:
    headers = {"X-Forwarded-For": f"10.0.{n // 250}.{n % 250 + 1}"}
    i = n  # start people on different screens
    while time.monotonic() < stop_at:
        name, path = plan[i % len(plan)]
        t0 = time.perf_counter()
        try:
            res = await client.get(path, headers=headers)
            status = res.status_code
        except httpx.HTTPError:
            status = 0
        out.append((name, (time.perf_counter() - t0) * 1000, status))
        i += 1
        await asyncio.sleep(THINK_S)


def pct(values: list[float], q: float) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


async def main(base: str, seconds: int, skip: set[str], steps: tuple[int, ...]) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=60) as client:
        try:
            districts = (await client.get("/meta/districts", params={"state": "A"})).json()
        except httpx.HTTPError as exc:
            raise SystemExit(f"Can't reach the API at {base} ({exc}). Start it first; see the top of this file.")
        district = next(d["id"] for d in districts if d["name"].lower() == "perak tengah")
        me = await client.get("/me")
        if me.status_code != 200 or me.json().get("role") != "officer":
            raise SystemExit("The API must run with DEV_AUTH_ROLE=officer and DEV_AUTH_STATE=A (see the top of this file).")
        plan = [p for p in screens(district) if p[0] not in skip]
        await client.get("/priority", params={"state": "A", "district": district})  # warm up the pool

        rows = []
        for users in steps:
            out: list = []
            stop_at = time.monotonic() + seconds
            await asyncio.gather(*(person(client, n, plan, stop_at, out) for n in range(users)))
            print(f"\n{users} at once, {seconds} s, {len(out)} requests")
            print(f"  {'endpoint':<14} {'n':>5} {'p50 ms':>8} {'p95 ms':>8} {'max ms':>8} {'errors':>7}  target")
            for name, _ in plan:
                ms = sorted(m for e, m, s in out if e == name and s == 200)
                errors = sum(1 for e, _, s in out if e == name and s != 200)
                limited = sum(1 for e, _, s in out if e == name and s == 429)
                if not ms:
                    print(f"  {name:<14} no successful requests ({errors} errors)")
                    continue
                p50, p95 = pct(ms, 50), pct(ms, 95)
                target = TARGET_MS.get(name)
                verdict = "" if target is None else ("met" if p95 < target else "MISSED") + f" (< {target} ms)"
                print(f"  {name:<14} {len(ms):>5} {p50:>8.0f} {p95:>8.0f} {ms[-1]:>8.0f} {errors:>7}  {verdict}")
                rows.append(
                    {
                        "users": users,
                        "endpoint": name,
                        "requests": len(ms) + errors,
                        "p50_ms": round(p50),
                        "p95_ms": round(p95),
                        "max_ms": round(ms[-1]),
                        "errors": errors,
                        "rate_limited": limited,
                        "target_ms": target or "",
                        "met": "" if target is None else p95 < target,
                    }
                )

    suffix = "_without_" + "_".join(sorted(skip)) if skip else ""
    path = RAW / f"load_test_{date.today():%Y%m%d}{suffix}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nWrote {path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--skip", nargs="*", default=[], help="endpoints to leave out, e.g. dashboard")
    ap.add_argument("--users", nargs="*", type=int, default=list(STEPS), help="people at once, per step")
    a = ap.parse_args()
    asyncio.run(main(a.base, a.seconds, set(a.skip), tuple(a.users)))
