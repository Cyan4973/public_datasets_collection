#!/usr/bin/env python3
"""NZ EMI Metered_data/Reactive_power monthly CSV -> int32 kVArh samples.

Subcommands
  discover  parse an Azure container listing into sources.tsv rows
  validate  check one downloaded monthly CSV (size, Content-MD5, schema, values)
  build     emit one little-endian int32 sample per monthly CSV + samples.jsonl
  selftest  run the parser on small synthetic CSVs (both upstream layouts)

Pure standard library. Network I/O is done by curl in download.sh only.
"""
from __future__ import annotations

import argparse
import array
import base64
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path

DATASET_ID = "nz_emi_metered_reactive_power_net_kvarh_i32"
SERIES_ID = "reactive_power_net_kvarh_i32"
EXPECTED_HEADER = [
    "poc", "nwk_code", "generation_type", "trader", "unit_measure",
    "flow_direction", "status", "trading_date",
] + [f"tp{i}" for i in range(1, 51)]
N_COLS = len(EXPECTED_HEADER)  # 58
ALLOWED_STATUS = {"F", "I"}
CELL_RE = re.compile(r"^(-?[0-9]+)(\.[0-9]+)?$")
INT32_MIN, INT32_MAX = -(2**31), 2**31 - 1
INT16_ABS = 32767


class EmiError(Exception):
    pass


# --------------------------------------------------------------------------
# NZ daylight-saving rule (in force since 2008): DST starts on the last Sunday
# of September (23-hour trading day, 46 half-hour periods) and ends on the
# first Sunday of April (25-hour trading day, 50 periods). verify.sh checks the
# same thing independently through zoneinfo Pacific/Auckland.
# --------------------------------------------------------------------------
def expected_periods(day: dt.date) -> int:
    if day < dt.date(2008, 1, 1):
        raise EmiError(f"trading date {day} predates the 2008 NZ DST rule")
    if day.month == 9 and day.weekday() == 6 and day.day + 7 > 30:
        return 46
    if day.month == 4 and day.weekday() == 6 and day.day <= 7:
        return 50
    return 48


def parse_date(text: str) -> dt.date:
    # Pre-2020 files: DD/MM/YYYY. Files from 2020 (re-published 2023): YYYY-MM-DD.
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", text)
    if m:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise EmiError(f"unrecognised Trading_Date {text!r}")


def parse_cell(text: str) -> int:
    m = CELL_RE.match(text)
    if not m:
        raise EmiError(f"non-numeric TP cell {text!r}")
    frac = m.group(2)
    if frac is not None and frac.strip(".0") != "":
        raise EmiError(f"TP cell with non-zero fractional part {text!r}")
    v = int(m.group(1))
    if not (INT32_MIN <= v <= INT32_MAX):
        raise EmiError(f"TP value outside int32 {text!r}")
    return v


def parse_month(raw: bytes, year_month: str):
    """Return (array('i') values in published order, stats dict)."""
    text = raw.decode("utf-8")  # strict; any non-UTF-8 byte fails
    year, month = int(year_month[:4]), int(year_month[4:])
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise EmiError("empty file")
    if [h.strip().lower() for h in header] != EXPECTED_HEADER:
        raise EmiError(f"unexpected header {header[:10]}...")
    values = array.array("i")
    status = collections.Counter()
    periods = collections.Counter()
    dates = set()
    rows = 0
    for lineno, row in enumerate(reader, start=2):
        if not row:
            raise EmiError(f"line {lineno}: blank line")
        if len(row) != N_COLS:
            raise EmiError(f"line {lineno}: {len(row)} columns, expected {N_COLS}")
        if row[4] != "kVArh":
            raise EmiError(f"line {lineno}: Unit_Measure {row[4]!r} != 'kVArh'")
        if row[5] != "N":
            raise EmiError(f"line {lineno}: Flow_Direction {row[5]!r} != 'N'")
        if row[6] not in ALLOWED_STATUS:
            raise EmiError(f"line {lineno}: unexpected Status {row[6]!r}")
        if not row[0]:
            raise EmiError(f"line {lineno}: blank POC")
        day = parse_date(row[7])
        if (day.year, day.month) != (year, month):
            raise EmiError(f"line {lineno}: Trading_Date {row[7]} outside {year_month}")
        n = expected_periods(day)
        tps = row[8:]
        for i in range(n):
            if tps[i] == "":
                raise EmiError(f"line {lineno}: blank TP{i + 1} on a {n}-period day {day}")
            values.append(parse_cell(tps[i]))
        for i in range(n, 50):
            if tps[i] != "":
                raise EmiError(f"line {lineno}: TP{i + 1}={tps[i]!r} beyond the {n} periods of {day}")
        status[row[6]] += 1
        periods[n] += 1
        dates.add(day)
        rows += 1
    if rows == 0:
        raise EmiError("no data rows")
    vmin, vmax = min(values), max(values)
    n_big = sum(1 for v in values if v > INT16_ABS or v < -INT16_ABS)
    n_neg = sum(1 for v in values if v < 0)
    n_zero = values.count(0)
    stats = {
        "row_count": rows,
        "trading_dates": len(dates),
        "status_rows": dict(sorted(status.items())),
        "rows_by_period_count": {str(k): v for k, v in sorted(periods.items())},
        "value_count": len(values),
        "min": vmin,
        "max": vmax,
        "max_abs": max(abs(vmin), abs(vmax)),
        "count_abs_gt_32767": n_big,
        "share_abs_gt_32767": round(n_big / len(values), 6),
        "negative_share": round(n_neg / len(values), 6),
        "zero_share": round(n_zero / len(values), 6),
    }
    return values, stats


