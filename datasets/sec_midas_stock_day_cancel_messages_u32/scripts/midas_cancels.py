#!/usr/bin/env python3
"""SEC MIDAS 'Metrics by Individual Security' -> per-quarter uint32 Cancels samples.

Pure standard library. Subcommands:
  validate-zip  check one downloaded quarterly zip (structure, CRC, header, dates)
  build         emit one little-endian uint32 sample per quarter file + index
  verify        independently re-derive every sample and check index/manifest

The Cancels column is located by header name in every file. One sample is the
Cancels column of one quarterly release CSV in native file row order.
"""
from __future__ import annotations

import argparse
import array
import csv
import decimal
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "sec_midas_stock_day_cancel_messages_u32"
SERIES_ID = "sec_midas_cancels_u32"
U32_MAX = 2**32 - 1
FIELD = "Cancels"
EXPECTED_HEADER = [
    "Date", "Security", "Ticker", "McapRank", "TurnRank", "VolatilityRank", "PriceRank",
    "LitVol('000)", "OrderVol('000)", "Hidden", "TradesForHidden", "HiddenVol('000)",
    "TradeVolForHidden('000)", "Cancels", "LitTrades", "OddLots", "TradesForOddLots",
    "OddLotVol('000)", "TradeVolForOddLots('000)",
]
# Missing-value policy (shared by build and verify): a Cancels cell that is empty
# or one of these tokens (case-insensitive, after stripping blanks) is a missing
# observation. The row is dropped from the sample and counted per quarter; a
# quarter with more than MAX_MISSING_FRACTION missing cells is fatal.
MISSING_TOKENS = {"", "NA", "NAN", "N/A", "NULL", "NONE"}
# A count cannot be negative. The exact token '-1' (seen twice in 59 quarters:
# 2012 Q3 TRIO 20120906, 2012 Q4 EAGL 20121129) is an invalid-value sentinel.
# It falls under the same policy (row dropped, never zero-filled) but is counted
# separately as invalid_sentinel_rows. Any other negative value is fatal.
INVALID_SENTINEL_TOKENS = {"-1"}
MAX_MISSING_FRACTION = 0.01
# Integral decimal: digits, optionally followed by '.' and zeros ('151289.0').
INT_RE = re.compile(r"^[0-9]+(?:\.0*)?$")
README_RE = re.compile(r"^README[0-9]*(?:_q)?\.txt$", re.IGNORECASE)
QUARTER_MONTHS = {1: (1, 2, 3), 2: (4, 5, 6), 3: (7, 8, 9), 4: (10, 11, 12)}
FIRST_QUARTER = (2012, 1)
LAST_QUARTER = (2026, 3)


class Fatal(Exception):
    pass


def fatal(msg: str) -> None:
    raise Fatal(msg)


# ---------------------------------------------------------------- resources

