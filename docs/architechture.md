# Smart Analysis Road — Architecture

## 1. Tech Stack

### Frontend

- React + Vite + Tailwind (TypeScript)
- Map: Leaflet + react-leaflet, OpenStreetMap tiles (dev) or TomTom tiles (within the free 50k tiles/day); leaflet.markercluster; leaflet.heat (P1)
- Charts: Recharts
- Data fetching: TanStack Query
- Routing: React Router
- Auth UI: @clerk/clerk-react hooks (`useSignIn`, `useSignUp`) behind our own Sign in, Register and Forgot password pages; Clerk's prebuilt forms are not used
- Fonts: Barlow and Barlow Condensed, self-hosted with @fontsource (no external font request)
- i18n: react-i18next (EN / BM)
- Image compression: browser-image-compression (≤ 1280 px, WebP, about 150 KB)

### Backend

- FastAPI (Python 3.11) + Uvicorn
- Database access: SQLAlchemy 2 + GeoAlchemy2 + asyncpg, connecting to Supabase Postgres through its pooler
- Pydantic v2 schemas
- Clerk login-token (JWT) verification against Clerk's public keys (PyJWT)
- ML: scikit-learn, pandas, joblib, shap (optional)
- Geo: shapely, pyproj, pyrosm
- HTTP and feeds: httpx, feedparser
- AI SDK: google-genai
- Rate limiting: per-minute limits in our own middleware (`core/ratelimit.py`, on the `limits` library); daily limits in Postgres (`services/usage.py`)

### Database

- Supabase (free plan): Postgres + **PostGIS** extension, plus a Storage bucket `report-photos` (private)

### Auth

- Clerk (free Hobby plan)
- Roles stored in `publicMetadata`: `role`, `state_code`, `district_id`, `agency_id`
- Clerk settings: email address required, password on, email verification by 6-digit code, Google social connection, password reset by email code, self-sign-up on. New sign-ups have no role and are treated as `public`; an admin assigns staff roles

### API

- **AI model: Gemini** (Google AI Studio free tier)
  - `gemini-3.6-flash`: photo classification and the assistant agent (function calling)
  - `gemini-3.5-flash-lite`: news extraction and explanations (bulk, cheap)
  - Do **not** use `gemini-2.5-*` (scheduled shutdown 16 Oct 2026). Keep model IDs in environment variables.
- **Machine learning:** one gradient-boosting classifier per hazard (scikit-learn), with a rule-based baseline until enough labelled data exists
- **AI agent:** Gemini "Decision Assistant" with read-only function tools
- **External APIs:** data.gov.my, Open-Meteo, TomTom Traffic, Nominatim, Google News RSS, Reddit API

### Hosting (free)

- Frontend: Netlify (`netlify.toml`).
- API: production runs on a localhost PC for the pilot. `render.yaml` also deploys it to Render's free plan (Singapore), which sleeps when idle.
- Scheduled jobs run in GitHub Actions and write straight to Supabase (`cron-jobs.yml` → `scripts/run_job.py`), so they work while the API is offline.
- `ml-nightly.yml` trains and predicts at 02:00 MYT. `job-watchdog.yml` checks every 3 hours that the jobs are still running (§17).
- The daily `cleanup` job also keeps the free Supabase project from pausing.

---

## 2. System Context

```mermaid
flowchart LR
  subgraph Users
    P[Public reporter<br/>mobile web]
    O[JKR officer / stakeholder / admin<br/>dashboard]
  end
  FE[React + Vite + Tailwind<br/>Netlify]
  CL[Clerk Auth]
  BE[FastAPI backend<br/>localhost, or Render free]
  DB[(Supabase Postgres + PostGIS)]
  ST[(Supabase Storage<br/>report photos)]
  GM[Gemini API<br/>3.6 Flash / 3.5 Flash-Lite]
  NOM[Nominatim<br/>addresses]
  subgraph GH[GitHub Actions]
    JOBS[Data jobs<br/>cron-jobs.yml]
    ML[Train + predict<br/>ml-nightly.yml]
    WD[Job watchdog<br/>job-watchdog.yml]
  end
  subgraph Free external data
    MET[data.gov.my weather, warnings, flood]
    OM[Open-Meteo rainfall & wind]
    TT[TomTom Traffic Flow]
    NEWS[Google News RSS + Reddit]
  end

  P --> FE
  O --> FE
  FE <--> CL
  FE -->|Bearer JWT| BE
  BE --> DB
  BE --> ST
  BE --> GM
  BE --> NOM
  JOBS --> MET
  JOBS --> OM
  JOBS --> TT
  JOBS --> NEWS
  JOBS --> GM
  JOBS --> DB
  ML --> DB
  WD -->|reads job_runs| DB
```

---

## 3. System Modules

- **User Dashboard** for JKR officers, stakeholder viewers and admins.
- **Public Report Portal** for citizens (mobile-first).
- **Account pages** (Sign in, Register, Forgot password) shared by both, in the same design (§4.6).
- **Ingestion & AI pipeline**, running in the background on a schedule.
- **Prediction & Priority engines**, run nightly and on demand.

---

## 4. User Dashboard

**Layout**

- Left nav: Dashboard · Live Map · Zones · Road Analysis · Prioritized Roads · Assistant (P1) · Admin
- Top bar: scope selector (State › District), data-freshness label, EN/BM toggle, user menu

### 4.1 Live Map — colour code and 2 modes

| Hazard      | Colour | Hex       | Icon shape                             |
| ----------- | ------ | --------- | -------------------------------------- |
| Pothole     | Grey   | `#6B7280` | Circle with crack glyph, white outline |
| Fallen tree | Green  | `#16A34A` | Tree glyph                             |
| Sinkhole    | Brown  | `#8B4513` | Inverted-triangle / hole glyph         |

All colours and icons live in one file, `Client/astral/src/lib/hazards.ts`, and are used on markers, charts, filter chips and the legend.

**Current view**

- Data: `GET /map/incidents`, reloaded for the visible map area (300 ms debounce after panning).
- Markers cluster below zoom 13; each cluster shows a small pie of the hazard mix.
- Status outline:
  - Dashed = reported / unverified
  - Solid = verified / assigned
  - Hollow = mitigated
  - Resolved incidents are hidden by default (toggle to show)
- Overdue SLA adds a small red dot.

**Prediction view**

- Data: `GET /map/predictions`.
- Segments are drawn as lines in the hazard colour; width (2–8 px) and opacity (0.3–1.0) scale with probability.
- Only Medium risk and above is shown by default.
- Controls: hazard chips (multi-select), horizon toggle 7 / 30 days, optional "show current incidents on top".

