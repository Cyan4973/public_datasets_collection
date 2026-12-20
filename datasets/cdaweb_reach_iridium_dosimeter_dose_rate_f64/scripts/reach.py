#!/usr/bin/env python3
"""REACH L1C dosimeter dose_rate recipe tool (pure stdlib).

  reach.py check-license <datacite_6423507.json> <datacite_5988170.json>
  reach.py validate <prefix_file> <sources.tsv row as 9 tab-separated fields>
  reach.py build --recipe-dir R --data-root D

The downloaded objects are byte prefixes [0, range_end) of the daily
all-sensor files (range_end = the dose_rate zVDR's VDRnext pointer), which
hold every CDF header record up to dose_rate, the Epoch / sensor_ids /
dosimeter_flavors data, the complete dose_rate VVR and dose_rate's attribute
entries.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reachcdf import CDFError, CDFPrefix  # noqa: E402

DATASET_ID = "cdaweb_reach_iridium_dosimeter_dose_rate_f64"
FILL = -1e31
FILL_BITS = struct.pack("<d", FILL)
FLAVORS = "XYWZ"  # emitted flavors, one primary series each
EXCLUDED_FLAVORS = "VU"  # statistical siblings of Y (see README); decoded and checked, not emitted
SLOT_FLAVORS = {0: "XY", 1: "WVUZ"}  # DOSE1 slot / DOSE2 slot
SERIES = {f: f"dose_rate_flavor_{f.lower()}_f64" for f in FLAVORS}
MAX_MISSING_FRACTION = 0.10
MIN_VALUES = 1000
MIN_DISTINCT = 50
MAX_TOP_SHARE = 0.80
RECORDS_PER_DAY = 17280  # 86,400 s / 5 s
J2000_TT = dt.datetime(2000, 1, 1, 12, 0, 0)
TT_MINUS_UTC_NS = 69_184_000_000  # 32.184 s + TAI-UTC 37 s (valid 2017-01-01 onward; no leap second since)
SOURCES_HEADER = ["date", "key", "size", "etag", "range_end", "dose_rate_records", "vvr_offset", "sensors",
                  "udl_source"]
# One generation process only: files whose global UDL_Source is "PROVISIONAL"
# (2022-10 .. 2025-04) store 6-significant-digit decimals; "QUICKLOOK" files
# (2025-04-29 onward) store unrounded binary64 and are excluded (see README).
REQUIRED_UDL_SOURCE = "PROVISIONAL"
CHECK_LATTICE = True  # selftest switches this off only to build a fixture for the verifier


def on_6g_lattice(v: float) -> bool:
    """True if v is a 6-significant-digit decimal (zero passes)."""
    return v == 0.0 or float("%.6g" % v) == v


class RecipeError(RuntimeError):
    pass


def day_bounds_tt2000(date: str) -> tuple[int, int]:
    d = dt.datetime.strptime(date, "%Y%m%d")
    if not 2017 <= d.year <= 2026:
        raise RecipeError(f"{date}: outside the leap-second table validity (2017-2026)")
    start = int((d - J2000_TT).total_seconds()) * 1_000_000_000 + TT_MINUS_UTC_NS
    return start, start + 86_400 * 1_000_000_000


def read_sources(recipe_dir: str) -> list[dict]:
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != SOURCES_HEADER:
            raise RecipeError("sources.tsv header mismatch")
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if len(f) != len(SOURCES_HEADER):
                raise RecipeError(f"bad sources.tsv row: {line!r}")
            rows.append(dict(zip(SOURCES_HEADER, f)))
    return rows


def parse_sensors(s: str) -> list[tuple[int, str, str]]:
    out = []
    for item in s.split(","):
        m = re.fullmatch(r"(\d{3}):([XY])([WVUZ])", item)
        if not m:
            raise RecipeError(f"bad sensors entry {item!r}")
        out.append((int(m.group(1)), m.group(2), m.group(3)))
    return out


# ----------------------------------------------------------------------------
# license
# ----------------------------------------------------------------------------
def check_license(paths: list[str]) -> None:
    for path, doi in zip(paths, ("10.5281/zenodo.6423507", "10.5281/zenodo.5988170")):
        try:
            attrs = json.load(open(path, encoding="utf-8"))["data"]["attributes"]
        except (ValueError, KeyError) as exc:
            raise RecipeError(f"{path}: not a DataCite DOI record ({exc})") from None
        if attrs.get("doi", "").lower() != doi:
            raise RecipeError(f"{path}: DOI {attrs.get('doi')} != {doi}")
        titles = " ".join(t.get("title", "") for t in attrs.get("titles", []))
        if "Responsive Environmental Assessment Commercially Hosted" not in titles:
            raise RecipeError(f"{path}: unexpected title {titles!r}")
        ids = sorted(r.get("rightsIdentifier", "") for r in attrs.get("rightsList", []) if r.get("rightsIdentifier"))
        if ids != ["cc-by-4.0"]:
            raise RecipeError(f"{path}: rightsList identifiers {ids} != ['cc-by-4.0']")
        print(f"license ok: {doi} rightsIdentifier=cc-by-4.0 title={titles!r}")


# ----------------------------------------------------------------------------
# decode + validate one prefix
# ----------------------------------------------------------------------------
def decode(path: str, row: dict) -> dict:
    """Parse and fully validate one downloaded prefix against its sources row.
    Returns epochs, sensor list and the raw dose_rate bytes."""
    data = open(path, "rb").read()
    range_end, size = int(row["range_end"]), int(row["size"])
    if len(data) != range_end:
        raise RecipeError(f"{path}: {len(data)} bytes, expected range_end {range_end}")
    try:
        c = CDFPrefix(data, size)
    except CDFError as exc:
        raise RecipeError(f"{path}: {exc}") from None
    date = row["date"]
    expect_lfid = f"reach_all_l1c_prelim_{date}T000000_v1.0.0"
    checks = {
        "Logical_file_id": expect_lfid, "Logical_source": "reach_all_prelim",
        "Data_version": "1.0.0", "Data_type": "prelim>Preliminary", "Data_level": "L1C>Level 1 C",
        "Mission_group": "REACH", "Time_resolution": "5 seconds",
    }
    for k, v in checks.items():
        if c.gattr(k) != v:
            raise RecipeError(f"{path}: global {k}={c.gattr(k)!r}, expected {v!r}")
    if row["udl_source"] != REQUIRED_UDL_SOURCE or c.gattr("UDL_Source") != REQUIRED_UDL_SOURCE:
        raise RecipeError(f"{path}: global UDL_Source={c.gattr('UDL_Source')!r} (pinned {row['udl_source']!r}), "
                          f"expected {REQUIRED_UDL_SOURCE!r}")
    if "zenodo.org/record/6423507" not in c.gattr("Rules_of_use"):
        raise RecipeError(f"{path}: Rules_of_use no longer points to zenodo record 6423507")
    if c.eof != size:
        raise RecipeError(f"{path}: GDR eof {c.eof} != pinned object size {size}")
    for name, dtype in (("Epoch", 33), ("sensor_ids", 4), ("dosimeter_flavors", 51), ("dose_rate", 45)):
        if name not in c.zvars or c.zvars[name].data_type != dtype:
            raise RecipeError(f"{path}: zVariable {name} missing or not type {dtype}")
    if list(c.zvars)[-1] != "dose_rate" or c.vdr_beyond != range_end:
        raise RecipeError(f"{path}: zVDR chain does not stop at dose_rate -> {range_end}")
    dr, ep = c.zvars["dose_rate"], c.zvars["Epoch"]
    sensors = parse_sensors(row["sensors"])
    ns = len(sensors)
    nrec = int(row["dose_rate_records"])
    if dr.dims != [ns, 2] or dr.dim_varys != [True, True] or dr.num_elems != 1 or not dr.flags & 1:
        raise RecipeError(f"{path}: dose_rate shape {dr.dims}/{dr.dim_varys} != [{ns}, 2]")
    if dr.max_rec + 1 != nrec or ep.max_rec + 1 != nrec or ep.dims:
        raise RecipeError(f"{path}: record counts dose_rate {dr.max_rec + 1} Epoch {ep.max_rec + 1} != {nrec}")
    if not c.row_major:
        raise RecipeError(f"{path}: column-major CDF not expected")
    leaves = c.leaves("dose_rate")
    if len(leaves) != 1 or leaves[0][2] != int(row["vvr_offset"]) or leaves[0][3] != 12 + nrec * ns * 16:
        raise RecipeError(f"{path}: dose_rate VVR layout {leaves} differs from pin")
    if leaves[0][2] + leaves[0][3] >= range_end:
        raise RecipeError(f"{path}: dose_rate VVR not complete inside the prefix")
    attrs = c.var_attrs["dose_rate"]
    want = {"FILLVAL": [FILL], "UNITS": "0.01 J / kg", "DEPEND_0": "Epoch",
            "DEPEND_1": "sensor_ids", "DEPEND_2": "dosimeter_flavor_ids", "FIELDNAM": "dose_rate"}
    for k, v in want.items():
        if attrs.get(k) != v:
            raise RecipeError(f"{path}: dose_rate attribute {k}={attrs.get(k)!r}, expected {v!r}")
    ids = struct.unpack(f"<{ns}i", c.read_raw("sensor_ids"))
    raw = c.read_raw("dosimeter_flavors")
    ne = c.zvars["dosimeter_flavors"].num_elems
    flav = [raw[i:i + ne].decode("ascii").strip("\0 ") for i in range(0, len(raw), ne)]
    for s, (sid, f1, f2) in enumerate(sensors):
        if ids[s] != sid:
            raise RecipeError(f"{path}: sensor index {s} id {ids[s]} != pinned {sid}")
        for slot, letter in ((0, f1), (1, f2)):
            label = f"DOSE{slot + 1} (Flavor {letter}) in rad/second"
            if flav[2 * s + slot] != label:
                raise RecipeError(f"{path}: flavor label {flav[2 * s + slot]!r} != {label!r}")
    epochs = struct.unpack(f"<{nrec}q", c.read_raw("Epoch"))
    return {"epochs": epochs, "sensors": sensors, "dose": c.read_raw("dose_rate"), "nrec": nrec}


def day_records(epochs, date: str) -> int:
    """Number of leading records inside the file's UTC day. Epoch must be
    strictly increasing on the 5 s lattice, start inside the day, and at most
    one trailing record (next day's 00:00:00) may lie beyond it."""
    start, end = day_bounds_tt2000(date)
    if epochs[0] < start or epochs[0] >= end:
        raise RecipeError(f"{date}: first Epoch {epochs[0]} outside the UTC day")
    for a, b in zip(epochs, epochs[1:]):
        if b <= a or (b - a) % 5_000_000_000:
            raise RecipeError(f"{date}: Epoch not strictly increasing on the 5 s lattice ({a} -> {b})")
    if (epochs[0] - start) % 5_000_000_000:
        raise RecipeError(f"{date}: Epoch off the 5 s lattice")
    n = len(epochs)
    while n and epochs[n - 1] >= end:
        n -= 1
    if len(epochs) - n > 1 or epochs[len(epochs) - 1] > end:
        raise RecipeError(f"{date}: more than the next-midnight record beyond the day")
    if n > RECORDS_PER_DAY:
        raise RecipeError(f"{date}: {n} in-day records > {RECORDS_PER_DAY}")
    return n


def is_missing(bits: bytes, value: float) -> str:
    if bits == FILL_BITS:
        return "fill"
    if value != value:
        return "nan"
    if math.isinf(value):
        return "inf"
    return ""


def sample_name(date: str, sid: int, slot: int, flavor: str) -> str:
    return f"reach{sid}_{date}_dose{slot + 1}_{flavor.lower()}.bin"


def extract_column(dose: bytes, n_day: int, ns: int, s: int, slot: int):
    """Kept stored 8-byte values (bytes) and missing counts for one column."""
    stride = ns * 16
    base = (2 * s + slot) * 8
    kept = bytearray()
    miss = {"fill": 0, "nan": 0, "inf": 0}
    for r in range(n_day):
        o = r * stride + base
        bits = dose[o:o + 8]
        (v,) = struct.unpack("<d", bits)
        m = is_missing(bits, v)
        if m:
            miss[m] += 1
        else:
            kept += bits
    return bytes(kept), miss


def sample_stats(kept: bytes) -> dict:
    n = len(kept) // 8
    vals = struct.unpack(f"<{n}d", kept) if n else ()
    counts: dict[bytes, int] = {}
    for i in range(n):
        b = kept[8 * i:8 * i + 8]
        counts[b] = counts.get(b, 0) + 1
    top = max(counts.values()) if counts else 0
    return {
        "n": n, "distinct": len(counts), "top_share": (top / n) if n else 1.0,
        "min": min(vals) if n else None, "max": max(vals) if n else None,
        "zero_fraction": (sum(1 for v in vals if v == 0.0) / n) if n else 0.0,
        "negative": sum(1 for v in vals if v < 0.0),
    }


def skip_reason(n_day: int, miss: dict, st: dict) -> str:
    missing = sum(miss.values())
    if st["n"] == 0:
        return "all_missing"
    if missing > MAX_MISSING_FRACTION * n_day:
        return "missing_fraction_gt_0.10"
    if st["n"] < MIN_VALUES:
        return "fewer_than_1000_values"
    if st["distinct"] < MIN_DISTINCT:
        return "fewer_than_50_distinct"
    if st["top_share"] > MAX_TOP_SHARE:
        return "one_value_share_gt_0.80"
    return ""


# ----------------------------------------------------------------------------
# build
# ----------------------------------------------------------------------------
def build(recipe_dir: str, data_root: str) -> None:
    rows = read_sources(recipe_dir)
    dl = os.path.join(data_root, "downloads", DATASET_ID, "cdf")
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    if os.path.isdir(samples_root):  # generated output only: rebuild from scratch
        shutil.rmtree(samples_root)
    for f in FLAVORS:
        os.makedirs(os.path.join(samples_root, SERIES[f]))
    index_rows, skips, excluded = [], [], {}
    totals = {f: {"samples": 0, "bytes": 0, "values": 0} for f in FLAVORS}
    for row in rows:
        path = os.path.join(dl, os.path.basename(row["key"]) + ".prefix")
        dec = decode(path, row)
        date = row["date"]
        n_day = day_records(dec["epochs"], date)
        ns = len(dec["sensors"])
        for s, (sid, f1, f2) in enumerate(dec["sensors"]):
            for slot, flavor in ((0, f1), (1, f2)):
                if flavor not in SLOT_FLAVORS[slot]:
                    raise RecipeError(f"{date} sensor {sid}: flavor {flavor} in slot {slot + 1}")
                if flavor in EXCLUDED_FLAVORS:
                    excluded[flavor] = excluded.get(flavor, 0) + 1
                    continue
                kept, miss = extract_column(dec["dose"], n_day, ns, s, slot)
                st = sample_stats(kept)
                reason = skip_reason(n_day, miss, st)
                if reason:
                    skips.append({"date": date, "sensor_id": sid, "slot": f"DOSE{slot + 1}",
                                  "flavor": flavor, "reason": reason, "day_records": n_day,
                                  "kept": st["n"], **{f"missing_{k}": v for k, v in miss.items()}})
                    continue
                if CHECK_LATTICE:
                    vals = struct.unpack(f"<{st['n']}d", kept)
                    bad = next((v for v in vals if not on_6g_lattice(v)), None)
                    if bad is not None:
                        raise RecipeError(f"{date} sensor {sid} DOSE{slot + 1}: value {bad!r} is not a "
                                          f"6-significant-digit decimal")
                series = SERIES[flavor]
                rel = os.path.join("samples", DATASET_ID, series, sample_name(date, sid, slot, flavor))
                out = os.path.join(data_root, rel)
                with open(out + ".tmp", "wb") as fh:
                    fh.write(kept)
                os.replace(out + ".tmp", out)
                totals[flavor]["samples"] += 1
                totals[flavor]["bytes"] += len(kept)
                totals[flavor]["values"] += st["n"]
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                    "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                    "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": len(kept), "value_count": st["n"],
                    "sha256": hashlib.sha256(kept).hexdigest(),
                    "date_utc": date, "sensor_id": sid, "dosimeter_slot": f"DOSE{slot + 1}",
                    "flavor": flavor, "source_key": row["key"], "day_records": n_day,
                    "missing_fill": miss["fill"], "missing_nan": miss["nan"], "missing_inf": miss["inf"],
                    "distinct_values": st["distinct"], "top_value_share": round(st["top_share"], 6),
                    "zero_fraction": round(st["zero_fraction"], 6), "negative_values": st["negative"],
                    "min": st["min"], "max": st["max"],
                })
        print(f"{date}: day_records={n_day} sensors={ns}", flush=True)
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    stats = {"files": len(rows), "samples": len(index_rows), "skipped": len(skips),
             "excluded_sibling_flavor_columns": excluded,
             "per_series": {SERIES[f]: totals[f] for f in FLAVORS}, "skips": skips}
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    for f in FLAVORS:
        t = totals[f]
        print(f"series {SERIES[f]}: samples={t['samples']} bytes={t['bytes']} values={t['values']}")
    print(f"total samples={len(index_rows)} skipped={len(skips)} "
          f"bytes={sum(t['bytes'] for t in totals.values())}")
    if any(totals[f]["samples"] == 0 for f in FLAVORS):
        raise RecipeError("a flavor series is empty")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license")
    p.add_argument("files", nargs=2)
    p = sub.add_parser("validate")
    p.add_argument("path")
    p.add_argument("fields", nargs=9)
    p = sub.add_parser("build")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            check_license(a.files)
        elif a.cmd == "validate":
            row = dict(zip(SOURCES_HEADER, a.fields))
            dec = decode(a.path, row)
            n_day = day_records(dec["epochs"], row["date"])
            print(f"valid {os.path.basename(a.path)}: records={dec['nrec']} in_day={n_day} sensors={len(dec['sensors'])}")
        else:
            build(a.recipe_dir, a.data_root)
    except RecipeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
