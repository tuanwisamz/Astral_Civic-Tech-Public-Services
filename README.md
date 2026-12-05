# Smart Analysis Road

Decision support for JKR in Perak: which road to fix first, and which agency owns it. Perak only,
on real data (no demo data).

| Folder | What |
|---|---|
| `Client/astral/` | React + Vite + Tailwind (TypeScript) |
| `server/` | FastAPI API, SQL migrations, ingestion jobs (`app/ingest/`), ML (`app/ml/`), tests |
| `scripts/` | Loaders (OSM, road network, weather and news backfill), evidence checks, and operations (run a job, job check, backup, restore drill, load test) |
| `data/` | Approximate karst and ex-mining polygons (`geology.geojson`); `data/raw/` is gitignored |
| `docker-compose.yml` | Local PostGIS, used by the tests |
| `render.yaml`, `netlify.toml` | Deploy settings for the API (Render) and the client (Netlify) |

## Run locally

One-time setup:

```powershell
docker compose up -d                                   # PostGIS on localhost:55432
Copy-Item server\.env.example server\.env              # then set DEV_AUTH_ROLE=officer, DEV_AUTH_STATE=A
Copy-Item Client\astral\.env.example Client\astral\.env.local
.venv\Scripts\python -m pip install -r server\requirements-dev.txt
cd server; ..\.venv\Scripts\python migrate.py; cd ..
cd Client\astral; npm install; cd ..\..
```

Then one command each (T0.1):

```powershell
cd server; ..\.venv\Scripts\python -m uvicorn app.main:app --reload   # http://localhost:8000/docs
cd Client\astral; npm run dev                                         # http://localhost:5173
```

If the API doesn't pick up a backend change, stop it and start it again: `--reload` has been
unreliable on Windows here.

**Live data while presenting:** set `LIVE_JOBS=1` in `server/.env` and the API refreshes the
weather and flood warnings (every 15 min), news (30 min) and traffic (60 min) itself, instead of
waiting for GitHub's cron, which runs hours late. The live map polls and shows "Live · updated".

**Drive & Record** (`/drive`, officers and admins): the phone camera checks a frame every 25 m
while driving; Gemini looks at 6 frames per call, within `DRIVE_AI_DAILY_LIMIT` calls a day
(default 200). Finds are saved as Reported (source "Officer drive") for an officer to verify. The
camera needs HTTPS, so use the deployed site on a phone (or `localhost` on a laptop).

## Accounts

The app has its own Sign in, Register and Forgot password pages, built on Clerk (`src/pages/auth/`).
Registering always creates a public reporter; an admin grants staff roles on the Admin page.

- **With Clerk:** set `VITE_CLERK_PUBLISHABLE_KEY` in `Client/astral/.env.local`, and
  `CLERK_JWKS_URL` and `CLERK_SECRET_KEY` in `server/.env`. Then remove `DEV_AUTH_ROLE`.
- **Without Clerk** (local development only): the account pages say sign-in isn't connected,
  every page is reachable, and the API acts as `DEV_AUTH_ROLE`. The bypass only works when
  `APP_ENV=development`.

## Load data

Run from the repo root, in this order, the first time a database is set up. Install
`scripts/requirements.txt` and `server/requirements-ml.txt` first. Take a backup before
rebuilding a live database (`backup_db.py`, below).

```powershell
.venv\Scripts\python scripts\extract_osm.py          # Geofabrik extract → Perak roads, towns, geology
.venv\Scripts\python scripts\build_network.py        # Perak districts, councils, road segments (keeps real records)
.venv\Scripts\python scripts\backfill_weather.py     # 12 months of rain and wind for every Perak cell
cd server
..\.venv\Scripts\python -m app.ml.models              # predict (rule-based until enough real reports), refresh priority
```

There is no demo data: `app.ml.synthetic` is retired and refuses to run without `--allow-demo`.

After that the jobs keep it current. GitHub Actions runs them on a schedule straight against
Supabase (`.github/workflows/cron-jobs.yml`, `ml-nightly.yml` at 02:00 MYT), and
`job-watchdog.yml` emails you if one stops. To run one by hand:
`.venv\Scripts\python scripts\run_job.py weather` (or warnings, forecast, flood, news, traffic,
priority, cleanup).