**Drawer (click any marker or segment)**

- Photo, severity, status stepper, SLA countdown
- Owner agency and maintainer (concessionaire)
- Priority score, recommended action
- Officer actions
- Ownership check: the owner shows as Provisional until an officer confirms or corrects it against an official source

### 4.2 Zones

- State → District cards: open incidents by type, overdue SLAs, average priority, top 5 roads.
- Special zones (P1): karst / ex-mining, flood-prone.
- Custom polygon zones (P1, admin draws on the map).

### 4.3 Road Analysis

- Segment header: name, route number, class, owner, maintainer, length, ADT.
- Charts (12 months):
  - Pothole formation frequency (per km per month) and recurrence interval
  - Traffic: ADT, heavy-vehicle %, congestion trend (where TomTom data exists)
  - Natural-disaster frequency: trees, sinkholes, weather/flood warnings
  - Deaths and injuries, each with its source label
- AI summary card (P1).
- Officer vote: "Does this road's priority look right?" (§11.1).

### 4.4 Prioritized Roads

- Ranked table: rank, road, district, class, owner, score, breakdown bar, recommended action, SLA status.
- Mini-map linked to the table (hover highlights the road).
- Weight sliders for what-if analysis (P1); export CSV and print (P1).

### 4.5 Dashboard Home

- 4 KPIs (shown as one compact strip): open incidents by type, overdue SLAs, active weather warnings, roads at High risk.
- Top 5 priority roads in the current scope. The result is shared by everyone with the same scope for up to a minute, and rebuilt at once when any incident changes (§17.4).

### 4.6 Account Pages

| Route | Flow |
| --- | --- |
| `/sign-in` | Continue with Google, or email + password. Links to Forgot password and Register |
| `/register` | Email + password → 6-digit code by email → Verify email. Always creates a `public` account. Contains the `<div id="clerk-captcha">` element Clerk's bot protection needs |
| `/forgot-password` | Email → Send reset code (`reset_password_email_code`) → code + new password → signed in |
| `/sso-callback` | `AuthenticateWithRedirectCallback`, finishing the Google redirect |

- `ClerkProvider` sits inside the router's root route, with `signInUrl="/sign-in"`, `signUpUrl="/register"` and React Router navigation.
- Route guards: signed-out visitors to staff pages go to `/sign-in?redirect=<path>`; signed-in users without the role see an access message naming who can grant it; signed-in users on account pages go to their landing page.
- Landing: public → Live Map (public view) with Report a hazard and My reports; officer, viewer, admin → Dashboard. The client reads the role from `publicMetadata` for display only; the API enforces it.
- Without a Clerk key (local development), account pages say sign-in isn't connected and the API's dev-only auth bypass applies.

### 4.6a Admin and Settings

- **Admin** (admin only), one page in sections:
  - Users: grant roles and areas.
  - Data sources: job health, with a banner for late or stuck jobs (§17.1), **Run now**, and today's free-tier quota use.
  - Prediction models: the model card (§10).
  - Agencies: contacts and contract dates.
  - Ownership checks: how many roads are checked, how many were right, and which to check next.
  - Ranking feedback: officers' votes on the ranking (§11.1).
  - Reporting performance: photo-to-submit time and success, by language (§9).
- **Settings** (anyone signed in): account details, language, password (or a note for Google-only accounts), and deleting the account.

### 4.7 Visual Design

"Road paint" direction (spec §9.3): asphalt `#2E3236`, road grey `#5A6168`, concrete `#EDEFEE`, kerb white `#FFFFFF`, marking yellow `#F5C400`, overdue red `#C62828`, as Tailwind `@theme` tokens in `src/index.css`. Shared components live in `components/ui/`: route plate, buttons, form field, nav rail, scope breadcrumb, KPI strip, ledger row, drawer, toast, empty state. Tokens, wireframes and design review notes: `Client/astral/DESIGN.md`.

---

## 5. Code Structure

```text
Astral/
├── Client/astral/src/
│   ├── app/            # App (routes), Layout, auth (Clerk + useApi), guards, scope
│   ├── pages/          # Landing, Dashboard, LiveMap, Zones, RoadAnalysis, Priority, Assistant,
│   │   │               # Admin, Report, ReportStatus, MyReports, Settings, RouteError
│   │   └── auth/       # SignIn, Register, ForgotPassword, SsoCallback
│   ├── components/
│   │   ├── map/        # layers, Legend
│   │   ├── incident/   # Drawer, OwnershipCheck
│   │   ├── priority/   # BreakdownBar, RankingFeedback
│   │   ├── report/     # CameraCapture
│   │   └── ui/         # Button, Field, Status, Toast, RoutePlate, AssumedDeadline, ...
│   ├── lib/            # api.ts, types.ts, hazards.ts, factors.ts, format.ts
│   └── i18n/           # en.json, ms.json
├── server/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/       # config, auth (Clerk keys, dev bypass), db, ratelimit, errors
│   │   ├── api/v1/     # meta (health, config, dashboard), map, reports, incidents, segments,
│   │   │               # priority (ranking, feedback, zones), ai, admin (incl. internal jobs), me
│   │   ├── queries/    # SQL shared by endpoints: incidents, segments, priority (live ranking)
│   │   ├── services/   # jurisdiction, scope, sla, priority, gemini, geocode, photos, storage,
│   │   │               # clerk, usage, domain, incident_status
│   │   ├── ingest/     # job registry + retries, schedule (late/stuck), weather, news, maintenance
│   │   └── ml/         # features, split, models (train, evaluate, predict), synthetic
│   ├── migrations/     # 0001–0012, applied by migrate.py
│   └── tests/
├── scripts/            # loaders: extract_osm, build_network, backfill_weather, backfill_news
│                       # checks: sample_jurisdiction_check, priority_sensitivity
│                       # operations: run_job, check_jobs, backup_db, restore_drill, load_test
├── data/               # geology.geojson; raw/ is gitignored (downloads, CSV results)
└── .github/workflows/  # ci, cron-jobs, ml-nightly, job-watchdog
```

---

## 6. Data Model (PostGIS, SRID 4326)

