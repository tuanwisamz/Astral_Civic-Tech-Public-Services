-- Traffic volume is now an estimate on the ATJ 8/86 bands (adt_source 'ESTIMATE_ATJ', see
-- app/services/traffic.py) instead of the flat 'CLASS_DEFAULT'. Only a census count (RTVM) is
-- measured, so usage is estimated whenever the source isn't RTVM.
drop materialized view if exists segment_components;
create materialized view segment_components as
select
  s.id as segment_id,
  s.state_code,
  s.district_id,
  s.road_class,
  s.owner_agency_id,
  s.adt * (1 + coalesce(s.heavy_pct, 0)) as usage,
  coalesce(s.adt_source, '') not like 'RTVM%' as usage_estimated,
  (select (coalesce(sum(a.deaths), 0) * 3 + coalesce(sum(a.injuries), 0))
          / greatest(s.length_m / 1000.0, 0.1)
     from accidents a
    where a.segment_id = s.id and a.occurred_on >= current_date - interval '3 years') as safety,
  (select max(p.probability) from predictions p
    where p.segment_id = s.id and p.horizon_days = 30) as predicted,
  s.criticality
from road_segments s;
create unique index on segment_components (segment_id);
create index on segment_components (state_code, district_id);

-- As in 0003: materialized views can't have RLS, so keep Supabase's API roles out.
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on segment_components from anon, authenticated';
  end if;
end $$;
