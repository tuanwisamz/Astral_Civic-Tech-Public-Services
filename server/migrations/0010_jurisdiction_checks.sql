-- Provisional referrals (CODEFEST judge feedback). Ownership worked out from OSM route numbers
-- or fallback rules is provisional until an officer checks it against an authoritative source
-- (road register, state road list, council boundary). A jurisdiction_overrides row now records
-- that check: CONFIRMED keeps the computed agencies, CORRECTED changes them. No row = provisional.
-- jurisdiction_source on road_segments still says how the computed answer was reached.
alter table jurisdiction_overrides
  add column action text not null default 'CORRECTED' check (action in ('CONFIRMED', 'CORRECTED')),
  add column evidence text;

-- Rows made before this migration were corrections; their reason is the best evidence we have.
update jurisdiction_overrides set evidence = reason where evidence is null;
