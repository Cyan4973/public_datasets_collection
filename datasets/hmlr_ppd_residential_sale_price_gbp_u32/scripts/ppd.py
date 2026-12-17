#!/usr/bin/env python3
"""HM Land Registry Price Paid Data yearly files -> per-year uint32 price samples.

Subcommands:
  validate  structural check of one downloaded pp-YYYY.csv (called by download.sh)
  build     emit one little-endian uint32 sample per year (category A prices,
            file row order) plus the sample index and ingest stats
  verify    re-derive every sample with an independent byte-level parser and
            check the samples, index and manifest

Policy shared by build and verify (kept identical on purpose):
  - every row must have 16 fields, column 0 must be a {GUID}; otherwise fatal
  - keep rows with PPD category (column 14) == 'A' and record status
    (column 15) == 'A'; category B rows are dropped and counted
  - the price (column 1) must match ^[0-9]+$ and satisfy 1 <= price < 2**32;
    rows violating this are dropped and counted (never clamped); more than
    MAX_BAD_PRICE such rows in one file is fatal
  - only the price is emitted; addresses, postcodes, GUIDs and dates never
    leave the CSV
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "hmlr_ppd_residential_sale_price_gbp_u32"
SERIES_ID = "ppd_category_a_price_gbp_u32"
YEARS = list(range(2006, 2026))
N_FIELDS = 16
GUID_RE = re.compile(r"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
GUID_RE_B = re.compile(rb"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
PRICE_RE = re.compile(r"^[0-9]+$")
PRICE_RE_B = re.compile(rb"^[0-9]+$")
U32_LIMIT = 1 << 32
MAX_BAD_PRICE = 100
MAX_NON_A_STATUS_FRACTION = 0.001
MAX_OUT_OF_YEAR_FRACTION = 0.001
MIN_ROWS_PER_FILE = 100_000
MIN_DISTINCT = 1_000


def log(msg: str) -> None:
    print(msg, flush=True)


def fatal(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# build-side parser (csv.reader)
# --------------------------------------------------------------------------
def parse_csv(path: Path, year: int, check_dates: bool = False):
    """Return (prices array('I'), stats dict) using csv.reader."""
    prices = array("I")
    st = {
        "year": year,
        "rows_total": 0,
        "category_a_kept": 0,
        "category_b_dropped": 0,
        "non_a_record_status_dropped": 0,
        "bad_price_dropped": 0,
        "out_of_year_dates": 0,
        "property_type_counts": {},
    }
    yprefix = f"{year}-"
    with path.open("r", encoding="latin-1", newline="") as fh:
        for lineno, row in enumerate(csv.reader(fh), 1):
            st["rows_total"] += 1
            if len(row) != N_FIELDS:
                fatal(f"{path.name} row {lineno}: {len(row)} fields, expected {N_FIELDS}")
            if not GUID_RE.match(row[0]):
                fatal(f"{path.name} row {lineno}: column 0 is not a GUID: {row[0][:60]!r}")
            if check_dates and not row[2].startswith(yprefix):
                st["out_of_year_dates"] += 1
            cat = row[14]
            status = row[15]
            if cat not in ("A", "B"):
                fatal(f"{path.name} row {lineno}: unknown PPD category {cat!r}")
            if status != "A":
                st["non_a_record_status_dropped"] += 1
                continue
            if cat != "A":
                st["category_b_dropped"] += 1
                continue
            tok = row[1]
            if not PRICE_RE.match(tok):
                st["bad_price_dropped"] += 1
                continue
            p = int(tok)
            if p < 1 or p >= U32_LIMIT:
                st["bad_price_dropped"] += 1
                continue
            prices.append(p)
            st["category_a_kept"] += 1
            pt = row[4]
            st["property_type_counts"][pt] = st["property_type_counts"].get(pt, 0) + 1
    return prices, st


def check_policy(path: Path, st: dict) -> None:
    if st["rows_total"] < MIN_ROWS_PER_FILE:
        fatal(f"{path.name}: only {st['rows_total']} rows (< {MIN_ROWS_PER_FILE})")
    if st["bad_price_dropped"] > MAX_BAD_PRICE:
        fatal(f"{path.name}: {st['bad_price_dropped']} invalid prices (> {MAX_BAD_PRICE})")
    if st["non_a_record_status_dropped"] > MAX_NON_A_STATUS_FRACTION * st["rows_total"]:
        fatal(f"{path.name}: {st['non_a_record_status_dropped']} rows with record status != 'A'")


def cmd_validate(args) -> None:
    path = Path(args.file)
    year = int(args.year)
    if path.stat().st_size < 10_000_000:
        fatal(f"{path.name}: implausibly small ({path.stat().st_size} bytes)")
    with path.open("rb") as fh:
        head = fh.read(2)
    if head != b'"{':
        fatal(f"{path.name}: does not start with a quoted GUID (got {head!r}); HTML error page?")
    prices, st = parse_csv(path, year, check_dates=True)
    check_policy(path, st)
    if st["out_of_year_dates"] > MAX_OUT_OF_YEAR_FRACTION * st["rows_total"]:
        fatal(f"{path.name}: {st['out_of_year_dates']} transfer dates outside {year}")
    if len(prices) < MIN_ROWS_PER_FILE:
        fatal(f"{path.name}: only {len(prices)} category A prices")
    log(
        f"validated {path.name} rows={st['rows_total']} cat_a_kept={st['category_a_kept']} "
        f"cat_b_dropped={st['category_b_dropped']} non_a_status={st['non_a_record_status_dropped']} "
        f"bad_price={st['bad_price_dropped']} out_of_year={st['out_of_year_dates']} "
        f"min={min(prices)} max={max(prices)}"
    )


def to_le_bytes(prices: array) -> bytes:
    a = array("I", prices)
    if a.itemsize != 4:
        fatal("array('I') itemsize is not 4 on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows_out = []
    all_stats = []
    for year in YEARS:
        src = downloads / f"pp-{year}.csv"
        if not src.is_file():
            fatal(f"missing local file {src}; run download.sh")
        prices, st = parse_csv(src, year)
        check_policy(src, st)
        raw = to_le_bytes(prices)
        out = out_dir / f"pp-{year}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, out)
        st["source_file"] = src.name
        st["source_bytes"] = src.stat().st_size
        all_stats.append(st)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(prices),
            "year": year,
            "source_file": src.name,
            "rows_total": st["rows_total"],
            "category_b_dropped": st["category_b_dropped"],
            "min": min(prices),
            "max": max(prices),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rows_out.append(row)
        log(
            f"year={year} rows={st['rows_total']} kept={len(prices)} cat_b_dropped={st['category_b_dropped']} "
            f"non_a_status={st['non_a_record_status_dropped']} bad_price={st['bad_price_dropped']} "
            f"min={row['min']} max={row['max']} bytes={len(raw)}"
        )
    with index_path.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps({"dataset_id": DATASET_ID, "years": all_stats}, indent=2) + "\n")
    total_values = sum(r["value_count"] for r in rows_out)
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    log(f"build summary samples={len(rows_out)} values={total_values} bytes={total_bytes}")


# --------------------------------------------------------------------------
# verify-side parser (independent, byte-level, no csv module)
# --------------------------------------------------------------------------
def parse_bytes(path: Path):
    """Independent parser: every PPD field is double-quoted and the fields we
    need (GUID, price, category, status) never contain '","'. Column 0/1 come
    from the left, columns 14/15 from the right of each physical line."""
    prices = array("I")
    counts = {"rows": 0, "cat_b": 0, "non_a_status": 0, "bad_price": 0}
    sep = b'","'
    with path.open("rb") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.rstrip(b"\r\n")
            if not line:
                fatal(f"{path.name} line {lineno}: empty line")
            if not (line.startswith(b'"') and line.endswith(b'"')):
                fatal(f"{path.name} line {lineno}: not a fully quoted record")
            body = line[1:-1]
            left = body.split(sep, 2)
            right = body.rsplit(sep, 2)
            if len(left) < 3 or len(right) < 3:
                fatal(f"{path.name} line {lineno}: too few fields")
            if body.count(sep) != N_FIELDS - 1:
                fatal(f"{path.name} line {lineno}: {body.count(sep) + 1} fields")
            guid, tok = left[0], left[1]
            cat, status = right[1], right[2]
            counts["rows"] += 1
            if not GUID_RE_B.match(guid):
                fatal(f"{path.name} line {lineno}: column 0 is not a GUID")
            if cat not in (b"A", b"B"):
                fatal(f"{path.name} line {lineno}: unknown category {cat!r}")
            if status != b"A":
                counts["non_a_status"] += 1
                continue
            if cat != b"A":
                counts["cat_b"] += 1
                continue
            if not PRICE_RE_B.match(tok):
                counts["bad_price"] += 1
                continue
            p = int(tok)
            if p < 1 or p >= U32_LIMIT:
                counts["bad_price"] += 1
                continue
            prices.append(p)
    return prices, counts


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads(Path(args.manifest).read_text())
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(YEARS):
        fatal(f"index has {len(rows)} rows, expected {len(YEARS)}")
    by_year = {r["year"]: r for r in rows}
    if sorted(by_year) != YEARS:
        fatal(f"index years {sorted(by_year)} != {YEARS}")
    total_bytes = 0
    total_values = 0
    for year in YEARS:
        r = by_year[year]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                fatal(f"index year {year}: {k}={r.get(k)!r}, expected {v!r}")
        sample = data_root / r["sample_path"]
        raw = sample.read_bytes()
        if len(raw) != r["sample_size_bytes"] or len(raw) != 4 * r["value_count"]:
            fatal(f"{sample}: size {len(raw)} inconsistent with index")
        src = downloads / f"pp-{year}.csv"
        prices, counts = parse_bytes(src)
        if counts["bad_price"] > MAX_BAD_PRICE:
            fatal(f"{src.name}: {counts['bad_price']} invalid prices")
        expect = to_le_bytes(prices)
        if expect != raw:
            fatal(f"{sample}: bytes differ from independent re-derivation "
                  f"(re-derived {len(prices)} values, sample has {len(raw) // 4})")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            fatal(f"{sample}: sha256 mismatch with index")
        stored = array("I")
        stored.frombytes(raw)
        if sys.byteorder != "little":
            stored.byteswap()
        if len(stored) < MIN_ROWS_PER_FILE:
            fatal(f"{sample}: only {len(stored)} values")
        lo, hi = min(stored), max(stored)
        if lo != r["min"] or hi != r["max"]:
            fatal(f"{sample}: min/max {lo}/{hi} != index {r['min']}/{r['max']}")
        if lo == hi:
            fatal(f"{sample}: constant sample")
        distinct = len(set(stored))
        if distinct < MIN_DISTINCT:
            fatal(f"{sample}: only {distinct} distinct values")
        top = max(_counter(stored).values())
        if top / len(stored) >= 0.5:
            fatal(f"{sample}: one value fills {top / len(stored):.1%}")
        if counts["cat_b"] != r["category_b_dropped"]:
            fatal(f"{sample}: category B drop count {counts['cat_b']} != index {r['category_b_dropped']}")
        above_u16 = sum(1 for v in stored if v > 0xFFFF) / len(stored)
        log(f"ok year={year} values={len(stored)} distinct={distinct} min={lo} max={hi} "
            f"cat_b_dropped={counts['cat_b']} frac_above_u16={above_u16:.4f} top_fill={top / len(stored):.4f}")
        total_bytes += len(raw)
        total_values += len(stored)
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fatal(f"manifest must declare exactly one series {SERIES_ID}")
    s = series[0]
    if s.get("sample_count") != len(rows):
        fatal(f"manifest sample_count {s.get('sample_count')} != {len(rows)}")
    if s.get("total_size_bytes") != total_bytes:
        fatal(f"manifest total_size_bytes {s.get('total_size_bytes')} != {total_bytes}")
    log(f"verify summary samples={len(rows)} values={total_values} bytes={total_bytes}")


def _counter(values):
    c: dict[int, int] = {}
    for v in values:
        c[v] = c.get(v, 0) + 1
    return c


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--year", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--data-root", required=True)
    w = sub.add_parser("verify")
    w.add_argument("--downloads", required=True)
    w.add_argument("--data-root", required=True)
    w.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
