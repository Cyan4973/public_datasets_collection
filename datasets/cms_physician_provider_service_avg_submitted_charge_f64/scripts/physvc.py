#!/usr/bin/env python3
"""CMS Medicare Physician & Other Practitioners - by Provider and Service:
Avg_Sbmtd_Chrg (float64) helper.

Subcommands
  years             print the pinned year table (tab separated, no comments)
  validate-catalog  check data.cms.gov/data.json identity + license for every pinned year
  validate-page     check one projected API page
                    (JSON array of {Rndrng_NPI, HCPCS_Cd, Place_Of_Srvc, Avg_Sbmtd_Chrg})
  target-npi        print the NPI of the last kept row of a year (bisection target)
  csv-npi-at        print the NPI of the first complete CSV line inside a byte-range blob
  csv-extract       reduce a raw CSV byte range to NPI/HCPCS/POS/Avg_Sbmtd_Chrg TSV
                    (download.sh deletes the raw range right after; no names/addresses kept)
  validate-year     check all kept pages of one year: row count, key uniqueness,
                    NPI order across pages, CSV head match, CSV anchor match at the cut
  build             emit one little-endian float64 sample per data year + samples.jsonl

Pure standard library. No network I/O: download.sh does every fetch with curl.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import struct
import sys

DATASET_ID = "cms_physician_provider_service_avg_submitted_charge_f64"
SERIES_ID = "avg_sbmtd_chrg_f64"
PAGE_SIZE = 5000
ROWS_PER_YEAR = 1_000_000          # leading rows of each data-year table, in published order
TITLE_PREFIX = "Medicare Physician & Other Practitioners - by Provider and Service : "
LICENSE_URL = "https://www.usa.gov/government-works"
FIELDS = ("Rndrng_NPI", "HCPCS_Cd", "Place_Of_Srvc", "Avg_Sbmtd_Chrg")
NPI_RE = re.compile(r"[0-9]{10}")
HCPCS_RE = re.compile(r"[0-9A-Z]{5}")
POS_VALUES = ("F", "O")
# Plain base-10 decimal as served by the API ("125", "147.06306306", "0.0012721893").
# An exponent form is tolerated in case CMS ever prints one; sign, blanks, NaN/Inf are not.
VALUE_RE = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
MIN_ANCHOR_MATCH = 2000
HERE = os.path.dirname(os.path.abspath(__file__))


def load_years(path=None):
    path = path or os.path.join(HERE, "years.tsv")
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            year, uuid, found, csv_bytes, csv_url = line.split("\t")
            rows.append({"year": int(year), "uuid": uuid, "found_rows": int(found),
                         "csv_bytes": int(csv_bytes), "csv_url": csv_url})
    return rows


def year_row(year):
    for r in load_years():
        if r["year"] == year:
            return r
    raise SystemExit(f"year {year} not pinned in years.tsv")


def page_offsets():
    return list(range(0, ROWS_PER_YEAR, PAGE_SIZE))


def page_name(offset):
    return f"p{offset:07d}.json"


def parse_value(s, where):
    """Decimal string -> positive finite float64; SystemExit otherwise."""
    if not isinstance(s, str) or not VALUE_RE.fullmatch(s):
        raise SystemExit(f"{where}: Avg_Sbmtd_Chrg {s!r} is blank or not a plain decimal")
    v = float(s)
    if not math.isfinite(v) or v <= 0.0:
        raise SystemExit(f"{where}: Avg_Sbmtd_Chrg {s!r} is not a positive finite amount")
    return v


def parse_page(path, expect=PAGE_SIZE):
    """Return [(npi, hcpcs, pos, value_str)] for one page; SystemExit on any defect."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"{path}: not valid JSON ({exc})")
    if not isinstance(data, list):
        raise SystemExit(f"{path}: expected a JSON array, got {type(data).__name__}")
    if len(data) != expect:
        raise SystemExit(f"{path}: {len(data)} rows, expected {expect} (short/empty page)")
    out = []
    prev_npi = ""
    for i, rec in enumerate(data):
        where = f"{path} row {i}"
        if not isinstance(rec, dict) or tuple(sorted(rec)) != tuple(sorted(FIELDS)):
            raise SystemExit(f"{where}: unexpected record {rec!r}")
        npi, hcpcs, pos, val = (rec[k] for k in FIELDS)
        if not isinstance(npi, str) or not NPI_RE.fullmatch(npi):
            raise SystemExit(f"{where}: bad NPI {npi!r}")
        if not isinstance(hcpcs, str) or not HCPCS_RE.fullmatch(hcpcs):
            raise SystemExit(f"{where}: bad HCPCS_Cd {hcpcs!r}")
        if pos not in POS_VALUES:
            raise SystemExit(f"{where}: bad Place_Of_Srvc {pos!r}")
        parse_value(val, where)
        if npi < prev_npi:
            raise SystemExit(f"{where}: NPI {npi} < previous {prev_npi} (published order is NPI-ascending)")
        prev_npi = npi
        out.append((npi, hcpcs, pos, val))
    return out