```sql
create extension if not exists postgis;

create table states (
  code text primary key,              -- 'A','B',...,'KUL','PJY'
  name text not null,
  federal_zone text not null,         -- NORTH | CENTRAL_EAST | SOUTH | FT
  geom geometry(MultiPolygon,4326)
);

create table agencies (
  id uuid primary key default gen_random_uuid(),
  type text not null,  -- JKR_HQ | JKR_STATE | JKR_DISTRICT | PBT | FED_MAINT_CONCESSIONAIRE
                       -- | EXPRESSWAY_CONCESSIONAIRE | LLM | JMG
  name text not null,
  state_code text references states(code),
  parent_id uuid references agencies(id),
  contact jsonb,
  contract_valid_to date,
  last_verified date
);

create table districts (
  id uuid primary key default gen_random_uuid(),
  state_code text references states(code),
  name text not null,
  jkr_district_agency_id uuid references agencies(id),
  geom geometry(MultiPolygon,4326)
);

create table road_segments (
  id bigserial primary key,
  osm_way_ids bigint[],
  name text,
  ref text,
  road_class text not null,           -- FEDERAL | STATE | MUNICIPAL | EXPRESSWAY | UNKNOWN
  federal_category text,              -- MAIN | INSTITUTIONAL | FELDA_FELCRA | INDUSTRIAL
  osm_highway text, surface text, lanes int,
  state_code text references states(code),
  district_id uuid references districts(id),
  owner_agency_id uuid references agencies(id),
  maintainer_agency_id uuid references agencies(id),
  jurisdiction_source text,           -- REF_TAG | RULE | OVERRIDE
  length_m numeric,
  adt int, heavy_pct numeric, adt_source text,  -- RTVM | CLASS_DEFAULT
  karst boolean default false,
  ex_mining boolean default false,
  tree_cover numeric,                 -- 0..1 within 30 m buffer
  criticality numeric,                -- 0..1
  geom geometry(LineString,4326) not null
);
create index on road_segments using gist (geom);

create table incidents (
  id uuid primary key default gen_random_uuid(),
  ref_no text unique,                 -- SAR-2026-000123
  hazard_type text not null,          -- POTHOLE | FALLEN_TREE | SINKHOLE
  severity smallint check (severity between 1 and 5),
  status text not null default 'REPORTED',
  source text not null,               -- PUBLIC | OFFICER | NEWS | SOCIAL | SYNTHETIC
  source_url text,
  confidence numeric,
  ai_result jsonb,
  description text,
  photo_path text,
  confirmations int default 1,
  duplicate_of uuid references incidents(id),
  segment_id bigint references road_segments(id),
  reported_by text,                   -- Clerk user id (never public)
  reported_at timestamptz default now(),
  verified_at timestamptz, mitigated_at timestamptz, resolved_at timestamptz,
  sla_due_at timestamptz,
  is_synthetic boolean default false,
  geom geometry(Point,4326) not null
);
create index on incidents using gist (geom);
create index on incidents (status, hazard_type);

create table incident_events (
  id bigserial primary key,
  incident_id uuid references incidents(id),
  actor text, action text, from_status text, to_status text, note text,
  created_at timestamptz default now()
);

create table accidents (
  id uuid primary key default gen_random_uuid(),
  segment_id bigint references road_segments(id),
  occurred_on date, deaths int default 0, injuries int default 0,
  source text, source_url text, is_synthetic boolean default false,
  geom geometry(Point,4326)
);

create table weather_daily (          -- 0.1° grid cells
  cell_id text, date date,
  rain_mm numeric, rain_max_hr numeric, gust_max_kmh numeric,
  is_forecast boolean,
  primary key (cell_id, date)
);

create table weather_warnings (
  id uuid primary key default gen_random_uuid(),
  source_id text unique, kind text, severity text, area_text text,
  valid_from timestamptz, valid_to timestamptz, raw jsonb,
  geom geometry(MultiPolygon,4326)
);

create table traffic_snapshots (
  segment_id bigint references road_segments(id), ts timestamptz,
  current_speed numeric, freeflow_speed numeric, confidence numeric,
  primary key (segment_id, ts)
);

create table news_items (
  id uuid primary key default gen_random_uuid(),
  url text unique, title text, source text, published_at timestamptz,
  extracted jsonb, status text,       -- NEW | IRRELEVANT | LINKED | NEEDS_REVIEW
  incident_id uuid references incidents(id),
  accident_id uuid references accidents(id)
);

create table predictions (
  segment_id bigint references road_segments(id),
  hazard_type text, horizon_days smallint,   -- 7 | 30
  probability numeric, risk_level text,      -- LOW | MEDIUM | HIGH | VERY_HIGH
  top_factors jsonb, model_version text, generated_at timestamptz,
  primary key (segment_id, hazard_type, horizon_days)
);

create table priority_profiles (
  id uuid primary key default gen_random_uuid(),
  name text, weights jsonb, is_default boolean default false, created_by text
);

create table priority_scores (
  segment_id bigint references road_segments(id),
  profile_id uuid references priority_profiles(id),
  score numeric, components jsonb, rank_in_district int,
  recommended_action text, computed_at timestamptz,
  primary key (segment_id, profile_id)
);

create table zones (
  id uuid primary key default gen_random_uuid(),
  type text,                          -- STATE | DISTRICT | KARST | FLOOD | CUSTOM
  name text, state_code text, district_id uuid,
  geom geometry(MultiPolygon,4326), created_by text
);

create table app_users (
  clerk_id text primary key, role text,  -- public | officer | viewer | admin
  state_code text, district_id uuid, agency_id uuid,
  credibility numeric default 0.5
);

create table jurisdiction_overrides (
  segment_id bigint primary key references road_segments(id),
  owner_agency_id uuid, maintainer_agency_id uuid,
  reason text, created_by text, created_at timestamptz default now(),
  action text not null default 'CORRECTED',  -- CONFIRMED | CORRECTED (migration 0010)
  evidence text                              -- the authoritative source checked
);

create table real_events (            -- migration 0011: real hazards from past news, for the real-world check only
  id bigserial primary key,
  news_url text not null unique references news_items(url),
  hazard_type text not null, event_date date not null,
  segment_id bigint not null references road_segments(id),
  confidence numeric, geom geometry(Point,4326), created_at timestamptz default now()
);

create table ranking_feedback (       -- migration 0012: officers' votes on a road's priority (§11)
  id bigserial primary key,
  segment_id bigint not null references road_segments(id), clerk_id text not null,
  agrees boolean not null,
  reason text,                         -- HIGHER | LOWER | ACTION | AGENCY, required when agrees is false
  note text,                           -- ≤300 chars
  rank_in_district int, score numeric, weights jsonb not null,  -- what the officer saw
  created_at timestamptz not null default now(),
  unique (segment_id, clerk_id)        -- one vote per person per road; a new vote replaces it
);

create table report_timings (         -- migration 0012: photo-to-submit time per capture (§9)
  token text primary key,              -- the capture token; no name, account or location
  language text,                       -- en | ms, the UI language
  started_at timestamptz not null default now(), analyzed_at timestamptz, submitted_at timestamptz
);

create table job_runs (
  id bigserial primary key, job text,
  started_at timestamptz, finished_at timestamptz,
  status text, items int, quota_used int, error text
);
```

