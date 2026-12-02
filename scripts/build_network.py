"""T1.2–T1.6: boundaries, agencies, road segments and their enrichment → Supabase. Perak only.

Reads the GeoParquet files written by extract_osm.py and data/geology.geojson, then replaces
states' geometry, Perak's districts, agencies, zones (karst / ex-mining) and road_segments.

    .venv\\Scripts\\python scripts\\build_network.py [--dry-run] [--use-cache]

Reloading keeps the real records: demo (synthetic) incidents and accidents, predictions and
other derived rows are deleted, then each real incident and accident is snapped to the new
network by its saved location (50 m for app reports, 200 m for news). Real records that no
longer fall on a Perak road are deleted. Nothing is truncated, so news_items (the news job's
memory of what it has read) and report history survive.
"""

import argparse
import math
import time
import uuid
from collections import Counter

import geopandas as gpd
import pandas as pd
import psycopg
import shapely
from shapely.ops import substring

from common import DATA, METRIC_CRS, RAW, UTP, UTP_RADIUS_M, WGS84, sync_dsn
from app.services.jurisdiction import (  # noqa: E402  (path set up by common)
    classify,
    jkr_district_key,
    jkr_state_key,
    responsible,
)
from app.services.traffic import ADT_SOURCE, HEAVY_PCT, estimate_adt  # noqa: E402

NS = uuid.UUID("5a2e1d1c-6a4b-4c1e-9f0e-1b2a3c4d5e6f")
ISO_TO_STATE = {
    "MY-01": "J", "MY-02": "K", "MY-03": "D", "MY-04": "M", "MY-05": "N", "MY-06": "C", "MY-07": "P",
    "MY-08": "A", "MY-09": "R", "MY-10": "B", "MY-11": "T", "MY-14": "KUL", "MY-16": "PJY",
}
STATE_NAMES = {
    "R": "Perlis", "K": "Kedah", "P": "Pulau Pinang", "A": "Perak", "B": "Selangor", "C": "Pahang",
    "T": "Terengganu", "D": "Kelantan", "J": "Johor", "M": "Melaka", "N": "Negeri Sembilan",
    "KUL": "Kuala Lumpur", "PJY": "Putrajaya",
}
PERAK = "A"
MAX_SEGMENT_M = 1000
HIGHWAY_RANK = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
                "living_street", "service"]
URBAN_RADIUS_M = 3000  # within this of a town or city point counts as urban for the traffic estimate
CLASS_CRITICALITY = {"EXPRESSWAY": 0.6, "FEDERAL": 0.6, "STATE": 0.4, "MUNICIPAL": 0.2, "UNKNOWN": 0.2}

# Perak's councils (PBT) by district. OSM has a boundary only for MB Ipoh; elsewhere a council's
# area is its district, split between councils by the nearest council town where a district
# has several. Every owner stays Provisional until an officer checks it (architechture.md §7).
# Bagan Datuk was part of Hilir Perak, so MP Teluk Intan is assumed there: confirm.
PERAK_COUNCILS = {
    "Kinta": [("Majlis Bandaraya Ipoh", None), ("Majlis Daerah Batu Gajah", None)],
    "Perak Tengah": [("Majlis Daerah Perak Tengah", None)],
    "Larut, Matang dan Selama": [("Majlis Perbandaran Taiping", (100.741, 4.851)),
                                  ("Majlis Daerah Selama", (100.687, 5.217))],
    "Hulu Perak": [("Majlis Daerah Gerik", (101.127, 5.428)), ("Majlis Daerah Lenggong", (100.971, 5.104)),
                   ("Majlis Daerah Pengkalan Hulu", (100.999, 5.705))],
    "Manjung": [("Majlis Perbandaran Manjung", None)],
    "Hilir Perak": [("Majlis Perbandaran Teluk Intan", None)],
    "Bagan Datuk": [("Majlis Perbandaran Teluk Intan", None)],
    "Kuala Kangsar": [("Majlis Perbandaran Kuala Kangsar", None)],
    "Kampar": [("Majlis Daerah Kampar", None)],
    "Batang Padang": [("Majlis Daerah Tapah", None)],
    "Muallim": [("Majlis Daerah Tanjong Malim", None)],
    "Kerian": [("Majlis Daerah Kerian", None)],
}
# Districts of the Kinta Valley tin belt: their lakes and ponds are counted as old mining land.
TIN_BELT = {"Kinta", "Kampar", "Batang Padang", "Larut, Matang dan Selama"}
KARST_BUFFER_M = 500


