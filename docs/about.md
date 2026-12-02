# About Smart Analysis Road

**Smart Analysis Road helps road authorities in Peninsular Malaysia decide which road to fix first, and shows who is responsible for fixing it.**

It's a web app for JKR (Jabatan Kerja Raya) officers, built for a hackathon. It joins up public hazard reports, news, weather, traffic and road ownership in one place, and uses them to rank roads by repair priority with a score anyone can inspect. The focus area is around UTP, Seri Iskandar, Perak.

---

## The problem

- **Reports are scattered.** Road complaints arrive from the public, news and social media, and aren't linked to the agency that owns the road.
- **Ownership is confusing.** People assume every road is a JKR federal road. In reality federal, state, municipal and tolled expressway roads have different owners and maintainers, so complaints get passed around.
- **Repairs are reactive.** There's little warning of where potholes, sinkholes or fallen trees are likely to appear next.

## What it does

| Purpose | What the system gives |
|---|---|
| **Primary: which road first** | A ranked list of road segments with a transparent priority score and a recommended action for each |
| **Primary: who owns this road** | The owner and maintainer of every road segment in Peninsular Malaysia, so each problem goes straight to the right office |
| **The main face: hazards** | A live map of potholes, fallen trees and sinkholes, and a prediction of where they're likely in the next 7 or 30 days |

### How a road is ranked

Each road gets a score out of 100. Each part is a percentile within the area being viewed, so a road is compared with its neighbours:

| Component | Weight | What it measures |
|---|---|---|
| Safety | 25% | Deaths and injuries per km over 3 years |
| Traffic | 20% | Vehicles per day, weighted for heavy vehicles |
| Current hazards | 20% | Open incidents, weighted by type and severity |
| Predicted risk | 15% | The model's chance of a new hazard |
| Repeat potholes | 10% | Potholes in the last 6 months |
| Nearby services | 5% | Hospitals, schools and fire stations within 1 km |
| Overdue repairs | 5% | Repairs past their deadline |

Officers can change the weights and see the ranking update instantly ("what-if"). Each road also gets a recommended action, such as "Temporary patch ≤ 24 h, permanent ≤ 3 days" or "Close lane; geotechnical investigation", and the agency it should be referred to.

**Are the weights right?** Two checks test them:
- **Sensitivity.** We changed each weight by −50% to +50% and ranked every road again. In all 84 rankings, at least 9 of the top 10 roads in each pilot area stayed in the top 10. So no single weight decides the result. These rankings still use demo reports, so we'll rerun the check when real reports arrive.
- **Officers' judgement.** On each road's analysis page an officer can say whether its priority looks right, and if not, which way it's wrong. The Admin page shows how often officers agree, and which roads they dispute.

**Repair deadlines.** Only the federal deadline (patch in 24 hours, repair in 3 days) comes from a source: the JKR terms. State, council and expressway deadlines are placeholders until each agency confirms them. The app marks these "(assumed)" and says why.

## Who uses it

| Role | What they can do |
|---|---|
| **Public** | Report a hazard with a photo, follow its progress, browse the live map |
| **Officer** (JKR) | In their state: verify, assign and close incidents, see the rankings, use the AI tools |
| **Viewer** (councils, concessionaires, JMG) | Read-only access to dashboards and maps |
| **Admin** | Grant roles and areas, check data sources, verify agency details |

Anyone can register; registering always creates a public account, and only an admin can grant staff access.

## Features

- **Dashboard:** the top 5 roads to fix first, with key figures (open incidents, overdue repairs, weather warnings, high-risk roads).
- **Live map, Current view:** hazards colour-coded by type (grey pothole, green tree, brown sinkhole), with outlines showing status, clusters, filters and MET Malaysia weather warnings.
- **Live map, Prediction view:** roads shaded by predicted risk, with the top reasons for each ("54 mm of rain in the last 3 days").
- **Who maintains this road?** Select any road to see its owner, maintainer and contact.
- **Prioritized roads:** the full ranking with score breakdown bars, a linked mini-map, what-if weights, CSV export and print.
- **Zones:** districts ranked by overdue repairs, plus special zones (limestone and former mining land, where sinkholes are likelier).
- **Road analysis:** one road in depth: pothole history, traffic, natural events, safety and predictions, with an AI-written summary.
- **Report a hazard (public):** in-app camera only, with GPS checked at the moment of the photo. AI suggests the hazard type and severity, the report goes to the responsible agency, and duplicates are merged. A reference number lets the reporter track repairs.
- **Decision assistant:** ask in plain language ("Which 5 federal roads in Perak Tengah should we fix this month?"). It answers from the system's own data and highlights the roads on the map.
- **Settings:** account details, password, language, linked Google account, and deleting the account.
- **Bahasa Melayu and English** throughout, an onboarding tour, and tooltips for jargon (ADT, SLA, PBT).

