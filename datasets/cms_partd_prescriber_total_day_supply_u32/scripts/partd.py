#!/usr/bin/env python3
"""CMS Medicare Part D Prescribers - by Provider: Tot_Day_Suply (uint32) helper.

Subcommands
  years             print the pinned year table (tab separated, no comments)
  validate-catalog  check data.cms.gov/data.json identity + license for every pinned year
  validate-page     check one projected API page (JSON array of {Prscrbr_NPI, Tot_Day_Suply})
  validate-year     check all pages of one year: row count, NPI uniqueness, CSV head/tail order
  build             emit one little-endian uint32 sample per data year + samples.jsonl

Pure standard library. No network I/O: download.sh does every fetch with curl.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import struct
import sys

DATASET_ID = "cms_partd_prescriber_total_day_supply_u32"
SERIES_ID = "tot_day_suply_u32"
PAGE_SIZE = 5000
TITLE_PREFIX = "Medicare Part D Prescribers - by Provider : "
LICENSE_URL = "https://www.usa.gov/government-works"
FIELDS = ("Prscrbr_NPI", "Tot_Day_Suply")
VALUE_RE = re.compile(r"[0-9]{1,10}")
NPI_RE = re.compile(r"[0-9]{10}")
U32_MAX = 0xFFFFFFFF
# CMS publishes a prescriber row only with >= 11 Part D claims, and every claim
# carries >= 1 day of supply, so Tot_Day_Suply < 11 is impossible in a valid file.
MIN_VALUE = 11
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


def page_offsets(n):
    return list(range(0, n, PAGE_SIZE))


def page_name(offset):
    return f"p{offset:07d}.json"


def parse_page(path, expect):
    """Return [(npi, value)] for one page; raise SystemExit on any semantic defect."""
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
    for i, rec in enumerate(data):
        if not isinstance(rec, dict) or tuple(sorted(rec)) != tuple(sorted(FIELDS)):
            raise SystemExit(f"{path} row {i}: unexpected record {rec!r}")
        npi = rec["Prscrbr_NPI"]
        val = rec["Tot_Day_Suply"]
        if not isinstance(npi, str) or not NPI_RE.fullmatch(npi):
            raise SystemExit(f"{path} row {i}: bad NPI {npi!r}")
        if not isinstance(val, str) or not VALUE_RE.fullmatch(val):
            raise SystemExit(f"{path} row {i}: Tot_Day_Suply {val!r} is blank or not a plain integer")
        v = int(val)
        if v < MIN_VALUE or v > U32_MAX:
            raise SystemExit(f"{path} row {i}: Tot_Day_Suply {v} outside {MIN_VALUE}..2^32-1")
        out.append((npi, v))
    return out


def read_year(pages_dir, found_rows):
    rows = []
    for off in page_offsets(found_rows):
        expect = min(PAGE_SIZE, found_rows - off)
        p = os.path.join(pages_dir, page_name(off))
        if not os.path.isfile(p):
            raise SystemExit(f"missing page {p}")
        rows.extend(parse_page(p, expect))
    if len(rows) != found_rows:
        raise SystemExit(f"{pages_dir}: {len(rows)} rows != pinned found_rows {found_rows}")
    return rows


# ---------------------------------------------------------------- catalog
def cmd_validate_catalog(a):
    with open(a.catalog, "rb") as fh:
        cat = json.loads(fh.read().decode("utf-8"))
    if cat.get("accessRights") != "public":
        raise SystemExit(f"catalog accessRights {cat.get('accessRights')!r}")
    by_uuid = {}
    series_years = []
    for ds in cat.get("dataset", []):
        title = str(ds.get("title", ""))
        if not title.startswith(TITLE_PREFIX):
            continue
        ident = str(ds.get("identifier", ""))
        m = re.search(r"/dataset/([0-9a-f-]{36})/", ident)
        if m:
            by_uuid[m.group(1)] = ds
        series_years.append(title[len(TITLE_PREFIX):])
    evidence = []
    for r in load_years():
        ds = by_uuid.get(r["uuid"])
        if ds is None:
            raise SystemExit(f"catalog lacks by-Provider dataset {r['uuid']} (DY{r['year']})")
        title = ds["title"]
        if "and Drug" in title or "Geography" in title:
            raise SystemExit(f"{r['uuid']}: wrong series {title!r}")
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
              f"accessLevel=public publisher={publisher!r} modified={ds.get('modified')}{drift}")
        evidence.append({"data_year": r["year"], "uuid": r["uuid"], "title": title,
                         "identifier": ds.get("identifier"), "modified": ds.get("modified"),
                         "accessLevel": ds.get("accessLevel"), "accessRights": ds.get("accessRights"),
                         "publisher": ds.get("publisher"), "licenses": lic,
                         "api_accessURLs": api, "csv_downloadURLs": csvs})
    extra = sorted(set(series_years) - {f"{r['year']}-12-03" for r in load_years()})
    if extra:
        print(f"note: catalog lists by-Provider releases not pinned here: {extra}")
    if a.evidence_out:
        with open(a.evidence_out, "w", encoding="utf-8") as fh:
            json.dump({"catalog_title": cat.get("title"), "catalog_publisher": cat.get("publisher"),
                       "catalog_accessRights": cat.get("accessRights"), "datasets": evidence}, fh, indent=1)
            fh.write("\n")


# ---------------------------------------------------------------- pages / years
def cmd_validate_page(a):
    rows = parse_page(a.page, a.expect)
    lo = min(v for _, v in rows)
    hi = max(v for _, v in rows)
    if a.verbose:
        print(f"page_ok {a.page} rows={len(rows)} min={lo} max={hi}")


def csv_rows(blob, from_tail):
    text = blob.decode("utf-8", errors="replace")
    if from_tail:
        cut = text.find("\n")
        if cut < 0:
            raise SystemExit("CSV tail range has no line break")
        text = text[cut + 1:]
    else:
        cut = text.rfind("\n")
        text = text[:cut + 1]
    rows = list(csv.reader(io.StringIO(text)))
    return [r for r in rows if r]


def csv_pairs(rows, npi_idx, val_idx, label):
    out = []
    for r in rows:
        npi = r[npi_idx]
        val = r[val_idx]
        if not NPI_RE.fullmatch(npi) or not re.fullmatch(r"[0-9]+(\.0+)?", val):
            raise SystemExit(f"CSV {label}: unexpected row NPI={npi!r} Tot_Day_Suply={val!r}")
        out.append((npi, int(val.split(".")[0])))
    return out


def cmd_validate_year(a):
    r = year_row(a.year)
    with open(a.stats, "rb") as fh:
        stats = json.loads(fh.read().decode("utf-8"))
    if stats.get("found_rows") != r["found_rows"]:
        raise SystemExit(f"DY{a.year}: API found_rows {stats.get('found_rows')} != pinned {r['found_rows']}")
    rows = read_year(a.pages_dir, r["found_rows"])
    npis = [n for n, _ in rows]
    if len(set(npis)) != len(npis):
        raise SystemExit(f"DY{a.year}: {len(npis) - len(set(npis))} duplicate NPIs across pages (unstable paging)")
    with open(a.csv_head, "rb") as fh:
        head = csv_rows(fh.read(), from_tail=False)
    header = head[0]
    for f in FIELDS:
        if f not in header:
            raise SystemExit(f"DY{a.year}: CSV header lacks {f}")
    ni, vi = header.index("Prscrbr_NPI"), header.index("Tot_Day_Suply")
    hp = csv_pairs(head[1:], ni, vi, "head")
    with open(a.csv_tail, "rb") as fh:
        tail = csv_rows(fh.read(), from_tail=True)
    width = len(header)
    tail = [t for t in tail if len(t) == width]
    tp = csv_pairs(tail, ni, vi, "tail")
    if len(hp) < 50 or len(tp) < 50:
        raise SystemExit(f"DY{a.year}: too few CSV rows for the order check (head {len(hp)}, tail {len(tp)})")
    if rows[:len(hp)] != hp:
        raise SystemExit(f"DY{a.year}: API head rows differ from published CSV head")
    if rows[-len(tp):] != tp:
        raise SystemExit(f"DY{a.year}: API tail rows differ from published CSV tail")
    vals = [v for _, v in rows]
    print(f"year_ok DY{a.year} rows={len(rows)} unique_npi={len(set(npis))} csv_head_match={len(hp)} "
          f"csv_tail_match={len(tp)} min={min(vals)} max={max(vals)} lt11={sum(v < 11 for v in vals)} "
          f"gt65535={sum(v > 65535 for v in vals)}")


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
        rows = read_year(pages, r["found_rows"])
        vals = [v for _, v in rows]
        if len(set(vals)) < 2:
            raise SystemExit(f"DY{r['year']}: constant series")
        blob = struct.pack(f"<{len(vals)}I", *vals)
        name = f"dy{r['year']}_tot_day_suply.bin"
        path = os.path.join(out_dir, name)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, path)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, a.data_root),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "data_year": r["year"],
            "api_dataset_uuid": r["uuid"],
            "source_csv_url": r["csv_url"],
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(set(vals)),
            "count_gt_65535": sum(v > 65535 for v in vals),
            "count_lt_11": sum(v < 11 for v in vals),
            "missing_rows": 0,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        index_rows.append(row)
        total_values += len(vals)
        total_bytes += len(blob)
        print(f"sample DY{r['year']} values={len(vals)} bytes={len(blob)} min={row['min']} max={row['max']} "
              f"distinct={row['distinct_values']} gt65535={row['count_gt_65535']}")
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
    p.add_argument("--expect", type=int, required=True)
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("validate-year")
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--pages-dir", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--csv-head", required=True)
    p.add_argument("--csv-tail", required=True)
    p = sub.add_parser("build")
    for k in ("--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(k, required=True)
    a = ap.parse_args()
    if a.cmd == "years":
        for r in load_years():
            print(f"{r['year']}\t{r['uuid']}\t{r['found_rows']}\t{r['csv_bytes']}\t{r['csv_url']}")
    elif a.cmd == "validate-catalog":
        cmd_validate_catalog(a)
    elif a.cmd == "validate-page":
        cmd_validate_page(a)
    elif a.cmd == "validate-year":
        cmd_validate_year(a)
    elif a.cmd == "build":
        cmd_build(a)


if __name__ == "__main__":
    sys.exit(main())
