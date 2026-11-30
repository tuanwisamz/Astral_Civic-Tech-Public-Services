-- Real hazards found in past news (scripts/backfill_news.py), kept apart from incidents.
-- They are only used to check the prediction model against the real world (models.py
-- real_check): never shown on the map, never ranked, never used for training. Old hazards in
-- `incidents` would look open and would leak into the model's labels.
create table real_events (
  id bigserial primary key,
  news_url text not null unique references news_items(url),
  hazard_type text not null check (hazard_type in ('POTHOLE', 'SINKHOLE', 'FALLEN_TREE')),
  event_date date not null,
  segment_id bigint not null references road_segments(id),
  confidence numeric,
  geom geometry(Point, 4326),
  created_at timestamptz default now()
);
create index on real_events (event_date);
create index on real_events (segment_id);

-- Every table gets RLS (migration 0002): the REST API sees nothing, the backend is unaffected.
alter table real_events enable row level security;
