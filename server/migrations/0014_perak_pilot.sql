-- Perak only: every road in Perak is loaded, so a segment's area is UTP (the focus area, 15 km
-- around UTP Seri Iskandar) or PERAK (the rest of the state). The old pilot areas (KINTA, KL)
-- are gone. NOT VALID: rows from before the Perak rebuild aren't checked; build_network.py
-- replaces them. New and updated rows are checked.
alter table road_segments drop constraint if exists road_segments_pilot_check;
alter table road_segments add constraint road_segments_pilot_check check (pilot in ('UTP', 'PERAK')) not valid;