def uid(key: str) -> str:
    return str(uuid.uuid5(NS, key))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --- boundaries -----------------------------------------------------------------------------

def load_boundaries():
    b = gpd.read_parquet(RAW / "boundaries.parquet")
    states = b[(b.admin_level == 4) & b.iso.isin(ISO_TO_STATE)].copy()
    states["code"] = states.iso.map(ISO_TO_STATE)
    states = states.dissolve(by="code", as_index=False)[["code", "geometry"]]

    lvl6 = b[(b.admin_level == 6) & b.name.notna()].copy()
    lvl6["pt"] = lvl6.representative_point()
    lvl6 = gpd.sjoin(lvl6.set_geometry("pt"), states, predicate="within").set_geometry("geometry")
    districts = lvl6.dissolve(by=["code", "name"], as_index=False)[["code", "name", "geometry"]]
    # Kuala Lumpur and Putrajaya have no level-6 districts: each territory is its own district.
    ft = states[states.code.isin(["KUL", "PJY"])].copy()
    ft["name"] = ft.code.map(STATE_NAMES)
    districts = pd.concat([districts[~districts.code.isin(["KUL", "PJY"])], ft[["code", "name", "geometry"]]],
                          ignore_index=True)
    districts = gpd.GeoDataFrame(districts, geometry="geometry", crs=WGS84)
    districts = districts[districts.code == PERAK].reset_index(drop=True)  # Perak only
    districts["id"] = [uid(f"district:{c}:{n}") for c, n in zip(districts.code, districts.name)]
    missing = set(PERAK_COUNCILS) - set(districts.name)
    if missing:
        raise SystemExit(f"Perak districts not found in OSM boundaries: {sorted(missing)}")

    councils = b[(b.admin_level == 7) & (b.name == "Majlis Bandaraya Ipoh")]
    return states, districts, councils


# --- agencies -------------------------------------------------------------------------------

def build_agencies(states, districts, councils, operators: set[str]):
    rows = []

    def add(key, type_, name, state=None, parent=None, geom=None, **extra):
        rows.append({"key": key, "id": uid(f"agency:{key}"), "type": type_, "name": name, "state_code": state,
                     "parent_id": uid(f"agency:{parent}") if parent else None, "geometry": geom, **extra})

    add("JKR_HQ", "JKR_HQ", "JKR Malaysia (HQ)")
    add(jkr_state_key(PERAK), "JKR_STATE", f"JKR Negeri {STATE_NAMES[PERAK]}", PERAK, "JKR_HQ")
    for d in districts.itertuples():
        add(jkr_district_key(d.code, d.name), "JKR_DISTRICT", f"JKR Daerah {d.name}", d.code, jkr_state_key(d.code))

    # Federal maintenance concessionaire for the northern zone, which includes Perak (spec §2).
    # Not verified: an admin confirms it (§5.10).
    add("FED_MAINT:NORTH", "FED_MAINT_CONCESSIONAIRE", "Belati Wangsa (M) Sdn Bhd")

    add("LLM", "LLM", "Lembaga Lebuhraya Malaysia")
    add("JMG", "JMG", "Jabatan Mineral dan Geosains Malaysia")
    add("EXPRESSWAY:UNKNOWN", "EXPRESSWAY_CONCESSIONAIRE", "Expressway concessionaire (not recorded)")
    for op in sorted(operators):
        add(f"EXPRESSWAY:{op}", "EXPRESSWAY_CONCESSIONAIRE", op)

    for name, geom, note in council_areas(districts, councils):
        add(f"PBT:{name}", "PBT", name, PERAK, None, geom, contact={"note": note} if note else None)

    agencies = gpd.GeoDataFrame(rows, geometry="geometry", crs=WGS84)
    for col in ("contract_valid_to", "contact"):
        if col not in agencies:
            agencies[col] = None
    return agencies


