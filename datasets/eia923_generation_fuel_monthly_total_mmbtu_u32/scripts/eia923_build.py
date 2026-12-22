#!/usr/bin/env python3
"""Build EIA-923 Page 1 Tot_MMBtu monthly uint32 samples (pure stdlib).

Decode path per year: outer f923_<year>.zip -> pinned inner
EIA923_Schedules_2_3_4_5*.xlsx -> workbook.xml + rels -> the sheet named
"Page 1 Generation and Fuel Data" -> stream rows with ElementTree.iterparse ->
locate the header row by cell text -> keep the 12 Tot_MMBtu month columns of
rows that pass the fixed, value-independent row filter.
"""
import argparse
import array
import csv
import hashlib
import io
import json
import os
import re
import sys
import zipfile
import zlib
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

DATASET_ID = "eia923_generation_fuel_monthly_total_mmbtu_u32"
SERIES_ID = "eia923_page1_tot_mmbtu_monthly_u32"
SHEET_NAME = "Page 1 Generation and Fuel Data"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PNS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

# Fixed fuel-code policy (EIA-923 "Reported Fuel Type Code"), identical for all years.
# KEEP: fuels burned on site whose Tot_MMBtu is reported quantity x reported heat content.
KEEP_FUELS = frozenset(
    "ANT BIT LIG SUB RC WC SC SGC "        # coal and coal-derived
    "DFO RFO JF KER PC WO PG SGP "          # petroleum and petroleum-derived
    "NG BFG OG H2 "                          # gaseous fuels
    "AB MSB MSN MSW OBG OBL OBS BLQ LFG SLW TDF WDL WDS".split()  # combustible biomass / waste
)
# DROP: non-combustion or EIA-imputed heat equivalents (and purchased steam / other).
DROP_FUELS = frozenset("SUN WND WAT NUC GEO WH MWH OTH PUR".split())
STATE_FUEL_INCREMENT_PLANT_ID = 99999   # EIA imputed "State-Fuel Level Increment" rows
EXCLUDED_STATES = frozenset({"PR"})     # Puerto Rico moved to its own sheet in later years
U32_MAX = 0xFFFFFFFF


def norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def col_index(ref):
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + ord(ch) - 64
        else:
            break
    return n - 1


def resolve_data_dir(repo_root, data_dir):
    return data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)