def load_resources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["year", "quarter", "url", "size_bytes", "csv_member", "last_modified", "sha256"]
    if header != want:
        fatal(f"resources.tsv header {header} != {want}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != len(want):
            fatal(f"bad resources.tsv line: {line!r}")
        rec = dict(zip(want, parts))
        rec["year"] = int(rec["year"])
        rec["quarter"] = int(rec["quarter"])
        rec["size_bytes"] = int(rec["size_bytes"])
        rec["zip_name"] = rec["url"].rsplit("/", 1)[1]
        member = rec["csv_member"].split("!")[-1]
        if member != f"q{rec['quarter']}_{rec['year']}_all.csv":
            fatal(f"csv member {member} does not match {rec['year']} Q{rec['quarter']}")
        rows.append(rec)
    keys = [(r["year"], r["quarter"]) for r in rows]
    if len(set(keys)) != len(keys):
        fatal("duplicate (year, quarter) in resources.tsv")
    expected = []
    y, q = FIRST_QUARTER
    while (y, q) <= LAST_QUARTER:
        expected.append((y, q))
        y, q = (y, q + 1) if q < 4 else (y + 1, 1)
    if sorted(keys) != expected:
        fatal(f"resources.tsv quarters are not exactly {FIRST_QUARTER}..{LAST_QUARTER}")
    rows.sort(key=lambda r: (r["year"], r["quarter"]))
    return rows


def sample_name(rec: dict) -> str:
    return f"{rec['year']}_q{rec['quarter']}.bin"


# ---------------------------------------------------------------- zip access

def _check_members(names: list[str], csv_name: str, where: str) -> None:
    files = [n for n in names if not n.endswith("/")]
    csvs = [n for n in files if n.lower().endswith(".csv")]
    if csvs != [csv_name]:
        fatal(f"{where}: expected exactly one CSV member {csv_name!r}, found {csvs}")
    others = [n for n in files if n != csv_name]
    for n in others:
        if not README_RE.match(n.rsplit("/", 1)[-1]):
            fatal(f"{where}: unexpected member {n!r}")


def open_csv_zip(zip_path: Path, member_spec: str) -> tuple[zipfile.ZipFile, str]:
    """Return (zipfile holding the CSV, CSV member name). README members are excluded."""
    parts = member_spec.split("!")
    outer = zipfile.ZipFile(zip_path)
    if len(parts) == 1:
        _check_members(outer.namelist(), parts[0], zip_path.name)
        return outer, parts[0]
    if len(parts) != 2:
        fatal(f"unsupported member spec {member_spec!r}")
    files = [n for n in outer.namelist() if not n.endswith("/")]
    if files != [parts[0]]:
        fatal(f"{zip_path.name}: expected single nested zip {parts[0]!r}, found {files}")
    inner_bytes = outer.read(parts[0])  # CRC-checked by zipfile
    outer.close()
    inner = zipfile.ZipFile(io.BytesIO(inner_bytes))
    _check_members(inner.namelist(), parts[1], f"{zip_path.name}!{parts[0]}")
    return inner, parts[1]


DATE_RE = re.compile(r"^([0-9]{8})(\.0*)?$")


def check_date(token: str, rec: dict, where: str) -> int:
    # From 2016 Q1 the files are written as floats ('20160104.0'); an all-zero
    # fractional part is accepted, anything else is fatal.
    m = DATE_RE.match(token)
    if not m:
        fatal(f"{where}: bad Date {token!r}")
    token = m.group(1)
    y, m = int(token[:4]), int(token[4:6])
    d = int(token[6:8])
    if y != rec["year"] or m not in QUARTER_MONTHS[rec["quarter"]] or not 1 <= d <= 31:
        fatal(f"{where}: Date {token} outside {rec['year']} Q{rec['quarter']}")
    return int(token)


# ---------------------------------------------------------------- build parse

def parse_quarter_build(zip_path: Path, rec: dict) -> tuple[array.array, dict]:
    zf, member = open_csv_zip(zip_path, rec["csv_member"])
    values = array.array("I")
    if values.itemsize != 4:
        fatal("array('I') is not 4 bytes on this platform")
    stats = {"missing_cancels_rows": 0, "invalid_sentinel_rows": 0, "blank_lines": 0,
             "source_rows": 0, "date_decreases": 0, "missing_tokens": {}}
    dates: set[int] = set()
    prev_date = 0
    with zf.open(member) as raw:
        text = io.TextIOWrapper(raw, encoding="utf-8", errors="strict", newline="")
        reader = csv.reader(text)
        header = [h.strip() for h in next(reader)]
        if header.count(FIELD) != 1:
            fatal(f"{zip_path.name}: header lacks a unique {FIELD!r} column: {header}")
        if header.count("Date") != 1:
            fatal(f"{zip_path.name}: header lacks a unique Date column")
        ci, di, ncol = header.index(FIELD), header.index("Date"), len(header)
        stats["header_matches_reference"] = header == EXPECTED_HEADER
        for row in reader:
            where = f"{zip_path.name}:{reader.line_num}"
            if not row:
                stats["blank_lines"] += 1
                continue
            if len(row) != ncol:
                fatal(f"{where}: {len(row)} fields, header has {ncol}")
            stats["source_rows"] += 1
            date = check_date(row[di].strip(), rec, where)
            if date < prev_date:
                stats["date_decreases"] += 1
            prev_date = date
            dates.add(date)
            tok = row[ci].strip()
            if tok.upper() in MISSING_TOKENS:
                stats["missing_cancels_rows"] += 1
                stats["missing_tokens"][tok] = stats["missing_tokens"].get(tok, 0) + 1
                continue
            if tok in INVALID_SENTINEL_TOKENS:
                stats["invalid_sentinel_rows"] += 1
                continue
            if not INT_RE.match(tok):
                fatal(f"{where}: non-integral or malformed {FIELD} value {tok!r}")
            v = int(tok.split(".", 1)[0])
            if v > U32_MAX:
                fatal(f"{where}: {FIELD} value {v} exceeds uint32")
            values.append(v)
    zf.close()
    if stats["source_rows"] == 0:
        fatal(f"{zip_path.name}: no data rows")
    dropped = stats["missing_cancels_rows"] + stats["invalid_sentinel_rows"]
    if dropped > MAX_MISSING_FRACTION * stats["source_rows"]:
        fatal(f"{zip_path.name}: {dropped} missing/invalid {FIELD} cells "
              f"exceed {MAX_MISSING_FRACTION:.0%} of {stats['source_rows']} rows")
    stats["distinct_dates"] = len(dates)
    stats["first_date"] = min(dates)
    stats["last_date"] = max(dates)
    stats["csv_member"] = member
    return values, stats


def summarize(values) -> dict:
    vs = sorted(values)
    n = len(vs)
    above16 = sum(1 for v in vs if v > 0xFFFF)
    distinct = 1 + sum(1 for a, b in zip(vs, vs[1:]) if a != b) if n else 0
    return {
        "min": vs[0], "max": vs[-1], "median": vs[n // 2],
        "p99": vs[min(n - 1, (99 * n) // 100)], "distinct_values": distinct,
        "fraction_above_u16": round(above16 / n, 6),
    }


def check_not_degenerate(name: str, values, summ: dict) -> None:
    if len(values) < 1000:
        fatal(f"{name}: only {len(values)} values (< 1000)")
    if summ["min"] == summ["max"]:
        fatal(f"{name}: constant sample")
    if summ["distinct_values"] < 100:
        fatal(f"{name}: only {summ['distinct_values']} distinct values")


def to_le_bytes(values: array.array) -> bytes:
    out = array.array("I", values)
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


# ---------------------------------------------------------------- subcommands

def cmd_validate_zip(args) -> None:
    recs = {r["zip_name"]: r for r in load_resources(Path(args.resources))}
    zp = Path(args.zip)
    rec = recs.get(args.name or zp.name)
    if rec is None:
        fatal(f"{zp.name} not in resources.tsv")
    if zp.stat().st_size != rec["size_bytes"]:
        fatal(f"{zp.name}: size {zp.stat().st_size} != pinned {rec['size_bytes']}")
    zf, member = open_csv_zip(zp, rec["csv_member"])
    rows = 0
    with zf.open(member) as raw:  # full read => CRC-32 check by zipfile
        text = io.TextIOWrapper(raw, encoding="utf-8", errors="strict", newline="")
        reader = csv.reader(text)
        header = [h.strip() for h in next(reader)]
        if header.count(FIELD) != 1 or "Date" not in header:
            fatal(f"{zp.name}: header lacks {FIELD}/Date: {header}")
        di = header.index("Date")
        first = None
        for row in reader:
            if not row:
                continue
            rows += 1
            if first is None:
                first = check_date(row[di].strip(), rec, zp.name)
    zf.close()
    if rows < 100000:
        fatal(f"{zp.name}: only {rows} rows")
    print(f"zip_ok name={zp.name} quarter={rec['year']}Q{rec['quarter']} member={member} "
          f"rows={rows} first_date={first}")


def cmd_build(args) -> None:
    recs = load_resources(Path(args.resources))
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "missing": 0, "invalid_sentinel": 0,
              "source_rows": 0, "above_u16": 0}
    for rec in recs:
        zp = dl / rec["zip_name"]
        if not zp.is_file():
            fatal(f"missing download {zp}")
        values, st = parse_quarter_build(zp, rec)
        summ = summarize(values)
        check_not_degenerate(rec["zip_name"], values, summ)
        payload = to_le_bytes(values)
        path = out_dir / sample_name(rec)
        path.write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "year": rec["year"],
            "quarter": rec["quarter"],
            "source_url": rec["url"],
            "source_zip": rec["zip_name"],
            "source_member": rec["csv_member"],
            "source_field": FIELD,
            "source_rows": st["source_rows"],
            "missing_cancels_rows": st["missing_cancels_rows"],
            "invalid_sentinel_rows": st["invalid_sentinel_rows"],
            "missing_tokens": st["missing_tokens"],
            "blank_lines": st["blank_lines"],
            "first_date": st["first_date"],
            "last_date": st["last_date"],
            "distinct_dates": st["distinct_dates"],
            "date_decreases": st["date_decreases"],
            "header_matches_reference": st["header_matches_reference"],
            **summ,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(row)
        totals["samples"] += 1
        totals["values"] += len(values)
        totals["bytes"] += len(payload)
        totals["missing"] += st["missing_cancels_rows"]
        totals["invalid_sentinel"] += st["invalid_sentinel_rows"]
        totals["source_rows"] += st["source_rows"]
        totals["above_u16"] += round(summ["fraction_above_u16"] * len(values))
        print(f"sample {sample_name(rec)} values={len(values)} rows={st['source_rows']} "
              f"missing={st['missing_cancels_rows']} invalid={st['invalid_sentinel_rows']} dates={st['first_date']}..{st['last_date']} "
              f"({st['distinct_dates']}) min={summ['min']} median={summ['median']} max={summ['max']} "
              f">u16={summ['fraction_above_u16']}", flush=True)
    idx = Path(args.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    agg = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode()).hexdigest()
    stats_path.write_text(json.dumps({**totals, "aggregate_sha256": agg}, indent=2) + "\n")
    print(f"build_totals samples={totals['samples']} values={totals['values']} bytes={totals['bytes']} "
          f"missing_dropped={totals['missing']} invalid_dropped={totals['invalid_sentinel']} aggregate_sha256={agg}")


# ---------------------------------------------------------------- verify (independent path)

def parse_quarter_verify(zip_path: Path, rec: dict) -> tuple[bytes, int, int, int]:
    """Second parser: whole-member decode, manual line split, Decimal integrality check."""
    zf, member = open_csv_zip(zip_path, rec["csv_member"])
    text = zf.read(member).decode("utf-8")
    zf.close()
    lines = text.splitlines()
    header = [h.strip() for h in next(csv.reader([lines[0]]))]
    if FIELD not in header:
        fatal(f"verify {zip_path.name}: no {FIELD} header")
    ci, di, ncol = header.index(FIELD), header.index("Date"), len(header)
    out = array.array("I")
    missing = invalid = rows = 0
    for ln, line in enumerate(lines[1:], start=2):
        if line == "":
            continue
        cells = next(csv.reader([line])) if '"' in line else line.split(",")
        if len(cells) != ncol:
            fatal(f"verify {zip_path.name}:{ln}: field count {len(cells)}")
        rows += 1
        check_date(cells[di].strip(), rec, f"verify {zip_path.name}:{ln}")
        tok = cells[ci].strip()
        if tok.upper() in MISSING_TOKENS:
            missing += 1
            continue
        if tok == "-1":
            invalid += 1
            continue
        if any(c not in "0123456789." for c in tok):
            fatal(f"verify {zip_path.name}:{ln}: malformed {tok!r}")
        try:
            d = decimal.Decimal(tok)
        except decimal.InvalidOperation:
            fatal(f"verify {zip_path.name}:{ln}: malformed {tok!r}")
        if d != d.to_integral_value() or d < 0 or d > U32_MAX:
            fatal(f"verify {zip_path.name}:{ln}: {tok!r} not an integral uint32")
        out.append(int(d))
    if missing + invalid > MAX_MISSING_FRACTION * rows:
        fatal(f"verify {zip_path.name}: missing fraction too high")
    if len(out) + missing + invalid != rows:
        fatal(f"verify {zip_path.name}: value/row accounting mismatch")
    return to_le_bytes(out), rows, missing, invalid


def cmd_verify(args) -> None:
    recs = load_resources(Path(args.resources))
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(recs):
        fatal(f"index has {len(rows)} rows, expected {len(recs)}")
    sample_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(sample_name(r) for r in recs):
        fatal("sample files on disk do not match the pinned quarters")
    total_bytes = total_values = 0
    hashes = []
    global_min, global_max, above16 = U32_MAX, 0, 0
    for rec, row in zip(recs, rows):
        name = sample_name(rec)
        path = data_root / row["sample_path"]
        if path != sample_dir / name:
            fatal(f"index order/path mismatch at {name}: {row['sample_path']}")
        for k, v in {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                     "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                     "year": rec["year"], "quarter": rec["quarter"], "source_url": rec["url"]}.items():
            if row.get(k) != v:
                fatal(f"{name}: index {k}={row.get(k)!r} expected {v!r}")
        raw = path.read_bytes()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 4 * row["value_count"]:
            fatal(f"{name}: size mismatch")
        expect, src_rows, missing, invalid = parse_quarter_verify(dl / rec["zip_name"], rec)
        if raw != expect:
            fatal(f"{name}: sample bytes differ from independent re-derivation")
        if (src_rows != row["source_rows"] or missing != row["missing_cancels_rows"]
                or invalid != row["invalid_sentinel_rows"]):
            fatal(f"{name}: row/missing/invalid counts differ (verify {src_rows}/{missing}/{invalid})")
        vals = array.array("I")
        vals.frombytes(raw)
        if sys.byteorder == "big":
            vals.byteswap()
        summ = summarize(vals)
        for k in ("min", "max", "median", "distinct_values"):
            if summ[k] != row[k]:
                fatal(f"{name}: index {k} {row[k]} != recomputed {summ[k]}")
        check_not_degenerate(name, vals, summ)
        sha = hashlib.sha256(raw).hexdigest()
        if sha != row["sha256"]:
            fatal(f"{name}: sha256 mismatch")
        hashes.append(sha)
        total_bytes += len(raw)
        total_values += len(vals)
        global_min = min(global_min, summ["min"])
        global_max = max(global_max, summ["max"])
        above16 += sum(1 for v in vals if v > 0xFFFF)
        print(f"verified {name} values={len(vals)} missing={missing} invalid={invalid} min={summ['min']} max={summ['max']}", flush=True)
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fatal("manifest lacks the primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fatal(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
              f"!= realized {len(rows)}/{total_bytes}")
    if global_max <= 0xFFFF:
        fatal("all values fit in 16 bits: hollow uint32 series")
    agg = hashlib.sha256("".join(hashes).encode()).hexdigest()
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"min={global_min} max={global_max} fraction_above_u16={above16 / total_values:.4f} "
          f"aggregate_sha256={agg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-zip")
    v.add_argument("--resources", required=True)
    v.add_argument("--zip", required=True)
    v.add_argument("--name")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"validate-zip": cmd_validate_zip, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