def read_year(pages_dir):
    rows = []
    for off in page_offsets():
        p = os.path.join(pages_dir, page_name(off))
        if not os.path.isfile(p):
            raise SystemExit(f"missing page {p}")
        page = parse_page(p)
        if rows and page[0][0] < rows[-1][0]:
            raise SystemExit(f"{p}: first NPI {page[0][0]} < last NPI {rows[-1][0]} of the previous page")
        rows.extend(page)
    if len(rows) != ROWS_PER_YEAR:
        raise SystemExit(f"{pages_dir}: {len(rows)} rows != {ROWS_PER_YEAR}")
    return rows


# ---------------------------------------------------------------- catalog
def cmd_validate_catalog(a):
    with open(a.catalog, "rb") as fh:
        cat = json.loads(fh.read().decode("utf-8"))
    if cat.get("accessRights") != "public":
        raise SystemExit(f"catalog accessRights {cat.get('accessRights')!r}")
    by_uuid = {}
    for ds in cat.get("dataset", []):
        title = str(ds.get("title", ""))
        if not title.startswith(TITLE_PREFIX):
            continue
        uuids = set()
        for u in [ds.get("identifier", "")] + [d.get("accessURL", "") for d in ds.get("distribution", [])]:
            m = re.search(r"/dataset/([0-9a-f-]{36})/", str(u))
            if m:
                uuids.add(m.group(1))
        for u in uuids:
            by_uuid[u] = ds
    evidence = []
    for r in load_years():
        ds = by_uuid.get(r["uuid"])
        if ds is None:
            raise SystemExit(f"catalog lacks a by-Provider-and-Service dataset for {r['uuid']} (DY{r['year']})")
        title = ds["title"]
        temporal = ds.get("temporal") or [{}]
        start = str(temporal[0].get("startDate", ""))
        if not start.startswith(f"{r['year']}-"):
            raise SystemExit(f"{r['uuid']}: temporal start {start!r} is not DY{r['year']}")
        if ds.get("accessLevel") != "public":
            raise SystemExit(f"{r['uuid']}: accessLevel {ds.get('accessLevel')!r}")
        dists = ds.get("distribution", [])
        lic = sorted({str(d.get("license")) for d in dists})
        if lic != [LICENSE_URL]:
            raise SystemExit(f"{r['uuid']}: distribution licenses {lic} != [{LICENSE_URL}]")
        api = [d.get("accessURL") for d in dists if d.get("format") == "API"]
        want_api = f"https://data.cms.gov/data-api/v1/dataset/{r['uuid']}/data"
        if want_api not in api:
            raise SystemExit(f"{r['uuid']}: API accessURL {want_api} not listed ({api})")
        csvs = [d.get("downloadURL") for d in dists if d.get("format") == "CSV"]
        drift = "" if r["csv_url"] in csvs else f" CSV_URL_DRIFT current={csvs}"
        publisher = ds.get("publisher", {}).get("name")
        print(f"catalog_ok DY{r['year']} uuid={r['uuid']} title={title!r} license={lic[0]} "
              f"accessLevel=public publisher={publisher!r} modified={ds.get('modified')} "
              f"api_distributions={len(api)}{drift}")
        evidence.append({"data_year": r["year"], "uuid": r["uuid"], "title": title,
                         "identifier": ds.get("identifier"), "modified": ds.get("modified"),
                         "accessLevel": ds.get("accessLevel"), "publisher": ds.get("publisher"),
                         "licenses": lic, "api_accessURLs": api, "csv_downloadURLs": csvs})
    if a.evidence_out:
        with open(a.evidence_out, "w", encoding="utf-8") as fh:
            json.dump({"catalog_title": cat.get("title"), "catalog_publisher": cat.get("publisher"),
                       "catalog_accessRights": cat.get("accessRights"), "datasets": evidence}, fh, indent=1)
            fh.write("\n")


# ---------------------------------------------------------------- pages / years
def cmd_validate_page(a):
    rows = parse_page(a.page)
    if a.verbose:
        vals = [float(v) for *_, v in rows]
        print(f"page_ok {a.page} rows={len(rows)} min={min(vals)} max={max(vals)}")