---

## 7. Road Segmentation and Jurisdiction Engine

1. **Extract roads.** Read the Geofabrik Malaysia extract (`scripts/extract_osm.py`, pyosmium) and keep every public `highway=*` way in Perak, clipped to the Perak state polygon. Gated and private roads, unnamed service roads and university campus roads are left out.
2. **Segment.** Merge ways that share a `ref` and name, then split them into segments of at most 1 km.
3. **Classify each segment by its `ref` tag.** A `ref` can hold several values separated by `;` — take the most authoritative.
   - `^E\d+` → EXPRESSWAY. Owner: LLM; maintainer: concessionaire from the `operator` tag.
   - `^(FT)?\d+[A-Z]?$` → FEDERAL. Category from the number range:
     - 1–249 MAIN
     - 250–479 INSTITUTIONAL
     - 1000–2999 FELDA_FELCRA
     - 3000–3999 INDUSTRIAL
   - `^[ABCDJKMNPRT]\d+` → STATE. The letter gives the state.
   - No `ref`:
     - `motorway` → EXPRESSWAY
     - `residential`, `service`, `unclassified`, `tertiary` → MUNICIPAL
     - Otherwise → UNKNOWN (flagged for review)
4. **Spatial join** against state and district polygons:
   - JKR Daerah = district office; JKR Negeri = state office.
   - Federal segments get the zone concessionaire from `states.federal_zone`.
   - Municipal segments get their council (PBT). OSM has a boundary only for MB Ipoh, so `build_network.py` builds the other areas from a table of Perak's 15 councils by district (`PERAK_COUNCILS`). Kinta is MB Ipoh plus MD Batu Gajah (the rest of the district). A district with several councils (Larut, Matang dan Selama; Hulu Perak) is split by the nearest council town. Each assumed area carries a note, and every owner stays Provisional until checked.
5. **Apply overrides.** `jurisdiction_overrides` always wins (officer corrections).
   - **Provisional until checked.** Steps 3–4 give a best guess from OpenStreetMap, not an official record. Every referral is `PROVISIONAL` until an officer checks it against an authoritative source: the JKR road register, a state road list, a council boundary map or a site visit.
   - The officer then either **confirms** the owner (`action = CONFIRMED`) or **corrects** it (`action = CORRECTED`), and names the source checked (`evidence`). This is migration 0010.
   - Any row in `jurisdiction_overrides` means "checked". `jurisdiction_source` still records how the first answer was reached (`REF_TAG` or `RULE`).
   - The API returns `referral_status` with every segment, ranking row, incident and CSV export. The UI shows a dashed **Provisional** tag next to unchecked referrals.
   - The Admin page shows how many roads are checked, the share that had the right owner (spec §10 target: ≥ 95%), and the highest-priority roads still provisional.
   - `scripts/sample_jurisdiction_check.py` draws the 50-road sample for that manual check, spread across road classes.
6. **Enrich.**
   - `karst` / `ex_mining`: the hand-drawn Kinta outlines (`data/geology.geojson`, approximate) plus OSM evidence across Perak:
     - old mining land: quarries, and lakes and ponds in the tin-belt districts (Kinta, Kampar, Batang Padang, Larut);
     - limestone: 500 m around cave entrances, and around cliffs, bare rock and peaks within 2 km of a cave.
     Each becomes one zone, named with its source.
   - `tree_cover`: OSM `natural=tree|tree_row|wood` within a 30 m buffer, for every Perak road.
   - `criticality`: hospitals, schools and fire stations within 1 km, plus road class.
   - `adt`: an RTVM census count when imported (Admin → Import real records), otherwise an **estimate** (`services/traffic.py`, `adt_source = ESTIMATE_ATJ`):
     - It uses the traffic bands of JKR's design standard, Arahan Teknik Jalan 8/86: >10,000, 3,000–10,000, 1,000–3,000, 150–1,000 and <150 vehicles a day.
     - Each road's band comes from its OSM type, whether it's urban (within 3 km of a town or city, or inside MB Ipoh), and lanes (4 or more add a band).
     - The official class sets a floor: a federal route is at least 1,000–3,000.
     - The value is the band's geometric middle. It orders roads; it doesn't count cars.
     - The priority score marks traffic as estimated unless it comes from RTVM (migration 0013).

**Coverage.** Perak only: 70,857 segments, 20,649 km, in 12 districts (rebuilt 2 Dec 2026). `pilot` is `UTP` inside the 15 km focus circle around UTP Seri Iskandar, otherwise `PERAK` (migration 0014). Reports outside Perak are refused (`OUTSIDE_COVERAGE`).

**Rebuilding** (`build_network.py`) keeps real records:
- It deletes derived rows (predictions, snapshots, explanations) and any demo rows, without `TRUNCATE ... CASCADE`, so `news_items` and report history survive.
- Real incidents and accidents are re-snapped to the new segments by location: 50 m for app reports, 200 m for news.
- Districts and agencies are upserted with stable ids, so accounts' area settings stay valid.

---

## 8. Ingestion Pipelines

| Job | Source | Schedule (MYT) | Free budget |
| --- | --- | --- | --- |
| `warnings` | data.gov.my `/weather/warning` | Every 3 h, at :40 | Small |
| `forecast` | data.gov.my `/weather/forecast` | Daily 05:40 | Small |
| `weather` | Open-Meteo forecast + archive per 0.1° cell, several coordinates per request | Daily 04:40 | Well under 10k/day |
| `flood` (P1) | data.gov.my `/flood-warning` | Hourly, at :15 | Small |
| `traffic` (P1) | TomTom Flow Segment Data, top 50 priority segments + 20 around UTP | Hourly, at :15 | About 1,680 of 2,500/day |
| `news` | Google News RSS (BM + EN keywords); Reddit when `REDDIT_CLIENT_ID` is set | Hourly, at :15 | About 100–300 Gemini Flash-Lite calls/day |
| `cleanup` | Internal: unused photos, old snapshots, expired tokens, dead job runs | Daily 04:30 | — |
| `priority` | Internal: refresh `segment_components` | By hand (Admin page); the nightly model run also refreshes it | — |
| Nightly model | `python -m app.ml.models` in `ml-nightly.yml` | Daily 02:00 | — |
| OSM refresh | Geofabrik | Monthly (manual) | — |

