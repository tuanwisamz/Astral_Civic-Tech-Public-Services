"""Traffic volume estimate for roads without a census count (no RTVM data).

The scale is the traffic bands of JKR's road design standard, Arahan Teknik Jalan 8/86: above
10,000, 3,000–10,000, 1,000–3,000, 150–1,000 and below 150 vehicles a day. Each road gets a
band from its OSM road type, urban or rural (within 3 km of a town or inside Ipoh City
Council), and lanes; the official road class sets a floor. The value is the band's geometric
middle, so the estimate is honest about its precision: it orders roads, it doesn't count cars.
Shared by the loader (scripts/build_network.py) and the tests.
"""

ADT_SOURCE = "ESTIMATE_ATJ"  # anything not starting with RTVM is treated as estimated

# Band → representative ADT (geometric middle of the band; the top band is taken as 10k–40k).
BANDS = {1: 90, 2: 390, 3: 1_700, 4: 5_500, 5: 20_000}

# OSM highway → (rural band, urban band).
HIGHWAY_BANDS = {
    "motorway": (5, 5),
    "trunk": (4, 5),
    "primary": (4, 4),
    "secondary": (3, 4),
    "tertiary": (2, 3),
    "unclassified": (2, 3),
    "residential": (1, 2),
    "living_street": (1, 2),
    "service": (1, 1),
}
# The official class sets a floor: a federal route is never a back lane.
CLASS_FLOOR = {"EXPRESSWAY": 5, "FEDERAL": 3, "STATE": 2, "MUNICIPAL": 1, "UNKNOWN": 1}
HEAVY_PCT = {"EXPRESSWAY": 0.15, "FEDERAL": 0.20, "STATE": 0.12, "MUNICIPAL": 0.05, "UNKNOWN": 0.05}


def band(osm_highway: str | None, road_class: str, lanes: int | None, urban: bool) -> int:
    rural_band, urban_band = HIGHWAY_BANDS.get((osm_highway or "").replace("_link", ""), (2, 2))
    b = urban_band if urban else rural_band
    if lanes is not None and lanes >= 4:
        b += 1  # a dual carriageway carries a band more than its type suggests
    return max(1, min(5, max(b, CLASS_FLOOR.get(road_class, 1))))


def estimate_adt(osm_highway: str | None, road_class: str, lanes: int | None, urban: bool) -> int:
    return BANDS[band(osm_highway, road_class, lanes, urban)]