def cmd_target_npi(a):
    rows = parse_page(os.path.join(a.pages_dir, page_name(page_offsets()[-1])))
    print(rows[-1][0])


def complete_lines(blob, drop_first):
    """Decode a byte-range blob and keep only complete lines (a cut may split the first/last line)."""
    text = blob.decode("utf-8", errors="replace")
    if drop_first:
        cut = text.find("\n")
        if cut < 0:
            return ""
        text = text[cut + 1:]
    cut = text.rfind("\n")
    return text[:cut + 1] if cut >= 0 else ""


def cmd_csv_npi_at(a):
    with open(a.blob, "rb") as fh:
        text = complete_lines(fh.read(), drop_first=True)
    for row in csv.reader(io.StringIO(text)):
        if row and NPI_RE.fullmatch(row[0]):
            print(row[0])
            return
        raise SystemExit(f"{a.blob}: first complete line does not start with an NPI: {row[:2]!r}")
    raise SystemExit(f"{a.blob}: no complete CSV line in range")


def csv_tuples(text, header):
    idx = [header.index(f) for f in FIELDS]
    out = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) != len(header):
            raise SystemExit(f"CSV row has {len(row)} fields, header has {len(header)}: {row[:2]!r}")
        t = tuple(row[i] for i in idx)
        if any("\t" in x or "\n" in x for x in t):
            raise SystemExit(f"CSV key/value field contains a tab or newline: {t!r}")
        out.append(t)
    return out


def cmd_csv_extract(a):
    """Reduce a raw CSV byte range to the four key/value fields (TSV) so that no provider
    names or addresses stay on disk. head mode also records the header column names."""
    with open(a.blob, "rb") as fh:
        blob = fh.read()
    if a.mode == "head":
        text = complete_lines(blob, drop_first=False)
        nl = text.find("\n")
        header = next(csv.reader(io.StringIO(text[:nl + 1])))
        for f in FIELDS:
            if f not in header:
                raise SystemExit(f"{a.blob}: CSV header lacks {f}")
        with open(a.header_json, "w", encoding="utf-8") as fh:
            json.dump({"columns": header}, fh)
            fh.write("\n")
        rows = csv_tuples(text[nl + 1:], header)
    else:
        with open(a.header_json, encoding="utf-8") as fh:
            header = json.load(fh)["columns"]
        rows = csv_tuples(complete_lines(blob, drop_first=True), header)
    tmp = a.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for t in rows:
            fh.write("\t".join(t) + "\n")
    os.replace(tmp, a.out)
    print(f"csv_extract {a.mode} rows={len(rows)} -> {os.path.basename(a.out)}")


def read_extract(path):
    with open(path, encoding="utf-8") as fh:
        return [tuple(line.rstrip("\n").split("\t")) for line in fh if line.strip()]


def cmd_validate_year(a):
    r = year_row(a.year)
    with open(a.stats, "rb") as fh:
        stats = json.loads(fh.read().decode("utf-8"))
    if stats.get("found_rows") != r["found_rows"]:
        raise SystemExit(f"DY{a.year}: API found_rows {stats.get('found_rows')} != pinned {r['found_rows']}")
    rows = read_year(a.pages_dir)
    keys = [t[:3] for t in rows]
    if len(set(keys)) != len(keys):
        raise SystemExit(f"DY{a.year}: {len(keys) - len(set(keys))} duplicate (NPI, HCPCS, POS) keys "
                         f"(unstable offset paging)")
    not_increasing = sum(1 for x, y in zip(keys, keys[1:]) if not x < y)

    # Head: the first complete CSV rows must equal the first API rows exactly (4 fields, strings).
    head = read_extract(a.csv_head)
    if len(head) < 100:
        raise SystemExit(f"DY{a.year}: only {len(head)} CSV head rows")
    if rows[:len(head)] != head:
        raise SystemExit(f"DY{a.year}: API head rows differ from the published CSV head")

    # Anchor: a CSV window located by NPI bisection must contain the last kept API row,
    # preceded by the same contiguous run of API rows.
    win = read_extract(a.csv_anchor)
    last = rows[-1]
    pos = [i for i, t in enumerate(win) if t == last]
    if len(pos) != 1:
        raise SystemExit(f"DY{a.year}: last kept row {last} found {len(pos)} times in the CSV anchor window "
                         f"({len(win)} rows, NPIs {win[0][0] if win else '-'}..{win[-1][0] if win else '-'})")
    j = pos[0]
    match = 0
    while match <= j and match < len(rows) and win[j - match] == rows[-1 - match]:
        match += 1
    if match <= j and match < MIN_ANCHOR_MATCH:
        raise SystemExit(f"DY{a.year}: CSV row {j - match} of the anchor window differs from API row "
                         f"{ROWS_PER_YEAR - 1 - match}: CSV {win[j - match]} vs API {rows[-1 - match]}")
    if match < MIN_ANCHOR_MATCH:
        raise SystemExit(f"DY{a.year}: only {match} contiguous API rows match the CSV before the anchor "
                         f"(need {MIN_ANCHOR_MATCH})")
    if match <= j:
        raise SystemExit(f"DY{a.year}: CSV row {j - match} of the anchor window differs from API row "
                         f"{ROWS_PER_YEAR - 1 - match}: CSV {win[j - match]} vs API {rows[-1 - match]}")
    vals = [float(t[3]) for t in rows]
    next_npi = win[j + 1][0] if j + 1 < len(win) else ""
    print(f"year_ok DY{a.year} rows={len(rows)} unique_keys={len(set(keys))} key_order_breaks={not_increasing} "
          f"csv_head_match={len(head)} csv_anchor_match={match} (window rows before anchor={j}) "
          f"last_npi={last[0]} next_csv_npi={next_npi} min={min(vals)} max={max(vals)}")


