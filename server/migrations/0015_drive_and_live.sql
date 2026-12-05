-- Drive & Record (officer road scans), live-map support and cheaper hot paths.

-- One officer drive: the GPS trail and what the camera checks found.
create table drive_sessions (
  id uuid primary key default gen_random_uuid(),
  clerk_id text not null,
  started_at timestamptz not null default now(),
  ended_at timestamptz,
  last_seen_at timestamptz not null default now(),
  distance_m numeric not null default 0,
  frames_checked int not null default 0,
  detections int not null default 0,
  trail geometry(LineString, 4326)
);
create index on drive_sessions (started_at desc);
create index on drive_sessions (clerk_id, started_at desc);
alter table drive_sessions enable row level security;

-- Perak cut into small pieces: "is this point in Perak?" then tests a few small polygons through
-- the index instead of the whole state outline on every report and drive frame.
create materialized view coverage_parts as
  select ST_Subdivide(geom, 256) as geom from states where code = 'A' and geom is not null;
create index on coverage_parts using gist (geom);
-- As in 0003: materialized views can't have RLS, so keep Supabase's API roles out.
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on coverage_parts from anon, authenticated';
  end if;
end $$;

-- The live feed reads the newest events; the traffic layer reads the newest snapshots.
create index on incident_events (created_at desc);
create index on traffic_snapshots (ts desc);