## How it works

```text
 Public / officers ── browser ──▶ React app ──▶ FastAPI ──▶ Supabase Postgres + PostGIS
                                  (Clerk sign-in)  │                  ▲
                                                   └─ Gemini: photo   │
                                                      check, AI summary, assistant
 GitHub Actions, on a schedule:                                       │
   data jobs ── weather, warnings, news (Gemini), traffic ────────────┤
   nightly model ── train, predict 7 / 30-day risk ───────────────────┘
```

| Layer | Technology |
|---|---|
| Web app | React, TypeScript, Vite, Tailwind, Leaflet maps, Recharts |
| API | Python FastAPI, live priority ranking in SQL |
| Database | Supabase Postgres with PostGIS for road geometry and spatial queries |
| Sign-in | Clerk (email with verification code, or Google), custom pages |
| AI | Google Gemini: photo classification, news extraction, summaries and the assistant. Every number in an AI answer comes from the database |
| Prediction | Gradient-boosted trees (scikit-learn) per hazard, calibrated, with SHAP explanations. They're kept only if they beat a rule-based baseline on a validation period. They are then scored once on a later test period that was kept apart, with 30-day gaps between periods. For potholes the model wins: test PR-AUC 0.180 (95% range 0.150–0.214) vs 0.132 for the baseline, and 72% of potholes fall on the riskiest 10% of roads (nightly run, 1 Dec 2026). For sinkholes and fallen trees the baseline is used |
| Data sources | OpenStreetMap roads and boundaries, Open-Meteo weather, MET Malaysia warnings, data.gov.my flood feed, TomTom live traffic, Malaysian news via Google News |

The whole system runs on free tiers and open data, at **RM0 a month**.

**Road ownership** comes from rules: route numbers (FT for federal, a state letter for state roads, E for expressways), boundaries and council areas. They cover 92,899 road segments, about 38,000 km. The loaded network includes every federal and state road in the Peninsula, plus every road in three detailed areas: within 15 km of UTP Seri Iskandar (the focus area), Kinta, and Kuala Lumpur.

These rules give a best guess, not an official record. So every referral is marked **Provisional** until an officer checks it against an official source (the JKR road register, a state road list, a council boundary map or a site visit) and confirms or corrects it. The Admin page tracks how many roads are checked, how many had the right owner, and which high-priority roads to check next.

## Data: real and demo

The app works like the real thing, but some data is generated for the demo, and the app labels it so.

| Real | Demo or estimated |
|---|---|
| Roads, names, route numbers and boundaries (OpenStreetMap) | Almost all hazard reports (about 8,200), generated to follow the real weather and geology, with a planted demo story around UTP |
| Weather history and forecasts, weather warnings | All accident records (deaths and injuries), as real police data isn't public |
| Live traffic speeds on top roads | Traffic volumes, estimated from road type until JKR census data is imported |
| Hazards found in news articles, and reports submitted through the app | The prediction model, trained on the demo reports |
| | Limestone and mining-land outlines (hand-drawn, approximate) |

Demo records carry a **DEMO DATA** label and can be hidden with one switch. The model card states how much of its training data was demo data. With real reports, the same pipeline retrains itself every night.

Good scores on demo data only show that the pipeline works. They can't show real-world accuracy. So the model is also checked against **real hazards from 12 months of past Malaysian news**. These are kept out of training and off the map. The model card shows how many of them fell on the roads the model ranked riskiest, compared with chance. The news backfill runs daily within the free Gemini quota, so this result fills in as it completes.