def read_sources(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def open_inner_xlsx(outer_path, src):
    oz = zipfile.ZipFile(outer_path)
    names = [n for n in oz.namelist() if "Schedules_2_3_4_5" in n and n.lower().endswith(".xlsx")]
    if names != [src["inner_member"]]:
        raise SystemExit(f"{outer_path}: unexpected Schedules 2-5 members {names}")
    info = oz.getinfo(src["inner_member"])
    if "%08x" % info.CRC != src["inner_crc32"] or info.file_size != int(src["inner_size_bytes"]):
        raise SystemExit(f"{outer_path}: inner member CRC/size differ from pin")
    data = oz.read(src["inner_member"])
    if "%08x" % (zlib.crc32(data) & 0xFFFFFFFF) != src["inner_crc32"]:
        raise SystemExit(f"{outer_path}: inner member CRC mismatch after inflate")
    return zipfile.ZipFile(io.BytesIO(data))


def page1_sheet_path(xz):
    wb = ET.fromstring(xz.read("xl/workbook.xml"))
    rid = None
    for sh in wb.iter(NS + "sheet"):
        if " ".join((sh.get("name") or "").split()) == SHEET_NAME:
            if rid is not None:
                raise SystemExit("duplicate Page 1 sheet")
            rid = sh.get(RNS + "id")
    if rid is None:
        raise SystemExit("Page 1 Generation and Fuel Data sheet not found")
    rels = ET.fromstring(xz.read("xl/_rels/workbook.xml.rels"))
    for rel in rels.iter(PNS + "Relationship"):
        if rel.get("Id") == rid:
            target = rel.get("Target")
            return target.lstrip("/") if target.startswith("/") else "xl/" + target
    raise SystemExit(f"relationship {rid} not found")


def shared_strings(xz):
    if "xl/sharedStrings.xml" not in xz.namelist():
        return []
    out = []
    for _, el in ET.iterparse(xz.open("xl/sharedStrings.xml")):
        if el.tag == NS + "si":
            out.append("".join(t.text or "" for t in el.iter(NS + "t")))
            el.clear()
    return out


def iter_rows(xz, path, sst):
    """Yield {col_index: (kind, text)}; kind is 'num', 'str' or 'other'."""
    for _, el in ET.iterparse(xz.open(path)):
        if el.tag != NS + "row":
            continue
        row = {}
        pos = 0
        for c in el.findall(NS + "c"):
            ref = c.get("r")
            idx = col_index(ref) if ref else pos
            pos = idx + 1
            t = c.get("t")
            v = c.find(NS + "v")
            if t == "s":
                row[idx] = ("str", sst[int(v.text)])
            elif t == "inlineStr":
                row[idx] = ("str", "".join(x.text or "" for x in c.iter(NS + "t")))
            elif t == "str":
                row[idx] = ("str", v.text if v is not None else "")
            elif t in (None, "n"):
                if v is not None and v.text is not None:
                    row[idx] = ("num", v.text)
            else:
                row[idx] = ("other", v.text if v is not None else "")
        el.clear()
        yield row


def find_columns(header):
    h = {k: norm(v) for k, (kind, v) in header.items() if kind == "str"}
    vals = list(h.values())
    if "plantid" not in vals or "reportedfueltypecode" not in vals:
        return None
    tcols = []
    for m in MONTHS:
        cand = [k for k, x in h.items() if x.startswith("totmmbtu" + m)]
        if len(cand) != 1:
            return None
        tcols.append(cand[0])
    if tcols != sorted(tcols):
        raise SystemExit("Tot_MMBtu month columns out of order")
    state = [k for k, x in h.items() if x in ("state", "plantstate")]
    if len(state) != 1:
        raise SystemExit("state column not unique")
    return {
        "plant": [k for k, x in h.items() if x == "plantid"][0],
        "fuel": [k for k, x in h.items() if x == "reportedfueltypecode"][0],
        "state": state[0],
        "tot": tcols,
        "header_text": [header[k][1] for k in tcols],
    }


def parse_int_text(text):
    try:
        d = Decimal(text.strip())
    except (InvalidOperation, AttributeError):
        return None
    if not d.is_finite() or d != d.to_integral_value():
        return None
    return int(d)


def extract_year(outer_path, src):
    """Return (values list, stats dict). Raises SystemExit on structural surprises."""
    xz = open_inner_xlsx(outer_path, src)
    sheet = page1_sheet_path(xz)
    sst = shared_strings(xz)
    cols = None
    stats = {
        "year": int(src["year"]), "sheet_path": sheet, "header_row_ordinal": None,
        "data_rows": 0, "rows_kept": 0, "rows_dropped_fuel": 0, "rows_dropped_state_fuel_increment": 0,
        "rows_dropped_pr": 0, "rows_dropped_placeholder": 0, "rows_blank_skipped": 0,
        "placeholder_cells": {}, "fuel_rows_kept": {}, "non_integer_cells": 0,
        "rows_dropped_negative": 0, "negative_rows": [],
        "negative_cells": 0, "out_of_range_cells": 0,
    }
    values = []
    for ordinal, row in enumerate(iter_rows(xz, sheet, sst)):
        if cols is None:
            cols = find_columns(row)
            if cols is not None:
                stats["header_row_ordinal"] = ordinal
                stats["header_text"] = cols["header_text"]
            elif ordinal > 30:
                raise SystemExit("header row not found in first 30 rows")
            continue
        plant = row.get(cols["plant"], ("str", ""))[1].strip()
        fuel = row.get(cols["fuel"], ("str", ""))[1].strip().upper()
        if plant == "" and fuel == "":
            if any(row.get(k, ("str", ""))[1].strip() for k in cols["tot"]):
                raise SystemExit(f"row {ordinal}: month values without plant/fuel")
            stats["rows_blank_skipped"] += 1
            continue
        stats["data_rows"] += 1
        pid = parse_int_text(plant)
        if pid is None:
            raise SystemExit(f"row {ordinal}: bad plant id {plant!r}")
        if fuel in DROP_FUELS:
            stats["rows_dropped_fuel"] += 1
            continue
        if fuel not in KEEP_FUELS:
            raise SystemExit(f"row {ordinal}: unknown fuel code {fuel!r}; extend the fixed policy")
        if pid == STATE_FUEL_INCREMENT_PLANT_ID:
            stats["rows_dropped_state_fuel_increment"] += 1
            continue
        if row.get(cols["state"], ("str", ""))[1].strip().upper() in EXCLUDED_STATES:
            stats["rows_dropped_pr"] += 1
            continue
        cells = [row.get(k) for k in cols["tot"]]
        placeholder = None
        for cell in cells:
            if cell is None or (cell[0] == "str" and cell[1].strip() in ("", ".")):
                placeholder = "blank" if cell is None or cell[1].strip() == "" else "."
                break
        if placeholder is not None:
            stats["rows_dropped_placeholder"] += 1
            stats["placeholder_cells"][placeholder] = stats["placeholder_cells"].get(placeholder, 0) + 1
            continue
        row_vals = []
        for cell in cells:
            if cell[0] != "num":
                raise SystemExit(f"row {ordinal}: non-numeric Tot_MMBtu cell {cell!r}")
        ints = [parse_int_text(cell[1]) for cell in cells]
        if all(iv is not None for iv in ints) and any(iv < 0 for iv in ints):
            # Negative heat input is a physically impossible reporting adjustment:
            # drop the whole row (documented, counted), like placeholder rows.
            stats["rows_dropped_negative"] += 1
            stats["negative_cells"] += sum(1 for iv in ints if iv < 0)
            stats["negative_rows"].append({"row": ordinal, "plant_id": pid, "fuel": fuel,
                                           "values": [cell[1] for cell in cells]})
            continue
        for cell in cells:
            iv = parse_int_text(cell[1])
            if iv is None:
                stats["non_integer_cells"] += 1
                continue
            if iv > U32_MAX:
                stats["out_of_range_cells"] += 1
                continue
            row_vals.append(iv)
        values.extend(row_vals)
        stats["rows_kept"] += 1
        stats["fuel_rows_kept"][fuel] = stats["fuel_rows_kept"].get(fuel, 0) + 1
    if cols is None:
        raise SystemExit("header row not found")
    stats["value_count"] = len(values)
    stats["year_usable"] = (stats["non_integer_cells"] == 0
                            and stats["out_of_range_cells"] == 0 and len(values) == 12 * stats["rows_kept"])
    return values, stats


def to_le_bytes(values):
    arr = array.array("I", values)
    if arr.itemsize != 4:
        arr = array.array("L", values)
        assert arr.itemsize == 4
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def sample_rel_path(year):
    return f"samples/{DATASET_ID}/{SERIES_ID}/f923_{year}_page1_tot_mmbtu.u32le.bin"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    args = ap.parse_args()
    data = resolve_data_dir(args.repo_root, args.data_dir)
    dl = os.path.join(data, "downloads", DATASET_ID)
    sample_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data, "index", DATASET_ID)
    filt_dir = os.path.join(data, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        os.remove(os.path.join(sample_dir, name))

    index_rows, all_stats = [], []
    for src in read_sources(args.sources):
        year = int(src["year"])
        outer = os.path.join(dl, f"f923_{year}.zip")
        if os.path.getsize(outer) != int(src["size_bytes"]):
            raise SystemExit(f"{outer}: size differs from pin; rerun download.sh")
        values, stats = extract_year(outer, src)
        all_stats.append(stats)
        print(f"year={year} rows_kept={stats['rows_kept']} values={stats['value_count']} "
              f"dropped_fuel={stats['rows_dropped_fuel']} dropped_99999={stats['rows_dropped_state_fuel_increment']} "
              f"dropped_pr={stats['rows_dropped_pr']} dropped_placeholder={stats['rows_dropped_placeholder']} "
              f"dropped_negative={stats['rows_dropped_negative']} "
              f"usable={stats['year_usable']}", flush=True)
        if not stats["year_usable"]:
            print(f"year={year} DROPPED: non-integer/out-of-range Tot_MMBtu cells", flush=True)
            continue
        payload = to_le_bytes(values)
        rel = sample_rel_path(year)
        with open(os.path.join(data, rel), "wb") as fh:
            fh.write(payload)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(values),
            "data_year": year, "plant_fuel_rows": stats["rows_kept"], "months_per_row": 12,
            "min": min(values), "max": max(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_resource": f"f923_{year}", "source_member": src["inner_member"],
        })
    if not index_rows:
        raise SystemExit("no usable years")
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump({"dataset_id": DATASET_ID, "keep_fuels": sorted(KEEP_FUELS),
                   "drop_fuels": sorted(DROP_FUELS), "years": all_stats}, fh, indent=1, sort_keys=True)
    total = sum(r["sample_size_bytes"] for r in index_rows)
    vals = sum(r["value_count"] for r in index_rows)
    print(f"samples={len(index_rows)} values={vals} bytes={total}")


if __name__ == "__main__":
    main()