- Every run writes a row to `job_runs`. The Admin page shows the last run, errors and quota used, and flags late or stuck jobs (§17.1).
- A scheduled job that fails is retried twice (§17.2).
- GitHub's free scheduler runs late and skips runs. The hourly jobs actually ran about every 9 hours (§17.1).
- To run a job by hand: `scripts/run_job.py <job>`, or **Run now** on the Admin page.

### 8.1 News and Social Pipeline

1. Fetch the feeds and drop URLs already seen (URL hash).
2. **Keyword pre-filter** (BM + EN), so only likely matches reach Gemini: `jalan berlubang`, `lubang jalan`, `pokok tumbang`, `lubang benam`, `tanah mendap`, `pothole`, `fallen tree`, `sinkhole`, `kemalangan maut`.
3. **Gemini 3.5 Flash-Lite** extracts JSON with a fixed schema: `hazard_type`, `location_text`, `road_name`, `route_ref`, `town`, `state`, `event_date`, `deaths`, `injuries`, `confidence`.
4. **Geocode** with Nominatim (country `my`, 1 request/second), then snap to the nearest segment within 200 m.
5. Create an incident (`source=NEWS`, status `REPORTED`) or an accident record. An officer verifies it.
6. Store only the title, URL and extracted fields, never full article text.
7. Reddit uses the official API within its free terms. X is excluded (paid API); Facebook and TikTok scraping are excluded (terms of service).

**Backfill for the real-world check** (`scripts/backfill_news.py`):
- It runs the same steps 1–4 over past 30-day windows. It uses the Google News `after:`/`before:` filters and covers 12 months, ending 7 days ago so it never overlaps the hourly job.
- Hazards it finds go to `real_events` (migration 0011), **not** to `incidents`. They never appear on the map, in the ranking or in training.
- Every item it reads is stored in `news_items` as `HISTORICAL`, so the next run skips it.
- `--max-calls` (default 200) keeps each run inside the Gemini free tier. Run it daily until it reports nothing left.
- `scripts/backfill_weather.py --cells-from-events` then fetches a year of weather for the cells of those hazards.

---

## 9. Public Report Flow

```mermaid
sequenceDiagram
  actor U as Public reporter
  participant FE as Report page
  participant BE as FastAPI
  participant G as Gemini 3.6 Flash
  participant DB as Supabase
  U->>FE: Take photo (GPS auto-filled)
  FE->>FE: Compress to WebP ≤1280px, read GPS
  FE->>BE: POST /reports/analyze (photo)
  BE->>BE: Strip EXIF, upload to private bucket
  BE->>G: Classify (JSON schema output)
  G-->>BE: type, severity, confidence, is_road_hazard
  BE-->>FE: suggestion + analysis_id
  U->>FE: Confirm or edit, drag pin if needed
  FE->>BE: POST /reports
  BE->>DB: Validate location, snap to segment, resolve agency
  BE->>DB: Dedupe (merge if a match exists) or insert incident + event + SLA
  BE-->>FE: ref_no, status, owner agency
```

**Timing (spec G5, §9.4).** Each capture token starts a row in `report_timings`: started at the shutter, then the photo check, then submit (a merged duplicate counts as submitted). `capture_tokens` and unsubmitted photo checks are deleted after a day, so the timings live in their own table. It holds no name, account or location. `GET /admin/usability/summary` gives the median and 90th-percentile time, the share under 60 s, and the share of photos that end in a report, overall and by UI language. A date range reads one test session on its own. A retaken photo counts as a new attempt. The test kit is `docs/user-testing.md`.

---

## 10. Prediction Engine

**Unit of prediction:** road segment × hazard × horizon (7 or 30 days).
**Label:** 1 if at least one verified incident of that hazard occurs on or within 50 m of the segment within the horizon.

| Hazard      | Features                                                                                                                                                                                                                                      |
| ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Pothole     | Rain 7d / 30d, max hourly intensity, forecast rain next 7d, ADT, heavy-vehicle %, congestion index, potholes in last 90 / 365 days, surface, road class, lanes, flood warning nearby, monsoon flag (NE monsoon Nov–Mar for east-coast states) |
| Sinkhole    | `karst`, `ex_mining`, past sinkholes within 500 m, dry-to-wet swing (rain last 30d vs previous 30d), heavy rain in last 72 h, burst-pipe or construction news nearby                                                                          |
| Fallen tree | Forecast max wind gust, active thunderstorm warning, rain 24 h / 72 h (soil saturation), `tree_cover`, past fallen trees within 1 km, inter-monsoon flag (Apr–May, Oct–Nov), road class                                                       |

**Models**

- **Baseline:** a rule-based model using the same features with hand-set weights; only its overall level is fitted.
- **Trained model:** `HistGradientBoostingClassifier` per hazard, then isotonic calibration (capped at 0.95).
- **The model is used only if it beats the baseline on validation:** higher PR-AUC, and Brier score no more than 5% worse.

**Evaluation split** (`app/ml/split.py`, used once a hazard has enough real reports). Training rows are weekly snapshots of each Perak segment over the last 12 months, each with a 7- or 30-day outcome window.

```
| train (~60%) | 30-day gap | validation (~20%) | 30-day gap | test (~20%) |
```

- **Train:** fit the baseline level and the gradient-boosting model.
- **Validation:** fit the calibration and choose model or baseline. The Brier score used for the choice is cross-fitted between the two halves of the period, so the calibration is never scored on its own data.
- **Test:** untouched until the choice is made, then scored once and only reported.
- **Gaps:** each is as long as the longest horizon (30 days), so no outcome window reaches the next period. Snapshots that fall in a gap are dropped.
- Unit tests in `tests/test_ml_split.py` check the order, the gaps and that no outcome window crosses into the next period.

**Metrics on the model card.** All are for the test period unless marked otherwise:
- PR-AUC and Brier score, for the model and the baseline side by side.
- A 95% bootstrap range for PR-AUC, resampling whole segments.
- Top-10% capture: the share of hazards on the riskiest 10% of roads.
- Per horizon (7 and 30 days): PR-AUC, Brier, base rate and top-10% capture.
- Validation metrics and the dates of all three periods.
- `python -m app.ml.models --dry-run` trains and prints all of this without writing anything.

**Real-world check** (`real_check` in `models.py`):
- It uses real hazards from past news (`real_events`, §8.1). None of them were used in training.
- Each one is scored on the day before it happened, using past data only. It is then ranked against the same 2,000 random roads (with weather history) on that day.
- The card reports how many of them fell on the riskiest 20% of roads (random would be 20%), with a Wilson 95% range and the baseline's share. It also reports the median percentile.
- Below 30 events per hazard, it says "too few to judge".
- News covers busy roads more, so this is a rough check, not proof of accuracy.