# ---------------------------------------------------------------- build
def cmd_build(a):
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index_rows = []
    total_values = 0
    total_bytes = 0
    for r in load_years():
        pages = os.path.join(a.downloads, "api", f"dy{r['year']}")
        rows = read_year(pages)
        vals = [parse_value(t[3], f"DY{r['year']}") for t in rows]
        blob = struct.pack(f"<{len(vals)}d", *vals)
        stored = struct.unpack(f"<{len(vals)}d", blob)
        if len(set(stored)) < 2:
            raise SystemExit(f"DY{r['year']}: constant series")
        name = f"dy{r['year']}_avg_sbmtd_chrg.bin"
        path = os.path.join(out_dir, name)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, path)
        f32_exact = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        whole = sum(1 for v in stored if v == math.floor(v))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, a.data_root),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "data_year": r["year"],
            "api_dataset_uuid": r["uuid"],
            "source_csv_url": r["csv_url"],
            "row_range": [0, ROWS_PER_YEAR],
            "table_rows": r["found_rows"],
            "first_npi": rows[0][0],
            "last_npi": rows[-1][0],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "whole_dollar_count": whole,
            "f32_exact_count": f32_exact,
            "missing_rows": 0,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        index_rows.append(row)
        total_values += len(vals)
        total_bytes += len(blob)
        print(f"sample DY{r['year']} values={len(vals)} bytes={len(blob)} min={row['min']} max={row['max']} "
              f"distinct={row['distinct_values']} whole={whole} f32_exact={f32_exact} "
              f"npi={row['first_npi']}..{row['last_npi']}")
    tmp = a.index + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, a.index)
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump({"dataset_id": DATASET_ID, "samples": len(index_rows), "values": total_values,
                   "bytes": total_bytes}, fh, indent=1)
        fh.write("\n")
    print(f"build_total samples={len(index_rows)} values={total_values} bytes={total_bytes}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("years")
    p = sub.add_parser("validate-catalog")
    p.add_argument("--catalog", required=True)
    p.add_argument("--evidence-out")
    p = sub.add_parser("validate-page")
    p.add_argument("--page", required=True)
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("target-npi")
    p.add_argument("--pages-dir", required=True)
    p = sub.add_parser("csv-npi-at")
    p.add_argument("--blob", required=True)
    p = sub.add_parser("csv-extract")
    p.add_argument("--blob", required=True)
    p.add_argument("--mode", choices=("head", "window"), required=True)
    p.add_argument("--header-json", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("validate-year")
    for k in ("--pages-dir", "--stats", "--csv-head", "--csv-anchor"):
        p.add_argument(k, required=True)
    p.add_argument("--year", type=int, required=True)
    p = sub.add_parser("build")
    for k in ("--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(k, required=True)
    a = ap.parse_args()
    if a.cmd == "years":
        for r in load_years():
            print(f"{r['year']}\t{r['uuid']}\t{r['found_rows']}\t{r['csv_bytes']}\t{r['csv_url']}")
    else:
        {"validate-catalog": cmd_validate_catalog, "validate-page": cmd_validate_page,
         "target-npi": cmd_target_npi, "csv-npi-at": cmd_csv_npi_at, "csv-extract": cmd_csv_extract,
         "validate-year": cmd_validate_year, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
