# Smart Analysis Road

Decision support for JKR: which road to fix first, and which agency owns it.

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
docker compose up -d                                   # PostGIS on localhost:54322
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
`scripts/requirements.txt` and `server/requirements-ml.txt` first.

```powershell
.venv\Scripts\python scripts\extract_osm.py          # Geofabrik extract → data/raw/*.parquet
.venv\Scripts\python scripts\build_network.py        # states, districts, agencies, road segments
.venv\Scripts\python scripts\backfill_weather.py     # 12 months of rain and wind for the pilots
cd server
..\.venv\Scripts\python -m app.ml.synthetic           # demo incidents, labelled DEMO DATA
..\.venv\Scripts\python -m app.ml.models              # train, predict, refresh priority
```

After that the jobs keep it current. GitHub Actions runs them on a schedule straight against
Supabase (`.github/workflows/cron-jobs.yml`, `ml-nightly.yml` at 02:00 MYT), and
`job-watchdog.yml` emails you if one stops. To run one by hand:
`.venv\Scripts\python scripts\run_job.py weather` (or warnings, forecast, flood, news, traffic,
priority, cleanup).

Real-world check for the model. Run these locally, once a day, until the news backfill says
nothing is left. Each run stays inside the free Gemini and Open-Meteo quotas.

```powershell
.venv\Scripts\python scripts\backfill_news.py --max-calls 200          # real hazards from 12 months of news
.venv\Scripts\python scripts\backfill_weather.py --cells-from-events   # weather where they happened
cd server; ..\.venv\Scripts\python -m app.ml.models --dry-run          # train and evaluate, write nothing
```

Ownership check sample (spec §10): `.venv\Scripts\python scripts\sample_jurisdiction_check.py`
writes 50 roads to `data/raw/`. Check each one against an official source, then record it in the
app with **Confirm owner** or **Correct owner**.

Weight sensitivity (read-only): `.venv\Scripts\python scripts\priority_sensitivity.py` ranks each pilot
area with each weight at ×0.5 to ×1.5 and writes `data/raw/priority_sensitivity_<date>.csv`. The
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

Every P0 and P1 feature is built and runs on Supabase: road ownership for the Peninsula, live
priority ranking, public reporting with photo checks, zones, road analysis, the prediction
model, the ingestion jobs, the AI summary and assistant, Bahasa Melayu and the onboarding tour.
Incidents are demo data, labelled DEMO DATA, until real reports arrive.

The model is chosen on a validation period, scored once on an untouched test period (30-day gaps
between them), and checked against real hazards from past news. Every road owner is
**Provisional** until an officer checks it against an official source. The weights are stable
under ±50% changes (§11.1), officers can vote on each road's priority, and deadlines that no agency
has confirmed are marked "(assumed)".

Operations:
- Late or stuck data jobs show on the Admin page, and GitHub emails the team about them.
- Failed jobs retry twice.
- Manual backups have a tested restore.
- A load test drove a dashboard fix.
- Tests prove production refuses the developer sign-in shortcut.

Still to do, and needing people rather than code (live counts on 2 Dec 2026):
- **News backfill:** 0 real hazards so far. Run `backfill_news.py` daily until it reports nothing left.
- **Ownership checks:** 0 of the 50 sample roads checked. Record each one with **Confirm owner** or **Correct owner**.
- **User testing:** no session yet (0 votes, 0 timed reports). Follow `docs/user-testing.md`.
- After each push, redeploy the API (Render) and the site (Netlify), so the live site runs the same code.
