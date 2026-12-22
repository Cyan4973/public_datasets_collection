"""Shared pins and row policy for faostat_qcl_country_livestock_stocks_head_u32.

Used by download.sh (semantic validation), build_faostat.py and
verify_faostat.py. Parsing itself is NOT shared: build uses the csv module,
verify uses an independent anchored bytes regex.
"""

DATASET_ID = "faostat_qcl_country_livestock_stocks_head_u32"
SERIES_ID = DATASET_ID

ZIP_NAME = "Production_Crops_Livestock_E_All_Data_(Normalized).zip"
ZIP_URL = "https://bulks-faostat.fao.org/production/" + ZIP_NAME
ZIP_SIZE = 33921825
ZIP_LAST_MODIFIED = "Wed, 31 Dec 2025 11:33:28 GMT"

# From the zip central directory (range probe of the tail, 2026-12-21).
CSV_MEMBER = "Production_Crops_Livestock_E_All_Data_(Normalized).csv"
CSV_CRC32 = 0x4CCA34D9
CSV_CSIZE = 33913450
CSV_USIZE = 545005770
ZIP_MEMBERS = {
    CSV_MEMBER: (CSV_CRC32, CSV_USIZE),
    "Production_Crops_Livestock_E_AreaCodes.csv": (0xC65E83BE, 5391),
    "Production_Crops_Livestock_E_Elements.csv": (0x5B84720F, 404),
    "Production_Crops_Livestock_E_Flags.csv": (0x23329441, 169),
    "Production_Crops_Livestock_E_ItemCodes.csv": (0xC07895B6, 10838),
}
CSV_ENCODING = "latin-1"

HEADER = [
    "Area Code", "Area Code (M49)", "Area", "Item Code", "Item Code (CPC)",
    "Item", "Element Code", "Element", "Year Code", "Year", "Unit", "Value",
    "Flag", "Note",
]

ELEMENT_CODE = "5111"   # Stocks, unit 'An' (head). 5112 = '1000 An', 5114 = 'No'.
ELEMENT_NAME = "Stocks"
UNIT = "An"

# Live-animal species items reported in head under element 5111.
KEPT_ITEMS = {
    "1107": "Asses",
    "946": "Buffalo",
    "1126": "Camels",
    "866": "Cattle",
    "1016": "Goats",
    "1096": "Horses",
    "1110": "Mules and hinnies",
    "1157": "Other camelids",
    "976": "Sheep",
    "1034": "Swine / pigs",
}
# FAO aggregate items (CPC code 'F....'): sums of kept items, excluded.
AGGREGATE_ITEMS = {
    "1746": "Cattle and Buffaloes",
    "1749": "Sheep and Goats",
}

FIRST_YEAR = 1961
LAST_YEAR = 2024
REGION_AREA_MIN = 5000  # Area Code >= 5000: World / regions / economic groups.

# Composite or former areas -> their parts / successors. A parent row is
# dropped when ANY part has a non-missing value for the same (item, year),
# so no animal is counted twice inside one year's cross-section.
#   351 China = mainland + Hong Kong SAR + Macao SAR + Taiwan Province
#   15 Belgium-Luxembourg, 51 Czechoslovakia, 62 Ethiopia PDR,
#   186 Serbia and Montenegro, 206 Sudan (former), 228 USSR, 248 Yugoslav SFR
PARENT_AREAS = {
    "351": {"41", "96", "128", "214"},
    "15": {"255", "256"},
    "51": {"167", "199"},
    "62": {"238", "178"},
    "186": {"272", "273"},
    "206": {"276", "277"},
    "228": {"1", "52", "57", "63", "73", "108", "113", "119", "126", "146",
            "185", "208", "213", "230", "235"},
    "248": {"80", "98", "154", "198", "186", "272", "273"},
}

MISSING_FLAGS = {"M", "O"}  # O is not used in this release; treated like M.
U32_MAX = 0xFFFFFFFF

# Acceptance / degeneracy thresholds (verify.sh).
MIN_SAMPLE_VALUES = 500
MEDIAN_SAMPLE_VALUES = 1000
MIN_DISTINCT = 300


def parse_value(s):
    """FAOSTAT writes values as 'NNN.000000'. Return int or raise."""
    if "." in s:
        ip, fp = s.split(".", 1)
        if fp.strip("0"):
            raise ValueError(f"non-integer head count {s!r}")
    else:
        ip = s
    if not (ip.isascii() and ip.isdigit()):
        raise ValueError(f"bad head count {s!r}")
    v = int(ip)
    if v > U32_MAX:
        raise ValueError(f"head count {v} >= 2^32")
    return v


def select(records):
    """Apply the row policy.

    records: list of dicts with keys area, item, year (str), value (int or
    None), flag, in file order, already restricted to element 5111 rows.
    Returns (kept list in file order, stats dict).
    """
    stats = {"rows_5111": len(records), "dropped_aggregate_item": 0,
             "dropped_region_area": 0, "dropped_missing": 0,
             "dropped_parent_area": {}, "kept_parent_area": {}}
    cand = []
    for r in records:
        if r["item"] in AGGREGATE_ITEMS:
            stats["dropped_aggregate_item"] += 1
            continue
        if r["item"] not in KEPT_ITEMS:
            raise ValueError(f"unexpected item code {r['item']} under element 5111")
        if int(r["area"]) >= REGION_AREA_MIN:
            stats["dropped_region_area"] += 1
            continue
        if r["value"] is None or r["flag"] in MISSING_FLAGS:
            stats["dropped_missing"] += 1
            continue
        cand.append(r)
    present = {}
    for r in cand:
        present.setdefault((r["item"], r["year"]), set()).add(r["area"])
    kept = []
    for r in cand:
        parts = PARENT_AREAS.get(r["area"])
        if parts and parts & present[(r["item"], r["year"])]:
            d = stats["dropped_parent_area"]
            d[r["area"]] = d.get(r["area"], 0) + 1
            continue
        if parts:
            d = stats["kept_parent_area"]
            d[r["area"]] = d.get(r["area"], 0) + 1
        kept.append(r)
    stats["kept"] = len(kept)
    return kept, stats


def sample_name(year):
    return f"year_{int(year)}.u32le.bin"