**Explainability**

- Top 3 factors per prediction from SHAP (TreeExplainer), with a feature-importance fallback.
- Stored in `predictions.top_factors`.

**Risk levels (calibrated probability)**

| Level     | Probability |
| --------- | ----------- |
| LOW       | < 0.20      |
| MEDIUM    | 0.20 – 0.40 |
| HIGH      | 0.40 – 0.70 |
| VERY_HIGH | ≥ 0.70      |

**Rule-based mode (real data only).** The app has no demo data, so at first there are too few real reports to train on.
- A hazard needs `MIN_TRAIN_EVENTS` (30) real reports in the last year before a model is trained for it.
- Until then the rule-based baseline scores every Perak road from real inputs: weather, the traffic estimate, geology, tree cover and report history.
- Its output is stored as the road's **percentile across Perak**. Risk levels come from percentile bands: top 2% Very high, next 8% High, next 20% Medium, the rest Low.
- The model version contains `-rules-`, and the API returns `relative: true`. The app then says "Riskier than 97% of Perak roads", never "97% chance".
- The model card says how many real reports there are and how many are needed.
- The real-world check still runs, and tests the rules against real news hazards.
- Top-3 factors are stored for Medium risk and above only, which keeps the table small.

---

## 11. Priority Engine

1. Load components per segment within the scope (formula in spec §6).
2. Convert each component to a percentile rank within the scope; missing values use the district median and set `estimated=true`.
3. Score = 100 × Σ wᵢcᵢ, with the rank overall and within the district. This runs live in SQL on every request (`queries/priority.py`), so a status change re-ranks at once. Only the slow components (usage, safety, predicted risk, criticality) are precomputed, in the materialized view `segment_components`.
4. Apply the recommended-action rules (spec §6).
5. `POST /priority/simulate` runs the same function in memory with custom weights and saves nothing.

### 11.1 Are the weights right?

The default weights are a judgement (spec §6). Two checks test them.

**Sensitivity** (`scripts/priority_sensitivity.py`, read-only). For each area, change one weight at a time (×0.5, ×0.75, ×1.25, ×1.5, the rest re-normalised) and rank again. It reports how many of the top 10 and top 20 roads stay, Kendall's tau over the top 50, and whether the #1 road changes. "Stable" = at least 8 of the top 10 stay.

Result, 2 Dec 2026 (Supabase, real Perak data only, default profile, 84 changed rankings):

| Area | Roads | Lowest top-10 kept | Lowest top-20 kept | Lowest tau (top 50) | #1 road changed |
|---|---|---|---|---|---|
| UTP focus area | 5,304 | 10/10 (every change) | 19/20 | 0.89 (criticality ×0.5) | never |
| Kinta | 20,576 | 10/10 (every change) | 20/20 | 0.72 (predicted ×0.5) | never |
| Larut, Matang dan Selama | 8,243 | 4/10 (criticality ×0.5) | 7/20 | 0.58 (criticality ×0.5) | 4 of 28: predicted ×0.5, ×0.75; criticality ×1.25, ×1.5 |

- **Where real reports and crashes exist (UTP, Kinta), the top 10 never changes** for any weight change from ×0.5 to ×1.5. Real hazards and crashes anchor the top roads.
- **Where there are none yet (Larut, around Taiping), the order rests on predicted risk and nearby schools, hospitals and fire stations**, so it moves when those two weights move: 5 of 28 changes keep fewer than 8 of the top 10. Every other weight is stable there.
- So the weights matter most where data is thinnest. That is where officer feedback (below) and more real reports are worth the most. Rerun this as the news backfill and app reports fill in.

**Officer feedback.** On Road Analysis an officer answers "Does this road's priority look right?". A disagreement says which way: should rank higher, should rank lower, wrong action, or wrong agency, plus an optional note. The server stores the rank, score and weights the officer saw (`ranking_feedback`). Admin → Ranking feedback shows the agreement rate, the reasons, and the roads with the most disagreement. These votes, not our own opinion, decide whether a weight should change.

### 11.2 Repair deadlines

Each road class has a deadline rule in `services/sla.py`. Only the federal rule has a source. The others are placeholders until the owning agency confirms them. The app shows "(assumed)" next to an assumed deadline, with the basis on hover or tap (`/meta/config` → `sla_rules`).

| Road class | Temporary patch | Permanent repair | Basis | Confirms it |
|---|---|---|---|---|
| Federal | 24 h | 3 days | JKR federal road maintenance terms (spec §2) | Confirmed |
| State | 48 h | 7 days | Placeholder (assumed) | JKR Negeri |
| Municipal | 72 h | 14 days | Placeholder (assumed) | Local council (PBT) |
| Expressway | 24 h | 3 days | Placeholder: the federal terms (assumed) | LLM, under each concession |

To change a rule after an agency confirms it, edit `SLA_RULES`: set the hours, set `assumed` to false, and write the source in `basis`.

---

## 12. AI Usage and Guardrails

| Task                    | Model                   | Guardrails                                                                                                                             |
| ----------------------- | ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Photo classification    | `gemini-3.6-flash`      | JSON schema output; reject if `is_road_hazard=false` or confidence < 0.5 (user can still submit as "uncertain"); no personal data sent |
| News extraction         | `gemini-3.5-flash-lite` | JSON schema; keyword pre-filter; results stay unverified until an officer checks them                                                  |
| Explanations            | `gemini-3.5-flash-lite` | Prompt receives the numbers and must not add new ones; cached per segment × model version × day                                        |
| Decision Assistant (P1) | `gemini-3.6-flash`      | Read-only function tools; answers must cite segment IDs; max 5 tool calls per question                                                 |

**Assistant tools:** `find_segments(query)`, `get_priority_list(scope, road_class, limit)`, `get_segment_analysis(segment_id)`, `get_zone_summary(zone_id)`, `get_predictions(segment_id | zone_id)`, `get_active_warnings(state)`.

**Quota protection**

- In-process queue with exponential backoff on 429 errors.
- Per-user limits: analyze 20/day, assistant 30/day.
- Manual fallback whenever Gemini is unavailable.

---

## 13. Security

