"""T1.1: one pass over the Geofabrik extract → GeoParquet files in data/raw/.

Perak only (the competition is Perak-based): every public road in the Perak box, plus admin
boundaries (state outlines for the whole Peninsula, since the states table keeps all 13),
critical facilities (hospitals, schools, fire stations), tree features, university campuses
(whose internal roads are private, plan §3 Q2), town and city points (for the traffic
estimate) and geology evidence:
- old mining land: quarries and water bodies (Kinta's lakes are mostly old tin-mining ponds);
- limestone: cave entrances, cliffs, bare rock and named peaks.
build_network.py clips everything to the Perak polygon.
"""

import time

import geopandas as gpd
import osmium
from shapely import wkb
from shapely.geometry import Point

from common import PBF, PENINSULA_BBOX, RAW, ROAD_HIGHWAYS, WGS84, in_box, in_perak

CRITICAL = {"hospital", "school", "fire_station"}
TREE_AREAS = {("natural", "wood"), ("landuse", "forest")}
TOWN_PLACES = {"city", "town"}
WATER_KINDS = {None, "lake", "pond", "reservoir", "basin", "lagoon"}  # not rivers or canals

wkbf = osmium.geom.WKBFactory()


def main() -> None:
    roads, bounds, facilities, trees, campuses, places, geology = [], [], [], [], [], [], []
    started = time.time()
    proc = (
        osmium.FileProcessor(str(PBF))
        .with_locations()
        .with_areas(osmium.filter.TagFilter(("boundary", "administrative"), ("natural", "wood"),
                                            ("landuse", "forest"), ("amenity", "hospital"),
                                            ("amenity", "school"), ("amenity", "university"),
                                            ("landuse", "quarry"), ("natural", "water"),
                                            ("natural", "bare_rock")))
    )
    for obj in proc:
        tags = obj.tags
        try:
            if obj.is_node():
                lon, lat = obj.location.lon, obj.location.lat
                if not in_perak(lon, lat):
                    continue
                if tags.get("amenity") in CRITICAL:
                    facilities.append({"kind": tags["amenity"], "name": tags.get("name"), "geometry": Point(lon, lat)})
                elif tags.get("natural") == "tree":
                    trees.append({"kind": "tree", "geometry": Point(lon, lat)})
                elif tags.get("place") in TOWN_PLACES:
                    places.append({"kind": tags["place"], "name": tags.get("name"), "geometry": Point(lon, lat)})
                elif tags.get("natural") == "cave_entrance":
                    geology.append({"kind": "cave", "name": tags.get("name"), "geometry": Point(lon, lat)})
                elif tags.get("natural") == "peak":
                    geology.append({"kind": "peak", "name": tags.get("name"), "geometry": Point(lon, lat)})

            elif obj.is_way():
                hw = tags.get("highway")
                if hw in ROAD_HIGHWAYS:
                    first = obj.nodes[0].location
                    if not in_perak(first.lon, first.lat):
                        continue
                    if hw == "service" and not tags.get("name"):
                        continue  # parking aisles and driveways
                    if tags.get("access") in ("private", "no") and not tags.get("ref"):
                        continue  # gated and private roads: neither JKR nor a council maintains them
                    roads.append({
                        "osm_id": obj.id, "highway": hw, "ref": tags.get("ref"), "name": tags.get("name"),
                        "operator": tags.get("operator"), "surface": tags.get("surface"),
                        "lanes": tags.get("lanes"), "oneway": tags.get("oneway"),
                        "geometry": wkb.loads(wkbf.create_linestring(obj), hex=True),
                    })
                elif tags.get("natural") in ("tree_row", "cliff"):
                    first = obj.nodes[0].location
                    if in_perak(first.lon, first.lat):
                        line = wkb.loads(wkbf.create_linestring(obj), hex=True)
                        if tags["natural"] == "tree_row":
                            trees.append({"kind": "tree_row", "geometry": line})
                        else:
                            geology.append({"kind": "cliff", "name": tags.get("name"), "geometry": line})

            elif obj.is_area():
                if tags.get("boundary") == "administrative" and tags.get("admin_level") in {"4", "5", "6", "7", "8"}:
                    geom = wkb.loads(wkbf.create_multipolygon(obj), hex=True)
                    c = geom.representative_point()
                    if in_box(c.x, c.y, PENINSULA_BBOX):
                        bounds.append({
                            "osm_id": obj.orig_id(), "from_way": obj.from_way(), "admin_level": int(tags["admin_level"]),
                            "name": tags.get("name"), "name_en": tags.get("name:en"), "name_ms": tags.get("name:ms"),
                            "ref": tags.get("ref"), "iso": tags.get("ISO3166-2"), "geometry": geom,
                        })
                    continue
                geom = wkb.loads(wkbf.create_multipolygon(obj), hex=True)
                c = geom.representative_point()
                if not in_perak(c.x, c.y):
                    continue
                if tags.get("amenity") == "university":
                    campuses.append({"name": tags.get("name"), "geometry": geom})
                elif tags.get("amenity") in CRITICAL:
                    facilities.append({"kind": tags["amenity"], "name": tags.get("name"), "geometry": c})
                elif any(tags.get(k) == v for k, v in TREE_AREAS):
                    trees.append({"kind": "wood", "geometry": geom})
                elif tags.get("landuse") == "quarry":
                    geology.append({"kind": "quarry", "name": tags.get("name"), "geometry": geom})
                elif tags.get("natural") == "water" and tags.get("water") in WATER_KINDS:
                    geology.append({"kind": "water", "name": tags.get("name"), "geometry": geom})
                elif tags.get("natural") == "bare_rock":
                    geology.append({"kind": "bare_rock", "name": tags.get("name"), "geometry": geom})
        except (osmium.InvalidLocationError, RuntimeError):
            continue  # incomplete geometry at the extract's edge

    for name, rows in (("roads", roads), ("boundaries", bounds), ("facilities", facilities), ("trees", trees),
                       ("campuses", campuses), ("places", places), ("geology_osm", geology)):
        gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=WGS84)
        gdf.to_parquet(RAW / f"{name}.parquet")
        print(f"{name:11s} {len(gdf):>8,d} rows")
    print(f"done in {time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