def to_le_bytes(values: array.array) -> bytes:
    if values.itemsize != 4:
        raise EmiError("platform int is not 32-bit")
    out = array.array("i", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def read_sources(path: Path):
    rows = []
    with path.open(newline="") as f:
        for rec in csv.DictReader(f, delimiter="\t"):
            rows.append(rec)
    return rows


def check_identity(path: Path, size: int, content_md5_b64: str) -> str:
    data = path.read_bytes()
    if len(data) != size:
        raise EmiError(f"{path.name}: size {len(data)} != pinned {size}")
    if content_md5_b64:
        want = base64.b64decode(content_md5_b64).hex()
        got = hashlib.md5(data).hexdigest()
        if got != want:
            raise EmiError(f"{path.name}: md5 {got} != pinned Content-MD5 {want}")
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
def cmd_discover(args) -> int:
    xml = Path(args.listing).read_text(encoding="utf-8-sig")
    blobs = re.findall(r"<Blob>(.*?)</Blob>", xml, re.S)

    def tag(b, t):
        m = re.search(rf"<{t}>([^<]*)</{t}>", b)
        return m.group(1) if m else ""

    out = [["year_month", "filename", "size_bytes", "content_md5_b64", "etag", "last_modified", "url"]]
    for b in blobs:
        name = tag(b, "Name")
        m = re.fullmatch(r".*/(\d{6})_Reactive_power\.csv", name)
        if not m:
            continue
        ym = m.group(1)
        if not (args.first_month <= ym <= args.last_month):
            continue
        out.append([ym, f"{ym}_Reactive_power.csv", tag(b, "Content-Length"), tag(b, "Content-MD5"),
                    tag(b, "Etag"), tag(b, "Last-Modified"), tag(b, "Url")])
    for r in out:
        print("\t".join(r))
    return 0


def cmd_validate(args) -> int:
    path = Path(args.file)
    sha = check_identity(path, args.size, args.content_md5 or "")
    _, stats = parse_month(path.read_bytes(), args.month)
    print(json.dumps({"file": path.name, "sha256": sha, **stats}, sort_keys=True))
    return 0


def cmd_build(args) -> int:
    root = Path(args.repo_root)
    data = root / args.data_dir
    sources = read_sources(Path(args.sources))
    dl = data / "downloads" / DATASET_ID / "csv"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt_dir = data / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    total_values = total_bytes = 0
    for src in sources:
        ym = src["year_month"]
        path = dl / src["filename"]
        source_sha = check_identity(path, int(src["size_bytes"]), src["content_md5_b64"])
        try:
            values, stats = parse_month(path.read_bytes(), ym)
        except EmiError as e:
            raise EmiError(f"{src['filename']}: {e}")
        blob = to_le_bytes(values)
        sample = out_dir / f"{ym}.bin"
        sample.write_bytes(blob)
        rel = sample.relative_to(data).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(values),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "year_month": ym,
            "source_file": src["filename"],
            "source_sha256": source_sha,
            **{k: v for k, v in stats.items() if k != "value_count"},
        }
        index_rows.append(row)
        total_values += len(values)
        total_bytes += len(blob)
        print(f"{ym} rows={stats['row_count']} values={len(values)} min={stats['min']} "
              f"max={stats['max']} gt_i16={stats['count_abs_gt_32767']} "
              f"({100 * stats['share_abs_gt_32767']:.3f}%) periods={stats['rows_by_period_count']}")
    with (idx_dir / "samples.jsonl").open("w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    shares = sorted(r["share_abs_gt_32767"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "first_month": index_rows[0]["year_month"],
        "last_month": index_rows[-1]["year_month"],
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "global_count_abs_gt_32767": sum(r["count_abs_gt_32767"] for r in index_rows),
        "per_sample_share_abs_gt_32767_min": shares[0],
        "per_sample_share_abs_gt_32767_median": shares[len(shares) // 2],
        "per_sample_share_abs_gt_32767_max": shares[-1],
        "months_fully_inside_int16": [r["year_month"] for r in index_rows if r["count_abs_gt_32767"] == 0],
        "status_rows": dict(sum((collections.Counter(r["status_rows"]) for r in index_rows), collections.Counter())),
        "rows_by_period_count": dict(sum((collections.Counter(r["rows_by_period_count"]) for r in index_rows), collections.Counter())),
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
def cmd_selftest(args) -> int:
    hdr_old = "POC,NWK_Code,GENERATION_TYPE,TRADER,UNIT_MEASURE,FLOW_DIRECTION,STATUS,TRADING_DATE," + \
        ",".join(f"TP{i}" for i in range(1, 51))
    hdr_new = "POC,Nwk_Code,Generation_Type,Trader,Unit_Measure,Flow_Direction,Status,Trading_Date," + \
        ",".join(f"TP{i}" for i in range(1, 51))

    def row(date, vals, fmt="{}", unit="kVArh", flow="N", status="F"):
        cells = [fmt.format(v) for v in vals] + [""] * (50 - len(vals))
        return ",".join(["ABC0111", "NWK1", "GN", "TRDR", unit, flow, status, date] + cells)

    v48 = list(range(-24, 24))
    v48[5] = 112268
    v48[6] = -2147483648
    # old layout, CRLF, DST-start day (2012-09-30 is last Sunday of September, 46 periods)
    old = "\r\n".join([hdr_old, row("29/09/2012", v48), row("30/09/2012", v48[:46], status="I")]) + "\r\n"
    vals, st = parse_month(old.encode(), "201209")
    assert list(vals) == v48 + v48[:46], "old layout values"
    assert st["rows_by_period_count"] == {"46": 1, "48": 1}, st
    assert st["status_rows"] == {"F": 1, "I": 1}
    # new layout, '.0000' cells, DST-end day (2024-04-07 first Sunday of April, 50 periods)
    v50 = list(range(-25, 25))
    new = "\n".join([hdr_new, row("2024-04-07", v50, fmt="{}.0000"), row("2024-04-08", v48[:48], fmt="{}.0000")]) + "\n"
    vals, st = parse_month(new.encode(), "202404")
    assert list(vals) == v50 + v48[:48]
    b = to_le_bytes(vals)
    assert b[:4] == (-25).to_bytes(4, "little", signed=True)
    assert b[4 * 55:4 * 56] == (112268).to_bytes(4, "little", signed=True)
    # failure cases
    bad = [
        (row("2024-04-08", v48, fmt="{}.5000"), "fractional"),
        (row("2024-04-08", v48, unit="kWh"), "Unit_Measure"),
        (row("2024-04-08", v48, flow="X"), "Flow_Direction"),
        (row("2024-04-08", v48[:47]), "blank TP48"),
        (row("2024-04-07", v48), "blank TP49"),
        (row("2024-04-08", v48 + [1]), "beyond"),
        (row("2024-05-01", v48), "outside"),
        (row("2024-04-08", v48, status="Z"), "Status"),
    ]
    for line, why in bad:
        try:
            parse_month((hdr_new + "\n" + line + "\n").encode(), "202404")
        except EmiError as e:
            assert why.split()[0] in str(e) or why in str(e), (why, str(e))
        else:
            raise AssertionError(f"accepted bad input: {why}")
    try:
        parse_month(("A,B\n" + row("2024-04-08", v48)).encode(), "202404")
    except EmiError:
        pass
    else:
        raise AssertionError("accepted bad header")
    # DST rule spot checks against known NZ transitions
    for d, n in [("2012-09-30", 46), ("2013-04-07", 50), ("2013-09-29", 46), ("2021-04-04", 50),
                 ("2021-09-26", 46), ("2024-04-07", 50), ("2024-09-29", 46), ("2026-04-05", 50),
                 ("2026-09-27", 46), ("2024-04-14", 48), ("2024-09-22", 48)]:
        assert expected_periods(dt.date.fromisoformat(d)) == n, d
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing", required=True)
    p.add_argument("--first-month", required=True)
    p.add_argument("--last-month", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--month", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--content-md5", default="")
    p = sub.add_parser("build")
    p.add_argument("--repo-root", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        return {"discover": cmd_discover, "validate": cmd_validate,
                "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except EmiError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
