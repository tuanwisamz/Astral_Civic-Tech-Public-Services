-- Judge feedback, round 2: evidence for the priority weights and for usability.

-- Officers say whether a road's priority looks right (Road Analysis). One vote per person per
-- road; a new vote replaces the old one. The rank, score and weights at the time are kept, so a
-- vote can be read against the ranking the person actually saw.
create table ranking_feedback (
  id bigserial primary key,
  segment_id bigint not null references road_segments(id),
  clerk_id text not null,
  agrees boolean not null,
  reason text check (reason in ('HIGHER', 'LOWER', 'ACTION', 'AGENCY')),
  note text check (length(note) <= 300),
  rank_in_district integer,
  score numeric,
  weights jsonb not null,
  created_at timestamptz not null default now(),
  unique (segment_id, clerk_id),
  check (agrees or reason is not null)  -- a disagreement says which way
);
create index on ranking_feedback (created_at);

-- How long a public report takes, photo to submit (spec G5: under 60 s), and how many photo
-- flows end in a report. One row per capture token. capture_tokens and unsubmitted
-- report_analyses are cleaned up after a day, so the timings live here. No name, no account,
-- no location: only times and the UI language.
create table report_timings (
  token text primary key,
  language text check (language in ('en', 'ms')),
  started_at timestamptz not null default now(),
  analyzed_at timestamptz,
  submitted_at timestamptz
);
create index on report_timings (started_at);

-- Every table gets RLS (migration 0002): the REST API sees nothing, the backend is unaffected.
alter table ranking_feedback enable row level security;
alter table report_timings enable row level security;