- Clerk session token template adds `role`, `state_code`, `district_id`, `agency_id` claims. A token without `role` is treated as `public`.
- Self-registration only ever produces `public` accounts. Staff roles are written to Clerk `publicMetadata` by `PATCH /admin/users/{clerk_id}` through Clerk's Backend API (`CLERK_SECRET_KEY`, backend only).
- The API checks the token's `azp` claim against the allowed frontend origins.
- FastAPI dependencies:
  - `current_user` verifies the token against Clerk's public keys (JWKS).
  - `require_role(...)` checks the role.
  - `scope.for_user()` limits officers and viewers to their own jurisdiction. `ensure_segment_in_scope()` returns `403 OUT_OF_SCOPE` for a road outside it.
- The frontend never talks to Supabase directly; all access goes through FastAPI with the service key.
- Signed-in users are mirrored into `app_users` on each request (`mirror_user`), so no Clerk webhook is needed.
- Internal job endpoints require the `X-Cron-Secret` header.
- The no-token dev bypass (`DEV_AUTH_ROLE`) works only when `APP_ENV` is `development` or `test`. Tests prove production ignores it (§17.5).
- CORS allows only the frontend origin.
- Photos sit in a private bucket and are served through 10-minute signed URLs.

---

## 14. Environment Variables

```text
# server/.env (server/.env.example lists them all)
APP_ENV=development                  # production on Render; turns the dev bypass off
DATABASE_URL=postgresql+asyncpg://...pooler.supabase.com:5432/postgres   # session pooler
SUPABASE_URL=...
SUPABASE_SERVICE_KEY=...
CLERK_JWKS_URL=https://<your-clerk-frontend-api>/.well-known/jwks.json
CLERK_SECRET_KEY=...                 # role changes and account deletion via Clerk's Backend API
CLERK_AUTHORIZED_PARTIES=https://<app>.netlify.app,http://localhost:5173
GEMINI_API_KEY=...
GEMINI_MODEL_VISION=gemini-3.6-flash
GEMINI_MODEL_LITE=gemini-3.5-flash-lite
TOMTOM_API_KEY=...                   # optional: the traffic job skips itself without it
REDDIT_CLIENT_ID=... / REDDIT_CLIENT_SECRET=...   # optional
NOMINATIM_USER_AGENT=smart-analysis-road/1.0 (contact email)
CRON_SECRET=...
FRONTEND_ORIGIN=https://<app>.netlify.app
DEV_AUTH_ROLE= / DEV_AUTH_STATE=     # local only: act as this role (and state) without signing in

# Client/astral/.env.local
VITE_API_BASE=http://localhost:8000/api/v1
VITE_CLERK_PUBLISHABLE_KEY=...       # leave empty to run without sign-in
VITE_MAP_TILE_URL=https://tile.openstreetmap.org/{z}/{x}/{y}.png

# GitHub repository secrets (data jobs, nightly model, watchdog)
DATABASE_URL, GEMINI_API_KEY, TOMTOM_API_KEY

# scripts/backup_db.py (optional)
ASTRAL_BACKUP_DIR=...                # default %USERPROFILE%\AstralBackups
```

---

## 15. Free-Tier Budget

| Service                                | Free allowance                                                 | Expected use                                  | Watch-out                                               |
| -------------------------------------- | -------------------------------------------------------------- | --------------------------------------------- | ------------------------------------------------------- |
| Supabase                               | 500 MB database, 1 GB storage, 5 GB egress, 2 projects         | ~150–300 MB database; ~6,000 photos at 150 KB | Pauses after 1 week idle → daily cron                   |
| Clerk                                  | 50,000 monthly retained users                                  | < 1,000                                       | —                                                       |
| Gemini (AI Studio)                     | Rate-limited free tier (limits shown per project in AI Studio) | ~300–500 calls/day                            | Free-tier data may be used by Google → no personal data |
| TomTom                                 | 2,500 non-tile + 50,000 tile requests/day                      | ~1,200 non-tile/day                           | Poll top segments only                                  |
| Open-Meteo                             | Free for non-commercial use, about 10k calls/day               | < 500/day                                     | Confirm licence before production                       |
| data.gov.my                            | Open API                                                       | < 100/day                                     | —                                                       |
| Nominatim                              | 1 request/second                                               | < 300/day                                     | Set a User-Agent; cache results                         |
| OSM tiles                              | Light use under the tile usage policy                          | Demo traffic                                  | Switch to TomTom tiles if heavy                         |
| Netlify, Render, GitHub Actions        | Free tiers                                                     | Hobby scale                                   | Render sleeps when idle; GitHub runs schedules late (§17.1) |

---

## 16. Synthetic Demo Data Generator (retired)

**Retired on 2 Dec 2026.** The app now runs on real Perak data only, and the Perak rebuild deleted every synthetic row. `app/ml/synthetic.py` is kept for offline testing of the pipeline, and refuses to run without `--allow-demo`. What it did:

- Potholes are weighted by rainfall, heavy traffic and past recurrence.
- Sinkholes are concentrated in karst and ex-mining polygons, especially after dry-to-wet swings.
- Fallen trees are weighted by tree cover and afternoon thunderstorms in the inter-monsoon months.
- Every row has `is_synthetic=true`; the UI shows a DEMO DATA badge and a hide toggle.

---

## 17. Operations

How the system is kept running, and the evidence that it can be (judge point 6). Production is a localhost API on Supabase; the data jobs run in GitHub Actions.

### 17.1 Health and alerts

- `GET /api/v1/health` checks the database and PostGIS.
- `app/ingest/schedule.py` decides when a job is **late**: no successful run for longer than `STALE_AFTER_HOURS`. A run still `RUNNING` after 30 minutes is **stuck**.
- The limits come from measurement, not the schedule. Over 21 Nov–1 Dec 2026, GitHub's free scheduler ran the "hourly" jobs a median of 8.6 h apart (longest 13.5 h). It ran the 3-hourly warnings 9 h apart (longest 16.8 h) and the daily jobs about 24 h apart (longest 31 h). So the frequent jobs are late after 16 h and the daily ones after 48 h. A tighter limit would fire nearly every day, and people stop reading alerts that do.
- The Admin page, under Data sources, shows a red banner listing late or stuck jobs, and marks each row.
- `job-watchdog.yml` runs `scripts/check_jobs.py` every 3 hours. The check fails when any job is late or stuck, and GitHub then emails the person who last changed that workflow file. It only reads.
- The daily `cleanup` job marks stuck runs as `ERROR` ("abandoned"), so a killed run doesn't look alive.
- The frequent schedules run off the hour (:15, :40), because GitHub drops more runs at :00.

### 17.2 Retries

- The scheduled path (`scripts/run_job.py`, `POST /internal/jobs/{name}`) tries a failed job up to 3 times, 30 s and then 120 s apart. This rides out a short outage at data.gov.my, Open-Meteo or Gemini.
- Each try writes its own `job_runs` row, so the Admin page shows every failure.
- The Admin **Run now** button tries once, so the click doesn't hang.
- All jobs are idempotent (upserts keyed on source IDs), so a retry can't create duplicates.

