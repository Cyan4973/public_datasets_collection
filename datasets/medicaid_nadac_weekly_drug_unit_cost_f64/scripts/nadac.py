#!/usr/bin/env python3
"""Build / verify / validate the CMS NADAC monthly-release nadac_per_unit f64 samples.

Pure standard library. Subcommands:
  validate-download  check one downloaded annual CSV (header, row count, as-of dates)
  build              emit one little-endian float64 sample per selected release
  verify             independently re-derive every sample and check index/manifest
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "medicaid_nadac_weekly_drug_unit_cost_f64"
SERIES_ID = "nadac_per_unit_f64"
YEARS = (2022, 2023, 2024, 2025, 2026)
FIRST_MONTH = (2022, 1)
LAST_MONTH = (2026, 12)
MIN_RELEASE_ROWS = 20000
MAX_DROP_FRACTION = 0.005
MIN_DESC_SORTED_FRACTION = 0.99
MIN_DISTINCT_VALUES = 1000

csv.field_size_limit(1 << 24)

_NUM_RE = re.compile(r"^\d+(?:\.\d+)?$|^\.\d+$")
_US_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$")


def norm_header(name: str) -> str:
    return re.sub(r"[\s_]+", "_", name.strip().lstrip("\ufeff").strip().lower())


def parse_date(text: str) -> str:
    """Return ISO YYYY-MM-DD for MM/DD/YYYY or ISO inputs; raise ValueError otherwise."""
    s = text.strip()
    m = _US_DATE.match(s)
    if m:
        mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = _ISO_DATE.match(s)
        if not m:
            raise ValueError(f"unparseable date {text!r}")
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        raise ValueError(f"invalid date {text!r}")
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_price(text: str) -> float | None:
    """Missing-value policy: blank, non-decimal, non-finite or negative -> None (row dropped)."""
    s = text.strip()
    if not s or not _NUM_RE.match(s):
        return None
    v = float(s)
    if not math.isfinite(v) or v < 0.0:
        return None
    return v


def open_reader(path: Path):
    fh = open(path, "r", encoding="utf-8-sig", errors="replace", newline="")
    reader = csv.reader(fh)
    header = next(reader)
    cols = {norm_header(h): i for i, h in enumerate(header)}
    for need in ("nadac_per_unit", "as_of_date", "ndc_description", "ndc"):
        if need not in cols:
            fh.close()
            raise SystemExit(f"{path}: missing required column {need!r}; header={header!r}")
    return fh, reader, header, cols


def csv_path(downloads: Path, year: int) -> Path:
    return downloads / f"nadac_{year}.csv"


# --------------------------------------------------------------------------- validate


def cmd_validate(args: argparse.Namespace) -> None:
    path = Path(args.csv)
    year = int(args.year)
    fh, reader, header, cols = open_reader(path)
    ip, ia = cols["nadac_per_unit"], cols["as_of_date"]
    rows = 0
    bad = 0
    dates: dict[str, int] = {}
    with fh:
        for row in reader:
            if not row:
                continue
            rows += 1
            try:
                d = parse_date(row[ia])
            except (ValueError, IndexError):
                bad += 1
                continue
            dates[d] = dates.get(d, 0) + 1
            if parse_price(row[ip]) is None:
                bad += 1
    wrong_year = sorted(d for d in dates if int(d[:4]) != year)
    print(f"validate year={year} rows={rows} bad_rows={bad} as_of_dates={len(dates)} "
          f"first={min(dates) if dates else None} last={max(dates) if dates else None}")
    if rows < args.min_rows:
        raise SystemExit(f"{path}: only {rows} rows (< {args.min_rows})")
    if len(dates) < args.min_dates:
        raise SystemExit(f"{path}: only {len(dates)} distinct as-of dates (< {args.min_dates})")
    if wrong_year:
        raise SystemExit(f"{path}: as-of dates outside {year}: {wrong_year[:5]}")
    if bad > rows * MAX_DROP_FRACTION:
        raise SystemExit(f"{path}: {bad} unparseable rows of {rows}")
    small = {d: n for d, n in dates.items() if n < MIN_RELEASE_ROWS}
    if small:
        raise SystemExit(f"{path}: releases below {MIN_RELEASE_ROWS} rows: {sorted(small.items())[:5]}")


# --------------------------------------------------------------------------- shared scan


def scan_year(path: Path, year: int) -> tuple[dict, dict]:
    """Group rows by as-of date in source order. Returns (per_date, file_stats)."""
    fh, reader, header, cols = open_reader(path)
    ip, ia, idesc = cols["nadac_per_unit"], cols["as_of_date"], cols["ndc_description"]
    per_date: dict[str, dict] = {}
    rows = 0
    bad_date = 0
    with fh:
        for row in reader:
            if not row:
                continue
            rows += 1
            try:
                d = parse_date(row[ia])
            except (ValueError, IndexError):
                bad_date += 1
                continue
            rec = per_date.get(d)
            if rec is None:
                rec = {"values": array.array("d"), "rows": 0, "dropped": 0,
                       "prev_desc": None, "desc_pairs": 0, "desc_sorted": 0}
                per_date[d] = rec
            rec["rows"] += 1
            desc = row[idesc].strip()
            if rec["prev_desc"] is not None:
                rec["desc_pairs"] += 1
                if rec["prev_desc"] <= desc:
                    rec["desc_sorted"] += 1
            rec["prev_desc"] = desc
            v = parse_price(row[ip]) if ip < len(row) else None
            if v is None:
                rec["dropped"] += 1
            else:
                rec["values"].append(v)
    stats = {"year": year, "path": path.name, "rows": rows, "bad_date_rows": bad_date,
             "header": header, "as_of_dates": len(per_date)}
    return per_date, stats


def select_months(all_dates: list[str]) -> dict[tuple[int, int], str]:
    chosen: dict[tuple[int, int], str] = {}
    for d in sorted(all_dates):
        key = (int(d[:4]), int(d[5:7]))
        if FIRST_MONTH <= key <= LAST_MONTH and key not in chosen:
            chosen[key] = d
    return chosen


def expected_months() -> list[tuple[int, int]]:
    out = []
    y, m = FIRST_MONTH
    while (y, m) <= LAST_MONTH:
        out.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def stored_minmax(values: array.array) -> tuple[float, float]:
    return min(values), max(values)


# --------------------------------------------------------------------------- build


def cmd_build(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    series_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    series_dir.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    releases: dict[str, dict] = {}
    file_stats = []
    for year in YEARS:
        per_date, st = scan_year(csv_path(downloads, year), year)
        for d, rec in per_date.items():
            if d in releases:
                raise SystemExit(f"as-of date {d} appears in more than one annual file")
            if int(d[:4]) != year:
                raise SystemExit(f"as-of date {d} found in {year} file")
            rec["year"] = year
            releases[d] = rec
        file_stats.append(st)
        print(f"scanned year={year} rows={st['rows']} as_of_dates={st['as_of_dates']} bad_date_rows={st['bad_date_rows']}")
        if st["bad_date_rows"]:
            raise SystemExit(f"{year}: {st['bad_date_rows']} rows with unparseable As of Date")

    chosen = select_months(list(releases))
    missing = [m for m in expected_months() if m not in chosen]
    if missing:
        raise SystemExit(f"calendar months without a release: {missing}")

    index_rows = []
    agg = hashlib.sha256()
    total_bytes = 0
    total_values = 0
    total_dropped = 0
    for key in expected_months():
        d = chosen[key]
        rec = releases[d]
        vals = rec["values"]
        n = len(vals)
        if rec["rows"] < MIN_RELEASE_ROWS:
            raise SystemExit(f"release {d}: only {rec['rows']} rows")
        if rec["dropped"] > rec["rows"] * MAX_DROP_FRACTION:
            raise SystemExit(f"release {d}: dropped {rec['dropped']} of {rec['rows']} rows")
        sorted_frac = rec["desc_sorted"] / max(1, rec["desc_pairs"])
        if sorted_frac < MIN_DESC_SORTED_FRACTION:
            raise SystemExit(f"release {d}: NDC-description order fraction {sorted_frac:.4f} < {MIN_DESC_SORTED_FRACTION}")
        if sys.byteorder != "little":
            vals = array.array("d", vals)
            vals.byteswap()
        payload = vals.tobytes()
        name = f"nadac_as_of_{d}.bin"
        out = series_dir / name
        out.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(digest.encode())
        vmin, vmax = stored_minmax(rec["values"])
        distinct = len(set(rec["values"]))
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "as_of_date": d,
            "source_year_file": rec["year"],
            "source_rows": rec["rows"],
            "dropped_rows": rec["dropped"],
            "ndc_description_sorted_fraction": round(sorted_frac, 6),
            "distinct_values": distinct,
            "min": vmin,
            "max": vmax,
            "sha256": digest,
        })
        total_bytes += len(payload)
        total_values += n
        total_dropped += rec["dropped"]

    with open(index_path, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "files": file_stats,
        "release_count_total": len(releases),
        "releases_per_year": {str(y): sum(1 for r in releases.values() if r["year"] == y) for y in YEARS},
        "selected_releases": [chosen[k] for k in expected_months()],
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "total_dropped_rows": total_dropped,
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(f"build samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"dropped_rows={total_dropped} releases_seen={len(releases)} aggregate_sha256={agg.hexdigest()}")


# --------------------------------------------------------------------------- verify


def rederive(downloads: Path) -> dict[str, tuple[bytes, int, int]]:
    """Independent second pass: returns as_of_date -> (payload, rows, dropped) for the selected releases."""
    first_in_month: dict[tuple[int, int], str] = {}
    raw: dict[str, list] = {}
    for year in YEARS:
        path = csv_path(downloads, year)
        with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            rd = csv.DictReader(fh)
            fmap = {norm_header(k): k for k in rd.fieldnames or []}
            kp, ka = fmap["nadac_per_unit"], fmap["as_of_date"]
            for row in rd:
                d = parse_date(row[ka])
                if int(d[:4]) != year:
                    raise SystemExit(f"verify: {d} in {year} file")
                bucket = raw.get(d)
                if bucket is None:
                    bucket = [array.array("d"), 0, 0, year]
                    raw[d] = bucket
                elif bucket[3] != year:
                    raise SystemExit(f"verify: {d} in two annual files")
                bucket[1] += 1
                v = parse_price(row[kp] or "")
                if v is None:
                    bucket[2] += 1
                else:
                    bucket[0].append(v)
    for d in raw:
        key = (int(d[:4]), int(d[5:7]))
        if key not in first_in_month or d < first_in_month[key]:
            first_in_month[key] = d
    out = {}
    for key in expected_months():
        if key not in first_in_month:
            raise SystemExit(f"verify: no release in {key}")
        d = first_in_month[key]
        vals, rows, dropped, _ = raw[d]
        if sys.byteorder != "little":
            vals.byteswap()
        out[d] = (vals.tobytes(), rows, dropped)
    return out


def cmd_verify(args: argparse.Namespace) -> None:
    import struct

    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected = rederive(downloads)
    if len(rows) != len(expected) or len(rows) != len(expected_months()):
        raise SystemExit(f"verify: index has {len(rows)} rows, expected {len(expected)}")
    on_disk = sorted((data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if len(on_disk) != len(rows):
        raise SystemExit(f"verify: {len(on_disk)} sample files on disk vs {len(rows)} index rows")
    seen = set()
    total_bytes = 0
    total_values = 0
    global_distinct: set[float] = set()
    for r in rows:
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                        ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                        ("float_format", "ieee754")):
            if r.get(k) != want:
                raise SystemExit(f"verify: {r.get('sample_path')}: {k}={r.get(k)!r} != {want!r}")
        d = r["as_of_date"]
        if d in seen or d not in expected:
            raise SystemExit(f"verify: unexpected or duplicate release {d}")
        seen.add(d)
        payload, src_rows, dropped = expected[d]
        path = data_root / r["sample_path"]
        data = path.read_bytes()
        if data != payload:
            raise SystemExit(f"verify: {path} differs from independent re-derivation")
        if len(data) != r["sample_size_bytes"] or len(data) != 8 * r["value_count"]:
            raise SystemExit(f"verify: {path} size mismatch")
        if r["source_rows"] != src_rows or r["dropped_rows"] != dropped:
            raise SystemExit(f"verify: {path} row/drop counts mismatch")
        if dropped > src_rows * MAX_DROP_FRACTION or src_rows < MIN_RELEASE_ROWS:
            raise SystemExit(f"verify: {path} violates drop/row policy")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            raise SystemExit(f"verify: {path} sha256 mismatch")
        vals = struct.unpack(f"<{len(data) // 8}d", data)
        if not all(math.isfinite(v) and v >= 0.0 for v in vals):
            raise SystemExit(f"verify: {path} has non-finite or negative values")
        distinct = set(vals)
        if len(distinct) < MIN_DISTINCT_VALUES:
            raise SystemExit(f"verify: {path} degenerate ({len(distinct)} distinct values)")
        if min(vals) != r["min"] or max(vals) != r["max"]:
            raise SystemExit(f"verify: {path} min/max mismatch")
        if max(vals) / max(min(v for v in vals if v > 0), 1e-12) < 1e4:
            raise SystemExit(f"verify: {path} implausibly narrow dynamic range")
        global_distinct |= distinct
        total_bytes += len(data)
        total_values += len(vals)
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("verify: manifest series missing")
    s = series[0]
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_bytes:
        raise SystemExit(f"verify: manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                         f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"distinct_values_all={len(global_distinct)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-download")
    v.add_argument("--csv", required=True)
    v.add_argument("--year", required=True)
    v.add_argument("--min-rows", type=int, default=1000000)
    v.add_argument("--min-dates", type=int, default=48)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"validate-download": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