def council_areas(districts, councils) -> list[tuple[str, object, str | None]]:
    """(council name, area, note) for every Perak council, one row per council.

    MB Ipoh uses its OSM boundary and MD Batu Gajah takes the rest of Kinta. A district with one
    council gives it the whole district; a district with several is split by the nearest
    council town (Voronoi cells clipped to the district). The note says what was assumed."""
    areas: dict[str, list] = {}
    notes: dict[str, str] = {}
    mbi = councils.geometry.union_all() if len(councils) else None
    for d in districts.itertuples():
        entries = PERAK_COUNCILS[d.name]
        if d.name == "Kinta":
            if mbi is None:
                raise SystemExit("OSM has no boundary for Majlis Bandaraya Ipoh")
            areas.setdefault("Majlis Bandaraya Ipoh", []).append(mbi.intersection(d.geometry))
            areas.setdefault("Majlis Daerah Batu Gajah", []).append(d.geometry.difference(mbi))
            notes["Majlis Daerah Batu Gajah"] = "Area derived as Kinta district minus MB Ipoh; confirm the boundary"
        elif len(entries) == 1:
            name = entries[0][0]
            areas.setdefault(name, []).append(d.geometry)
            notes.setdefault(name, f"Area assumed to be the whole {d.name} district; confirm the boundary")
            if len([n for n in PERAK_COUNCILS.values() if n[0][0] == name]) > 1:
                notes[name] = "Area assumed to cover the whole of the districts it serves; confirm the boundary"
        else:
            town_pts = gpd.GeoSeries(gpd.points_from_xy([t[1][0] for t in entries], [t[1][1] for t in entries]),
                                     crs=WGS84).to_crs(METRIC_CRS)
            district_m = gpd.GeoSeries([d.geometry], crs=WGS84).to_crs(METRIC_CRS).iloc[0]
            cells = shapely.voronoi_polygons(shapely.MultiPoint(list(town_pts)), extend_to=district_m.buffer(5000))
            for (name, _), pt in zip(entries, town_pts):
                cell = next(c for c in cells.geoms if c.contains(pt))
                area = gpd.GeoSeries([cell.intersection(district_m)], crs=METRIC_CRS).to_crs(WGS84).iloc[0]
                areas.setdefault(name, []).append(area)
                notes[name] = f"Area assumed: the part of {d.name} nearest to this council's town; confirm the boundary"
    return [(name, shapely.union_all(parts), notes.get(name)) for name, parts in areas.items()]


# --- segments -------------------------------------------------------------------------------

def cut(line, max_len=MAX_SEGMENT_M):
    n = max(1, math.ceil(line.length / max_len))
    if n == 1:
        return [line]
    step = line.length / n
    return [substring(line, i * step, (i + 1) * step) for i in range(n)]


def authoritative_ref(ref: str | None) -> str:
    """The ref value classify() would pick, used to group ways of the same route."""
    best = classify(ref, None)
    return best.ref or "" if best.source == "REF_TAG" else ""


def pilot_areas(districts) -> gpd.GeoDataFrame:
    """The focus area: a 15 km circle around UTP Seri Iskandar (plan A2). Everything else in
    Perak is tagged PERAK."""
    utp = gpd.GeoSeries(gpd.points_from_xy([UTP[0]], [UTP[1]]), crs=WGS84).to_crs(METRIC_CRS).buffer(UTP_RADIUS_M)
    return gpd.GeoDataFrame([{"pilot": "UTP", "geometry": utp.to_crs(WGS84).iloc[0]}], geometry="geometry", crs=WGS84)


def assign_pilot(points: gpd.GeoSeries, areas: gpd.GeoDataFrame) -> pd.Series:
    """UTP inside the focus circle, PERAK elsewhere."""
    hit = gpd.sjoin(gpd.GeoDataFrame(geometry=points.to_crs(WGS84)), areas, predicate="within", how="left")
    return hit.groupby(level=0).pilot.first().reindex(points.index).fillna("PERAK")


