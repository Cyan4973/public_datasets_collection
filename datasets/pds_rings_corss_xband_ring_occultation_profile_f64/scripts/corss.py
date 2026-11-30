"""Shared helpers for the CORSS_8001 X-band TAU_01KM recipe (pure stdlib).

Used by discover.py, check_payload.py and build.py. verify.py deliberately does
not import this module: it re-parses labels and tables on its own.
"""

from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

VOLUME_URL = "https://pds-rings.seti.org/holdings/volumes/CORSS_8xxx/CORSS_8001"
MD5_URL = "https://pds-rings.seti.org/holdings/checksums-volumes/CORSS_8xxx/CORSS_8001_md5.txt"
RECORD_BYTES = 180

SOURCES_COLUMNS = [
    "product_id",
    "rev",
    "direction",
    "dsn",
    "ring_event_start",
    "rows",
    "radius_min_km",
    "radius_max_km",
    "highest_detectable_opacity",
    "tab_url",
    "tab_size",
    "tab_md5",
    "lbl_url",
    "lbl_size",
    "lbl_md5",
    "other_stations",
]


def read_md5_list(path: Path) -> dict[str, str]:
    """Map 'CORSS_8001/<relative path>' -> md5 hex from CORSS_8001_md5.txt."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip():
            continue
        digest, rel = line.split(None, 1)
        out[rel.strip()] = digest.lower()
    return out


def xband_tau01_labels(index_tab: Path) -> list[str]:
    """Volume-relative label paths of every X-band TAU_01KM product in index.tab."""
    paths = []
    with index_tab.open(newline="", encoding="ascii") as fh:
        for row in csv.reader(fh):
            if not row:
                continue
            spec = row[0].strip()
            band = row[8].strip()
            if spec.endswith("_TAU_01KM.LBL") and band == "X":
                paths.append(spec)
    return paths


def _kw(text: str, key: str) -> str:
    m = re.search(r"^\s*" + key + r"\s*=\s*\"?([^\"\n<]*)", text, re.M)
    if not m:
        raise ValueError(f"label keyword {key} missing")
    return m.group(1).strip()


def parse_label(path: Path) -> dict:
    text = path.read_text(encoding="ascii")
    lab = {
        "file": path.name,
        "record_bytes": int(_kw(text, "RECORD_BYTES")),
        "file_records": int(_kw(text, "FILE_RECORDS")),
        "rows": int(_kw(text, "ROWS")),
        "row_bytes": int(_kw(text, "ROW_BYTES")),
        "columns": int(_kw(text, "COLUMNS")),
        "series": _kw(text, r"\^SERIES"),
        "product_id": _kw(text, "PRODUCT_ID"),
        "ring_observation_id": _kw(text, "RING_OBSERVATION_ID"),
        "band": _kw(text, "BAND_NAME"),
        "resolution": float(_kw(text, "RADIAL_RESOLUTION")),
        "sampling": float(_kw(text, "RADIAL_SAMPLING_INTERVAL")),
        "rev": int(_kw(text, "REVOLUTION_NUMBER")),
        "dsn": int(_kw(text, "DSN_STATION_NUMBER")),
        "direction": _kw(text, "RING_PROFILE_DIRECTION"),
        "ring_event_start": _kw(text, "RING_EVENT_START_TIME"),
        "ring_event_stop": _kw(text, "RING_EVENT_STOP_TIME"),
        "radius_min": float(_kw(text, "MINIMUM_SAMPLING_PARAMETER")),
        "radius_max": float(_kw(text, "MAXIMUM_SAMPLING_PARAMETER")),
        "highest_opacity": float(_kw(text, "HIGHEST_DETECTABLE_OPACITY")),
        "dataset_id": _kw(text, "DATA_SET_ID"),
    }
    cols = {}
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        name = _kw(block, "NAME")
        cols[name] = (int(_kw(block, "COLUMN_NUMBER")), int(_kw(block, "START_BYTE")), int(_kw(block, "BYTES")), _kw(block, "FORMAT"))
    lab["column_defs"] = cols
    return lab


EXPECTED_COLUMNS = {
    "RING RADIUS": (1, 1, 14, "F14.6"),
    "NORMALIZED SIGNAL POWER": (6, 64, 14, "E14.6"),
    "NORMAL OPTICAL DEPTH": (7, 79, 14, "E14.6"),
    "PHASE SHIFT": (8, 94, 12, "F12.6"),
    "NORMAL OPTICAL DEPTH THRESHOLD": (9, 107, 14, "E14.6"),
}


def check_label(lab: dict) -> None:
    """Raise ValueError unless the label is an X-band 1 km TAU profile of the expected layout."""
    problems = []
    if lab["dataset_id"] != "CO-SR-RSS-4/5-OCC-V2.0":
        problems.append(f"DATA_SET_ID {lab['dataset_id']}")
    if lab["record_bytes"] != RECORD_BYTES or lab["row_bytes"] != RECORD_BYTES:
        problems.append("RECORD_BYTES/ROW_BYTES != 180")
    if lab["file_records"] != lab["rows"]:
        problems.append("FILE_RECORDS != ROWS")
    if lab["columns"] != 13 or len(lab["column_defs"]) != 13:
        problems.append("COLUMNS != 13")
    if lab["band"] != "X":
        problems.append(f"BAND_NAME {lab['band']}")
    if lab["resolution"] != 1.0 or lab["sampling"] != 0.25:
        problems.append("not 1 km resolution / 0.25 km sampling")
    if lab["direction"] not in ("INGRESS", "EGRESS"):
        problems.append(f"RING_PROFILE_DIRECTION {lab['direction']}")
    for name, spec in EXPECTED_COLUMNS.items():
        if lab["column_defs"].get(name) != spec:
            problems.append(f"column {name} {lab['column_defs'].get(name)} != {spec}")
    if not lab["series"].endswith("_TAU_01KM.TAB") or lab["series"] != lab["product_id"]:
        problems.append("^SERIES/PRODUCT_ID mismatch")
    expected_rows = round((lab["radius_max"] - lab["radius_min"]) / lab["sampling"]) + 1
    if expected_rows != lab["rows"]:
        problems.append(f"ROWS {lab['rows']} != radius span/0.25+1 = {expected_rows}")
    if problems:
        raise ValueError(f"{lab['file']}: " + "; ".join(problems))


def _event_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%jT%H:%M:%S.%f")


def select(index_tab: Path, md5_txt: Path, label_dir: Path) -> list[dict]:
    """Apply the recipe selection rule and return one source row per occultation event.

    Candidates: every X-band TAU_01KM product listed in index.tab.
    Event: products with the same REVOLUTION_NUMBER and RING_PROFILE_DIRECTION
    whose [RING_EVENT_START_TIME, RING_EVENT_STOP_TIME] intervals overlap
    (transitively) observe the same stretch of the same occultation from
    different DSN stations. Pick per event: highest HIGHEST_DETECTABLE_OPACITY
    (best SNR), then more rows, then the lower DSN station number.
    """
    md5s = read_md5_list(md5_txt)
    labels = []
    for rel in xband_tau01_labels(index_tab):
        lab = parse_label(label_dir / Path(rel).name)
        check_label(lab)
        lab["rel"] = rel
        lab["t0"] = _event_time(lab["ring_event_start"])
        lab["t1"] = _event_time(lab["ring_event_stop"])
        labels.append(lab)
    labels.sort(key=lambda lab: (lab["rev"], lab["direction"], lab["t0"], lab["dsn"]))
    events: list[list[dict]] = []
    event_end = None
    for lab in labels:
        if events:
            first = events[-1][0]
            if first["rev"] == lab["rev"] and first["direction"] == lab["direction"] and lab["t0"] < event_end:
                events[-1].append(lab)
                event_end = max(event_end, lab["t1"])
                continue
        events.append([lab])
        event_end = lab["t1"]
    out = []
    for group in events:
        pick = sorted(group, key=lambda lab: (-lab["highest_opacity"], -lab["rows"], lab["dsn"]))[0]
        rel_lbl = pick["rel"]
        rel_tab = str(Path(rel_lbl).parent / pick["series"])
        lbl_path = label_dir / Path(rel_lbl).name
        out.append(
            {
                "product_id": pick["ring_observation_id"],
                "rev": str(pick["rev"]),
                "direction": pick["direction"],
                "dsn": str(pick["dsn"]),
                "ring_event_start": pick["ring_event_start"],
                "rows": str(pick["rows"]),
                "radius_min_km": f"{pick['radius_min']:.4f}",
                "radius_max_km": f"{pick['radius_max']:.4f}",
                "highest_detectable_opacity": f"{pick['highest_opacity']:.8f}",
                "tab_url": f"{VOLUME_URL}/{rel_tab}",
                "tab_size": str(pick["rows"] * RECORD_BYTES),
                "tab_md5": md5s[f"CORSS_8001/{rel_tab}"],
                "lbl_url": f"{VOLUME_URL}/{rel_lbl}",
                "lbl_size": str(lbl_path.stat().st_size),
                "lbl_md5": md5s[f"CORSS_8001/{rel_lbl}"],
                "other_stations": ",".join(str(lab["dsn"]) for lab in group if lab is not pick) or "-",
            }
        )
    return out


def read_sources(path: Path) -> list[dict]:
    with path.open(newline="", encoding="ascii") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCES_COLUMNS:
        raise ValueError(f"{path}: unexpected sources.tsv header")
    return rows


def write_sources(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="ascii") as fh:
        writer = csv.DictWriter(fh, fieldnames=SOURCES_COLUMNS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
