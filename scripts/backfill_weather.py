"""T5.2 backfill, moved to M2 by the plan: 12 months of daily rain and wind for the pilot cells
(the synthetic generator and the models need history), then today's forecast for every cell.
Cells that already hold most of a year of history are skipped, so adding a pilot area only
fetches its new cells.

    .venv\\Scripts\\python scripts\\backfill_weather.py
    .venv\\Scripts\\python scripts\\backfill_weather.py --cells-from-events [--max-cells 300]

--cells-from-events fetches the same year of history for the cells of the real news hazards
(scripts/backfill_news.py), so the real-world check scores them with real weather. A year costs
about 26 Open-Meteo calls per cell, so --max-cells keeps a run inside the ~10,000 daily calls.
"""

import argparse
import asyncio
from datetime import date, timedelta

import common  # noqa: F401  (puts server/ on the path)
from app.core import db
from app.ingest import weather
from app.services import usage

HAVE_HISTORY_DAYS = 300  # a cell with this many observed days is already backfilled
ARCHIVE_LAG_DAYS = 6  # the archive trails real time by a few days; past_days covers the gap


PILOT_CELLS = "select distinct cell_id from road_segments where pilot is not null"
EVENT_CELLS = """select distinct s.cell_id from real_events e join road_segments s on s.id = e.segment_id
                 where s.cell_id is not null"""


async def main(from_events: bool = False, max_cells: int | None = None) -> None:
    db.get_engine()
    async with db._sessionmaker() as session:
        cells = [r["cell_id"] for r in await db.rows(session, f"""
            select c.cell_id from ({EVENT_CELLS if from_events else PILOT_CELLS}) c
            where (select count(*) from weather_daily w where w.cell_id = c.cell_id and not w.is_forecast)
                  < :have order by 1""", have=HAVE_HISTORY_DAYS)]
        if max_cells is not None and len(cells) > max_cells:
            print(f"{len(cells) - max_cells} cells left for the next run (--max-cells {max_cells})")
            cells = cells[:max_cells]
        end = date.today() - timedelta(days=ARCHIVE_LAG_DAYS)
        start = end - timedelta(days=365)
        print(f"archive {start}..{end} for {len(cells)} {'real-event' if from_events else 'pilot'} cells")
        if from_events and not cells:
            return
        rows = await weather.fetch_cells(cells, archive=(start, end))
        await weather.save_weather(session, rows)
        # A year per location counts as many calls (about 26 per location per year).
        await usage.bump(session, "open_meteo", by=len(cells) * 26)
        await session.commit()
        print(f"stored {len(rows):,} cell-days of history")
        if from_events:
            return  # the daily forecast job already covers every cell
        result = await weather.weather(session)
        print(f"forecast run: {result.items:,} cell-days for all cells, {result.quota_used} calls")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cells-from-events", action="store_true", help="cells of the real news hazards")
    p.add_argument("--max-cells", type=int, default=300, help="with --cells-from-events: cells per run")
    a = p.parse_args()
    asyncio.run(main(a.cells_from_events, a.max_cells if a.cells_from_events else None))