def build_segments(districts, areas):
    roads = gpd.read_parquet(RAW / "roads.parquet")
    log(f"roads in: {len(roads):,}")
    pieces = gpd.overlay(roads, districts[["code", "name", "id", "geometry"]].rename(
        columns={"name": "district", "id": "district_id"}), how="intersection", keep_geom_type=True)
    pieces = pieces.explode(index_parts=False).reset_index(drop=True)  # unique labels for the joins below
    log(f"pieces inside Perak's districts: {len(pieces):,}")

    pieces["route"] = pieces.ref.map(authoritative_ref)
    major = pieces.highway.isin({"motorway", "trunk", "primary", "motorway_link", "trunk_link", "primary_link"})
    # University campuses maintain their own internal roads (plan §3 Q2); public routes through them stay.
    campus_file = RAW / "campuses.parquet"
    if campus_file.exists():
        campuses = gpd.read_parquet(campus_file)
        inside = gpd.sjoin(gpd.GeoDataFrame(geometry=pieces.representative_point()), campuses, predicate="within",
                           how="inner").index.unique()
        private = pieces.index.isin(inside) & (pieces.route == "") & ~major
        pieces = pieces[~private]
        log(f"campus roads dropped: {int(private.sum()):,} ({', '.join(campuses.name.dropna().head(5))}…)")

    pieces = pieces.to_crs(METRIC_CRS)
    pieces["base_hw"] = pieces.highway.str.replace("_link", "", regex=False)
    pieces["name_key"] = pieces.name.fillna("")
    # Ways with no ref and no name aren't merged: nothing says they are the same road.
    anon = (pieces.route == "") & (pieces.name_key == "")
    pieces["group"] = pieces.osm_id.astype(str).where(anon, "")

    out = []
    keys = ["code", "district", "district_id", "route", "name_key", "base_hw", "group"]
    for key, grp in pieces.groupby(keys, sort=False, dropna=False):
        code, district, district_id, route, name, base_hw, _ = key
        merged = shapely.line_merge(shapely.union_all(grp.geometry.values))
        parts = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        refs = grp.ref.dropna()
        ref = refs.mode().iloc[0] if len(refs) else None
        surface = grp.surface.dropna().mode().iloc[0] if grp.surface.notna().any() else None
        lanes = pd.to_numeric(grp.lanes, errors="coerce").max()
        operator = grp.operator.dropna().mode().iloc[0] if grp.operator.notna().any() else None
        osm_ids = sorted(set(int(i) for i in grp.osm_id))
        for part in parts:
            if part.length < 5:  # slivers left by the border cut
                continue
            for seg in cut(part):
                out.append({"code": code, "district": district, "district_id": district_id, "ref": ref,
                            "name": name or None, "osm_highway": base_hw, "surface": surface,
                            "lanes": None if pd.isna(lanes) else int(lanes), "operator": operator,
                            "osm_way_ids": osm_ids, "geometry": seg})
    segs = gpd.GeoDataFrame(out, geometry="geometry", crs=METRIC_CRS)
    segs["length_m"] = segs.length.round(1)
    log(f"segments: {len(segs):,}, total {segs.length_m.sum() / 1000:,.0f} km")
    return segs


# --- enrichment -----------------------------------------------------------------------------