### 17.3 Backups and the restore drill

The Supabase free plan has no backups, so they are taken by hand to a folder on the team PC. Do this before every demo and test session, and after any data import.

```powershell
.venv\Scripts\python scripts\backup_db.py      # Supabase -> %USERPROFILE%\AstralBackups, keeps 14
.venv\Scripts\python scripts\restore_drill.py  # newest backup -> throwaway Postgres 17 + PostGIS
```

- `backup_db.py` runs `pg_dump` from the `postgres:17` Docker image, which matches Supabase's Postgres 17.11. It dumps our `public` schema only, and saves the row count of every table next to the dump. It only reads from Supabase. The password goes to Docker through the environment, never on the command line.
- `restore_drill.py` starts a throwaway `postgis/postgis:17-3.5` container on port 54323. It recreates Supabase's `extensions` schema (where PostGIS lives) and restores the dump. Then it compares every row count, runs a PostGIS query and deletes the container. It never touches Supabase, the dev database or the test database.
- **Drill result, 1 Dec 2026:**
  - Backup: 47 s, 46.7 MB, 29 tables and 851,346 rows.
  - Restore: 50 s. All 29 row counts matched, and PostGIS measured 38,049 km of road.
  - Recovery point: the last manual backup. Recovery time: under 5 minutes to a working copy.
  - Before the Perak rebuild, 2 Dec 2026: a fresh backup (46.8 MB, 851,348 rows) restored with every row count matching. After the rebuild the database is 101 MB (from 318 MB).
- **Not covered:**
  - Photos in Supabase Storage. A restored report keeps its photo path, but the photo itself is not in the dump.
  - Clerk accounts. Clerk holds them.

To recover into a new Supabase project: enable PostGIS, pgcrypto and uuid-ossp in its `extensions` schema (Database → Extensions), then run `pg_restore --no-owner --no-privileges -d <new DATABASE_URL> <dump>` (from the `postgres:17` image, as in `backup_db.py`). Then point `server/.env` and the GitHub secrets at the new project.

### 17.4 Load test

`scripts/load_test.py` simulates 1, 10 and 25 officers at once against the localhost API on Supabase, 30 s per step. It sends GET requests only.
- Each simulated officer opens a screen every second, cycling through: map roads, map hazards, the Perak Tengah priority list, the dashboard and the health check. That is far busier than a real officer.
- Each simulated officer has its own address, so the per-person rate limits apply as in real use.

Targets (spec NFR-02): map area queries under 500 ms; a district's priority ranking under 5 s. Figures are p95, the time 95% of requests beat. No request failed in any run.

First run, 1 Dec 2026 (old network: 28,055 Perak segments):

| Screen | 1 officer | 10 officers, before | 10 officers, after | 25 officers, after | Target |
|---|---|---|---|---|---|
| Map roads | 384 ms | 9.7 s | 537 ms | 1.8 s | 500 ms |
| Map hazards | 254 ms | 3.1 s | 358 ms | 3.4 s | 500 ms |
| Priority list (district) | 558 ms | 6.5 s | 827 ms | 2.2 s | 5 s |
| Dashboard | 209 ms (median) | 35.7 s | 318 ms | 5.5 s | none |

Rerun, 2 Dec 2026, after the Perak rebuild (every road in Perak: 70,857 segments; the dashboard ranks all of them):

| Screen | 1 officer | 10 officers | 25 officers | Target |
|---|---|---|---|---|
| Map roads | 604 ms | 494 ms | 4.9 s | 500 ms |
| Map hazards | 318 ms | 340 ms | 7.0 s | 500 ms |
| Priority list (Perak Tengah) | 621 ms | 596 ms | 17.0 s | 5 s |
| Dashboard | 164 ms (median) | 343 ms | 8.7 s | none |

**What the test found:**
- The dashboard's top 5 ranked every road in the state on every visit, about 1 s of database time each.
- With 10 officers at once, those queries held all the database connections, and every other screen queued behind them.

**The fix:**
- The dashboard result is now shared by everyone with the same scope.
- It is rebuilt as soon as any incident changes or an owner is confirmed, and at least once a minute (`DASHBOARD_TTL_S` in `api/v1/meta.py`).
- When the cache is empty, one request rebuilds it and the others wait for that result.
- Officers still see their own changes at once.

**Limits:**
- With 10 busy officers, every screen meets its target on the full Perak network (map roads 494 ms against 500 ms).
- With 25, the API stays up with no errors, but waits grow while the dashboard rebuilds. The rebuild now ranks 70,857 roads instead of 28,055, so the 25-officer waits are longer than on 1 Dec (priority list 17 s p95).
- A single officer's first dashboard load after a change can take about 3 s, for the same reason.
- The limit is the free Supabase database (shared CPU, 10 pooled connections) and the trip from the PC to Singapore.
- To serve a whole state, move to Supabase Pro compute and run the API next to the database (§17.6).

Raw results: `data/raw/load_test_<date>.csv`.

### 17.5 Production sign-in

`tests/test_production_auth.py` sets `APP_ENV=production` and `DEV_AUTH_ROLE=admin`. It checks that:
- the bypass is ignored, and staff and admin endpoints return 401 without a Clerk token;
- a malformed or fake token is refused;
- job endpoints need the cron secret;
- CORS only answers the frontend's origin.

The API also logs a warning at start-up if `DEV_AUTH_ROLE` is set in production.

### 17.6 Runbook

| What happened | What to do |
|---|---|
| Admin banner or watchdog email: a job is late | Open Admin → Data sources and read the job's last error. Press **Run now**. If the error names an upstream service, check its status. A run that never started means GitHub skipped it: run "Data jobs" by hand in GitHub Actions. |
| A job is stuck | Nothing: the next daily `cleanup` closes it. Run `cleanup` by hand to close it now. |
| Data was deleted or damaged | Stop the API. Run `restore_drill.py --keep`, check the data on port 54323, then restore the dump into Supabase (§17.3). |
| Supabase paused (free projects pause after 7 idle days) | Resume it in the Supabase dashboard. The daily `cleanup` job normally keeps it awake. |
| A secret leaked (`.env`, a key in a screenshot) | Rotate it at its provider (Supabase, Clerk, Gemini, TomTom), update `server/.env` and the GitHub repository secrets, and restart the API. |
| The app is slow with many users | Check the database CPU in the Supabase dashboard. Rerun `load_test.py` to compare with §17.4. |