Real Perak hazards and crashes from past news. Run these locally, once a day, until the news
backfill says nothing is left. Each run stays inside the free Gemini and Open-Meteo quotas.

```powershell
.venv\Scripts\python scripts\backfill_news.py --max-calls 200          # 12 months of hazards, 36 of crashes
.venv\Scripts\python scripts\import_news_hazards.py --apply            # hand-checked Perak hazards from news (data/perak_hazard_news.json)
.venv\Scripts\python scripts\backfill_weather.py --cells-from-events   # weather where they happened
cd server; ..\.venv\Scripts\python -m app.ml.models --dry-run          # train and evaluate, write nothing
```

Ownership check sample (spec §10): `.venv\Scripts\python scripts\sample_jurisdiction_check.py`
writes 50 roads to `data/raw/`. Check each one against an official source, then record it in the
app with **Confirm owner** or **Correct owner**.

Weight sensitivity (read-only): `.venv\Scripts\python scripts\priority_sensitivity.py` ranks the UTP
area, Kinta and Larut, Matang dan Selama with each weight at ×0.5 to ×1.5 and writes `data/raw/priority_sensitivity_<date>.csv`. The
latest result is in `docs/architechture.md` §11.1.

User testing: follow `docs/user-testing.md`. Results show on the Admin page under **Ranking
feedback** and **Reporting performance**.

Operations (`docs/architechture.md` §17):
- Back up before demos: `.venv\Scripts\python scripts\backup_db.py`. It saves to `%USERPROFILE%\AstralBackups`.
- Prove a backup restores: `scripts\restore_drill.py`. It needs Docker.
- Check the data jobs: `scripts\check_jobs.py`. GitHub also runs this every 3 hours and emails you when a job has stopped.
- Load test: `scripts\load_test.py`, against a localhost API running as `DEV_AUTH_ROLE=officer`.

## Design

UI work follows `Client/astral/DESIGN.md` (the "Road paint" system). Read it before adding a screen.

## Checks

```powershell
cd server; ..\.venv\Scripts\python -m ruff check .; ..\.venv\Scripts\python -m pytest -q
cd Client\astral; npm run lint; npm run build
```

## Status

Every P0 and P1 feature is built and runs on Supabase: road ownership for every road in Perak, live
priority ranking, public reporting with photo checks, zones, road analysis, the prediction
model, the ingestion jobs, the AI summary and assistant, Bahasa Melayu and the onboarding tour.
Everything shown is real or marked as estimated: there is no demo data. Hazards come from app
reports and Perak news; crashes from news (and police CSVs when imported); traffic volume is an
estimate on JKR's ATJ 8/86 bands until RTVM counts are imported. Predictions are rule-based
(a road's risk relative to the rest of Perak) until 30 real reports of a hazard exist.

Predictions are checked against real hazards from past news. Once a hazard has enough real
reports, a trained model is chosen on a validation period and scored once on an untouched test
period (30-day gaps between them). Every road owner is
**Provisional** until an officer checks it against an official source. Where real reports exist
(UTP, Kinta) the top 10 holds under ±50% weight changes; where none exist yet (Taiping) it moves
(§11.1). Officers can vote on each road's priority, and deadlines that no agency
has confirmed are marked "(assumed)".

Operations:
- Late or stuck data jobs show on the Admin page, and GitHub emails the team about them.
- Failed jobs retry twice.
- Manual backups have a tested restore.
- A load test drove a dashboard fix.
- Tests prove production refuses the developer sign-in shortcut.

Still to do, and needing people rather than code (live counts on 2 Dec 2026):
- **News backfill:** 3 real Perak hazards and 26 crashes so far; 877 news items still to read. Run
  `backfill_news.py` daily until it reports nothing left.
- **Ownership checks:** 0 of the 50 Perak sample roads checked
  (`data/raw/jurisdiction_sample_20261202.csv`). Record each one with **Confirm owner** or **Correct owner**.
- **User testing:** no session yet (0 votes, 0 timed reports). Follow `docs/user-testing.md`.
- After each push, redeploy the API (Render) and the site (Netlify), so the live site runs the same code.