def geology_areas(districts) -> gpd.GeoDataFrame:
    """Limestone (karst) and old mining land: the hand-drawn outlines in data/geology.geojson
    (approximate, Kinta) plus evidence mapped in OSM across Perak (extract_osm.py):
    - old mining land: quarries anywhere, and lakes and ponds in the tin-belt districts;
    - limestone: 500 m around cave entrances, and around cliffs, bare rock and peaks within
      2 km of a cave (limestone hills are where Perak's caves are).
    One row per kind and source, so the Zones page lists a handful of areas, not every pond."""
    hand = gpd.read_file(DATA / "geology.geojson").to_crs(WGS84)
    hand = hand[hand.intersects(districts.geometry.union_all())]  # Perak's outlines only (the file also has KL)
    hand["source"] = "Hand-drawn outline (approximate)"
    rows = [hand[["kind", "name", "source", "geometry"]]]
    osm_file = RAW / "geology_osm.parquet"
    if osm_file.exists():
        osm = gpd.read_parquet(osm_file).to_crs(METRIC_CRS)
        tin = districts[districts.name.isin(TIN_BELT)].to_crs(METRIC_CRS).geometry.union_all()
        water = osm[(osm.kind == "water") & osm.geometry.representative_point().within(tin)]
        mining = pd.concat([osm[osm.kind == "quarry"], water])
        caves = osm[osm.kind == "cave"]
        near_cave = []
        if len(caves):
            cave_zone = caves.geometry.buffer(2000).union_all()
            near_cave = osm[osm.kind.isin(["cliff", "bare_rock", "peak"]) & osm.geometry.intersects(cave_zone)].geometry
        karst = pd.concat([caves.geometry, gpd.GeoSeries(near_cave, crs=METRIC_CRS)]).buffer(KARST_BUFFER_M)
        for kind, name, shapes in (
            ("ex_mining", "Old mining land, Perak (OSM quarries and tin-belt ponds)", mining.geometry),
            ("karst", "Limestone, Perak (OSM caves, cliffs and peaks near caves)", karst),
        ):
            if len(shapes):
                area = gpd.GeoSeries([shapes.union_all()], crs=METRIC_CRS).to_crs(WGS84).iloc[0]
                rows.append(gpd.GeoDataFrame([{"kind": kind, "name": name, "source": "OpenStreetMap",
                                               "geometry": area}], geometry="geometry", crs=WGS84))
        log(f"geology from OSM: {len(mining):,} mining features, {len(caves):,} caves, {len(near_cave):,} karst features")
    return gpd.GeoDataFrame(pd.concat(rows, ignore_index=True), geometry="geometry", crs=WGS84)


def enrich(segs, agencies, areas, districts):
    cls = [classify(r, h) for r, h in zip(segs.ref, segs.osm_highway)]
    segs["road_class"] = [c.road_class for c in cls]
    segs["federal_category"] = [c.federal_category for c in cls]
    segs["jurisdiction_source"] = [c.source for c in cls]

    # Council containing each municipal segment (council areas from council_areas()).
    # agencies["type"], not agencies.type: on a GeoDataFrame, .type is the geometry type.
    pbts = agencies[(agencies["type"] == "PBT") & agencies.geometry.notna()][["key", "geometry"]].to_crs(METRIC_CRS)
    mid = segs.geometry.interpolate(0.5, normalized=True)
    hit = gpd.sjoin(gpd.GeoDataFrame(geometry=mid, crs=METRIC_CRS), pbts, predicate="within", how="left")
    segs["pbt_key"] = hit.groupby(level=0).key.first().reindex(segs.index)
    segs["pilot"] = assign_pilot(mid, areas).values

    op_keys = {k[len("EXPRESSWAY:"):]: k for k in agencies.key if k.startswith("EXPRESSWAY:")}
    ids = dict(zip(agencies.key, agencies.id))
    owners, maintainers = [], []
    for row in segs.itertuples():
        r = responsible(row.road_class, row.code, row.district,
                        row.pbt_key if isinstance(row.pbt_key, str) else None,
                        op_keys.get(row.operator) if isinstance(row.operator, str) else None)
        owners.append(ids[r.owner])
        maintainers.append(ids[r.maintainer])
    segs["owner_agency_id"], segs["maintainer_agency_id"] = owners, maintainers

    # Traffic volume: no census counts (no RTVM), so an estimate on the ATJ 8/86 bands from the OSM
    # road type, lanes and whether the road is urban (services/traffic.py).
    places = gpd.read_parquet(RAW / "places.parquet").to_crs(METRIC_CRS)
    urban = pd.Series(False, index=segs.index)
    if len(places):
        near = shapely.STRtree(places.geometry.values).query(mid.values, predicate="dwithin", distance=URBAN_RADIUS_M)
        urban.iloc[pd.unique(near[0])] = True
    mbi = agencies[agencies.key == "PBT:Majlis Bandaraya Ipoh"].to_crs(METRIC_CRS)
    if len(mbi):
        urban |= mid.within(mbi.geometry.iloc[0])
    segs["adt"] = [estimate_adt(h, c, None if pd.isna(n) else int(n), bool(u))
                   for h, c, n, u in zip(segs.osm_highway, segs.road_class, segs.lanes, urban)]
    segs["heavy_pct"] = segs.road_class.map(HEAVY_PCT)
    segs["adt_source"] = ADT_SOURCE

    geo = geology_areas(districts)
    for kind in ("karst", "ex_mining"):
        polys = geo[geo.kind == kind].to_crs(METRIC_CRS).geometry.union_all()
        segs[kind] = segs.intersects(polys)

    # Criticality (T1.6): road class plus hospitals, schools and fire stations within 1 km.
    fac = gpd.read_parquet(RAW / "facilities.parquet").to_crs(METRIC_CRS)
    weights = fac.kind.map({"hospital": 3.0, "fire_station": 2.0, "school": 1.0})
    tree = shapely.STRtree(fac.geometry.values)
    near = tree.query(segs.geometry.values, predicate="dwithin", distance=1000)
    score = pd.Series(weights.values[near[1]]).groupby(near[0]).sum().reindex(range(len(segs)), fill_value=0)
    segs["criticality"] = (0.5 * segs.road_class.map(CLASS_CRITICALITY).values
                           + 0.5 * (score.values / 10).clip(max=1)).round(3)

    # Tree cover (T1.6), every Perak road: share of a 30 m buffer covered by trees and woods.
    # Intersect each buffer only with nearby canopy shapes (a spatial index), not one huge union:
    # overlapping trees may double-count a little, so the share is capped at 1.
    trees = gpd.read_parquet(RAW / "trees.parquet").to_crs(METRIC_CRS)
    canopy = shapely.make_valid(trees.geometry.where(trees.kind == "wood", trees.geometry.buffer(5)).values)
    buf = shapely.buffer(segs.geometry.values, 30)
    pairs = shapely.STRtree(canopy).query(buf, predicate="intersects")
    covered = pd.Series(shapely.area(shapely.intersection(buf[pairs[0]], canopy[pairs[1]]))).groupby(pairs[0]).sum()
    segs["tree_cover"] = (covered.reindex(range(len(buf)), fill_value=0).values / shapely.area(buf)).clip(max=1).round(3)

    wgs = segs.to_crs(WGS84)
    m = mid.to_crs(WGS84)  # midpoint taken in metres, then expressed in degrees
    segs["cell_id"] = [f"{math.floor(p.y * 10) / 10:.1f}_{math.floor(p.x * 10) / 10:.1f}" for p in m]
    return wgs.assign(**{c: segs[c] for c in segs.columns if c != "geometry"})