## Testing with users

Civil engineering students and lecturers test the app in English and Bahasa Melayu (spec §9.4). The tasks are:
- report a pothole on a phone
- find the top road in a district
- explain why it ranks first
- check a road's owner
- say whether the top 5 rankings look right

Targets: 80% of tasks succeed, a SUS score of 70 or more, and a report in under 60 seconds. The app times each report itself, from photo to submit, and splits the result by language. It records no names. The test kit is `docs/user-testing.md`.

## Running it day to day

- **Health:** the Admin page shows a red banner when a data job has stopped. GitHub also emails the team when that happens. Failed jobs are retried twice automatically.
- **Backups:** one command copies the database to the team PC. A second command proves the copy restores: on 1 Dec 2026 it restored all 851,346 rows in 50 seconds.
- **Load:**
  - Ten officers clicking every second get answers within the targets. The one exception is the road layer, which is just over: 537 ms against 500 ms.
  - The test found the dashboard was holding everyone up. Officers in the same area now share one result. It is rebuilt the moment any hazard changes.
- **Sign-in:** tests prove that production ignores the developer shortcut and refuses requests without a real Clerk sign-in.

Details are in `docs/architechture.md` §17.

## Roadmap and sustainability

**1. Pilot with one JKR district (3 months).**
- Perak Tengah officers use it alongside their current process.
- Officers confirm road owners, starting with the 50-road sample.
- Officers vote on the rankings.
- The public reports through the app.
- Success means: road owners confirmed, at least 80% agreement with the ranking, and reports filed in under 60 s.

**2. Real data in (during the pilot).**
- Each source replaces an estimate. The import paths already exist.
- JKR road register: confirmed owners for every federal and state road.
- RTVM traffic census: real traffic volumes in place of the road-type estimates. The Admin page imports the CSV.
- PDRM accident records: real safety scores in place of the demo ones.
- Real reports from the app and from news: the model retrains nightly on them, and the demo data is switched off.

**3. Hand-over to JKR (after the pilot).**
- JKR's IT unit takes over the code, the GitHub repository and the service accounts.
- The architecture doc and its runbook (§17) are the hand-over pack.
- A JKR admin manages officer roles from the Admin page.
- The agencies table is updated with real contacts and the end dates of maintenance contracts.

**4. Scale to every state.**
- The Peninsula road network and its owners are already loaded.
- Adding a state means four steps: officers for that state, its local council boundaries, its traffic data and an ownership check.

**Cost.**
- The pilot runs at RM0 on free tiers (§15).
- A state-wide service needs:
  - Supabase Pro at USD 25 a month, plus a larger compute size if the load test calls for it.
  - An always-on API server, for example Render Starter at USD 7 a month.
  - Paid Gemini use for the photo check.
- That comes to roughly USD 50–100 (about RM 220–450) a month, before any JKR hosting discount.

**Who maintains it.**
- During the pilot: the student team, using the runbook.
- After hand-over: JKR IT.
- Daily work is automatic: data jobs, retraining, health checks and alerts.
- A person is needed for four things: a backup before each change, resolving the alerts, confirming road owners, and reviewing the model card each month.

## Design and HCI basis

- **"Road paint" visual design:** asphalt grey, kerb white and road-marking yellow. Yellow is used only for the one action to take, and route-number plates (FT1, A15, E2) are the signature element.
- **Norman's 7 principles:**
  - Visibility: the legend is always on screen.
  - Feedback: every action confirms itself, with undo for 10 seconds.
  - Constraints: only valid status changes are offered.
  - Mapping: the State › District scope filters every page.
  - Consistency: one source for hazard colours and icons.
  - Affordances: buttons say what happens.
  - Error recovery: errors explain what to do next.
- **Cognitive load:** officers land on one answer ("fix this first") and drill down only if they want to, and the onboarding tour is three steps.
- **Accessibility:** WCAG AA contrast, 44 px touch targets, and hazards distinguishable by icon as well as colour.
- **Language:** full Bahasa Melayu and English, switchable at any time.
- **Mobile-first reporting:** large controls, one photo, and a report in under a minute.