# --- load -----------------------------------------------------------------------------------

def ewkt(geom) -> str | None:
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "Polygon":
        geom = shapely.MultiPolygon([geom])
    return f"SRID=4326;{geom.wkt}"


def clean(value):
    """pandas turns missing values into NaN; Postgres needs NULL."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return value


def copy_rows(cur, table: str, columns: list[str], rows) -> None:
    with cur.copy(f"copy {table} ({', '.join(columns)}) from stdin") as cp:
        for r in rows:
            cp.write_row([clean(v) for v in r])


SNAP_SQL = """
    update {table} t set segment_id = (
        select s.id from road_segments s
        where ST_DWithin(s.geom::geography, t.geom::geography, {radius})
        order by s.geom <-> t.geom limit 1)
    where {where}"""


def clear_old(cur) -> dict:
    """Delete the demo and derived rows and unlink the real ones from the old segments, without
    TRUNCATE ... CASCADE (which would also empty news_items and report_analyses)."""
    before = {
        "real_incidents": cur.execute("select count(*) from incidents where not is_synthetic").fetchone()[0],
        "real_accidents": cur.execute("select count(*) from accidents where not is_synthetic").fetchone()[0],
    }
    synthetic = "(select id from incidents where is_synthetic)"
    for sql in (
        # derived from the old network: rebuilt by the nightly model, jobs and people
        "delete from predictions", "delete from traffic_snapshots", "delete from ai_explanations",
        "delete from real_events", "delete from ranking_feedback", "delete from jurisdiction_overrides",
        # demo hazards and accidents
        f"update incidents set duplicate_of = null where duplicate_of in {synthetic}",
        f"update news_items set incident_id = null where incident_id in {synthetic}",
        f"update report_analyses set incident_id = null where incident_id in {synthetic}",
        f"delete from incident_events where incident_id in {synthetic}",
        "delete from incidents where is_synthetic",
        "update news_items set accident_id = null where accident_id in (select id from accidents where is_synthetic)",
        "delete from accidents where is_synthetic",
        # real records stay, unlinked until they are snapped to the new network
        "update incidents set segment_id = null",
        "update accidents set segment_id = null",
        "delete from road_segments",
        "delete from zones",
    ):
        cur.execute(sql)
    return before


def upsert_admin_areas(cur, districts, agencies) -> None:
    """Agencies and districts keep stable ids (uuid5 of their keys), so they are upserted: the
    agency_id/district_id stored on accounts stay valid. Rows outside Perak are deleted."""
    cur.executemany("""
        insert into agencies (id, type, name, state_code, parent_id, contact, geom)
        values (%s, %s, %s, %s, %s, %s, ST_GeomFromEWKT(%s))
        on conflict (id) do update set type = excluded.type, name = excluded.name, state_code = excluded.state_code,
            parent_id = excluded.parent_id, contact = coalesce(agencies.contact, excluded.contact), geom = excluded.geom""",
        [(a.id, a.type, a.name, clean(a.state_code), clean(a.parent_id),
          None if a.contact is None or isinstance(a.contact, float) else psycopg.types.json.Jsonb(a.contact),
          ewkt(a.geometry)) for a in agencies.itertuples()])
    jkr = dict(zip(agencies.key, agencies.id))
    cur.executemany("""
        insert into districts (id, state_code, name, jkr_district_agency_id, geom)
        values (%s, %s, %s, %s, ST_GeomFromEWKT(%s))
        on conflict (id) do update set name = excluded.name, jkr_district_agency_id = excluded.jkr_district_agency_id,
            geom = excluded.geom""",
        [(d.id, d.code, d.name, jkr[jkr_district_key(d.code, d.name)], ewkt(d.geometry)) for d in districts.itertuples()])
    keep_districts, keep_agencies = list(districts.id), list(agencies.id)
    cur.execute("delete from weather_forecasts where district_id is not null and not (district_id = any(%s::uuid[]))",
                (keep_districts,))
    cur.execute("delete from districts where not (id = any(%s::uuid[]))", (keep_districts,))
    cur.execute("update incidents set assigned_agency_id = null where not (assigned_agency_id = any(%s::uuid[]))",
                (keep_agencies,))
    cur.execute("update agencies set parent_id = null where not (id = any(%s::uuid[]))", (keep_agencies,))
    cur.execute("delete from agencies where not (id = any(%s::uuid[]))", (keep_agencies,))


def resnap_real(cur) -> dict:
    """Snap the real incidents (app reports within 50 m, news within 200 m) and news accidents
    (200 m) to the new network. Those that land on no Perak road are deleted."""
    cur.execute(SNAP_SQL.format(table="incidents", radius=50, where="t.source <> 'NEWS'"))
    cur.execute(SNAP_SQL.format(table="incidents", radius=200, where="t.source = 'NEWS'"))
    cur.execute(SNAP_SQL.format(table="accidents", radius=200, where="t.geom is not null"))
    gone = "(select id from incidents where segment_id is null)"
    dropped_incidents = cur.execute("select count(*) from incidents where segment_id is null").fetchone()[0]
    for sql in (
        f"update incidents set duplicate_of = null where duplicate_of in {gone}",
        f"update news_items set incident_id = null where incident_id in {gone}",
        f"update report_analyses set incident_id = null where incident_id in {gone}",
        f"delete from incident_events where incident_id in {gone}",
        "delete from incidents where segment_id is null",
    ):
        cur.execute(sql)
    dropped_accidents = cur.execute("select count(*) from accidents where segment_id is null").fetchone()[0]
    cur.execute("update news_items set accident_id = null where accident_id in "
                "(select id from accidents where segment_id is null)")
    cur.execute("delete from accidents where segment_id is null")
    return {
        "kept_incidents": cur.execute("select count(*) from incidents").fetchone()[0],
        "dropped_incidents": dropped_incidents,
        "kept_accidents": cur.execute("select count(*) from accidents").fetchone()[0],
        "dropped_accidents": dropped_accidents,
    }


def load(states, districts, agencies, segs, geo) -> None:
    with psycopg.connect(sync_dsn(), prepare_threshold=None, autocommit=False) as conn, conn.cursor() as cur:
        before = clear_old(cur)
        log(f"cleared demo and derived rows; real records before: {before}")
        for s in states.itertuples():
            cur.execute("update states set geom = ST_Multi(ST_GeomFromEWKT(%s)) where code = %s", (ewkt(s.geometry), s.code))
        upsert_admin_areas(cur, districts, agencies)
        cur.execute("delete from weather_warnings where geom is null or not ST_Intersects(geom, "
                    "(select geom from states where code = %s))", (PERAK,))
        copy_rows(cur, "zones", ["type", "name", "state_code", "geom"],
                  ((g.kind.upper(), g.name, PERAK, ewkt(g.geometry)) for g in geo.itertuples()))
        cols = ["osm_way_ids", "name", "ref", "road_class", "federal_category", "osm_highway", "surface", "lanes",
                "state_code", "district_id", "owner_agency_id", "maintainer_agency_id", "jurisdiction_source",
                "length_m", "adt", "heavy_pct", "adt_source", "karst", "ex_mining", "tree_cover", "criticality",
                "cell_id", "pilot", "geom"]
        copy_rows(cur, "road_segments", cols, (
            ([int(w) for w in s.osm_way_ids], s.name, s.ref, s.road_class, s.federal_category, s.osm_highway,
             s.surface, None if pd.isna(s.lanes) else int(s.lanes),
             s.code, s.district_id, s.owner_agency_id, s.maintainer_agency_id, s.jurisdiction_source, s.length_m,
             int(s.adt), float(s.heavy_pct), s.adt_source, bool(s.karst), bool(s.ex_mining),
             None if s.tree_cover is None or pd.isna(s.tree_cover) else float(s.tree_cover), float(s.criticality),
             s.cell_id, s.pilot if isinstance(s.pilot, str) else None, f"SRID=4326;{s.geometry.wkt}")
            for s in segs.itertuples()))
        log(f"real records after re-snapping: {resnap_real(cur)}")
        conn.commit()
        log("committed; refreshing segment_components")
        cur.execute("refresh materialized view segment_components")
        cur.execute("analyze road_segments")
        conn.commit()
        size = cur.execute("select pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]
        log(f"database size now {size}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="build everything but don't write to the database")
    ap.add_argument("--use-cache", action="store_true", help="reuse data/raw/segments.parquet from the last build")
    args = ap.parse_args()

    log("boundaries")
    states, districts, councils = load_boundaries()
    log(f"states {len(states)}, districts {len(districts)}, councils with polygons {len(councils)}")
    cached = RAW / "segments.parquet"
    areas = pilot_areas(districts)
    segs = gpd.read_parquet(cached) if args.use_cache else build_segments(districts, areas)
    operators = {o for o, c in zip(segs.operator, segs.ref)
                 if isinstance(o, str) and o and classify(c, None).road_class == "EXPRESSWAY"}
    agencies = build_agencies(states, districts, councils, operators)
    log(f"agencies {len(agencies)}")
    if not args.use_cache:
        segs = enrich(segs, agencies, areas, districts)
        segs.to_parquet(cached)

    print(segs.road_class.value_counts().to_string())
    print("municipal owners:", Counter(
        agencies.set_index("id").name.reindex(segs[segs.road_class == "MUNICIPAL"].owner_agency_id)).most_common(6))
    print("karst segments:", int(segs.karst.sum()), " ex-mining:", int(segs.ex_mining.sum()))
    print("focus area:", segs.pilot.value_counts().to_dict())
    print("traffic estimate by class (median ADT):", segs.groupby("road_class").adt.median().to_dict())
    print(f"total {len(segs):,} segments, {segs.length_m.sum() / 1000:,.0f} km")
    utp = segs[segs.pilot == "UTP"]
    print("UTP area by class:", utp.road_class.value_counts().to_dict())
    print("UTP area municipal owners:", Counter(
        agencies.set_index("id").name.reindex(utp[utp.road_class == "MUNICIPAL"].owner_agency_id)).most_common(4))
    geo = geology_areas(districts)
    if args.dry_run:
        log("dry run: wrote data/raw/segments.parquet, database untouched")
        return
    load(states, districts, agencies, segs, geo)


if __name__ == "__main__":
    main()
