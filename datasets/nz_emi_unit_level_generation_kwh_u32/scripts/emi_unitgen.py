#!/usr/bin/env python3
"""NZ EMI Metered_data/Unit_level_generation_IR monthly CSV -> uint32 kWh samples.

Subcommands
  discover  parse an Azure container listing into sources.tsv rows
  validate  check one downloaded monthly CSV (size, Content-MD5, schema, values)
  build     emit one little-endian uint32 sample per monthly CSV + samples.jsonl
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
import re
import sys
from pathlib import Path

DATASET_ID = "nz_emi_unit_level_generation_kwh_u32"
SERIES_ID = "unit_generation_kwh_u32"
FIRST_MONTH, LAST_MONTH = "200001", "202609"
# Months excluded as whole records: Genesis units (HLY/RPO/TKB/TKU) were published
# with 2-decimal kWh in these two files (~13% of cells non-integral, e.g.
# 191347.9300), which uint32 cannot hold losslessly. They are neither downloaded
# nor emitted; rounding would fabricate values.
EXCLUDED_MONTHS = frozenset({"201609", "201711"})
EXPECTED_HEADER = [
    "poc", "unit_code", "participant_code", "gen_measure", "flow_direction",
    "gen_type", "trading_date",
] + [f"tp{i}" for i in range(1, 51)]
N_COLS = len(EXPECTED_HEADER)  # 57
N_META = 7
KEEP_STATUS = "F"  # Gen_Type column: only F rows are emitted
DROP_STATUS = {"I"}  # I rows (seen for whole participants in some months) are dropped and counted
KEEP_FLOW = "I"  # Flow_Direction: injection rows are emitted
DROP_FLOW = {"X"}  # extraction (station-load) rows, e.g. SFD2201 G1 in 2000, are dropped and counted
CELL_RE = re.compile(r"^([0-9]+)(\.[0-9]+)?$")
UINT32_MAX = 2**32 - 1
U16_MAX = 65535


class EmiError(Exception):
    pass


# --------------------------------------------------------------------------
# NZ daylight-saving rules (statutory). verify.sh checks the same thing
# independently through zoneinfo Pacific/Auckland.
#   1990..2006: DST starts first Sunday of October, ends third Sunday of March
#   2007:       ends third Sunday of March, starts last Sunday of September
#   2008..:     ends first Sunday of April, starts last Sunday of September
# DST start day = 23 h = 46 trading periods; DST end day = 25 h = 50 periods.
# --------------------------------------------------------------------------
def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def _last_sunday(year: int, month: int) -> dt.date:
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - 6) % 7)


def expected_periods(day: dt.date) -> int:
    y = day.year
    if y < 1990:
        raise EmiError(f"trading date {day} predates the encoded NZ DST rules")
    if y <= 2006:
        start, end = _nth_sunday(y, 10, 1), _nth_sunday(y, 3, 3)
    elif y == 2007:
        start, end = _last_sunday(y, 9), _nth_sunday(y, 3, 3)
    else:
        start, end = _last_sunday(y, 9), _nth_sunday(y, 4, 1)
    if day == start:
        return 46
    if day == end:
        return 50
    return 48


def parse_date(text: str) -> dt.date:
    # Files ..201912: DD/MM/YYYY. Files 202001..: YYYY-MM-DD.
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
        raise EmiError(f"non-numeric or negative TP cell {text!r}")
    frac = m.group(2)
    if frac is not None and frac.strip(".0") != "":
        raise EmiError(f"TP cell with non-zero fractional part {text!r}")
    v = int(m.group(1))
    if v > UINT32_MAX:
        raise EmiError(f"TP value outside uint32 {text!r}")
    return v


def parse_month(raw: bytes, year_month: str):
    """Return (array('I') values in published order, stats dict)."""
    text = raw.decode("utf-8-sig")  # strict; any non-UTF-8 byte fails
    year, month = int(year_month[:4]), int(year_month[4:])
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise EmiError("empty file")
    if [h.strip().lower() for h in header] != EXPECTED_HEADER:
        raise EmiError(f"unexpected header {header[:8]}...")
    values = array.array("I")
    status = collections.Counter()
    periods = collections.Counter()
    units = set()
    keys = set()
    dates = set()
    rows = interior_blanks = dropped_rows = dropped_flow_rows = 0
    for lineno, row in enumerate(reader, start=2):
        if not row:
            raise EmiError(f"line {lineno}: blank line")
        if len(row) != N_COLS:
            raise EmiError(f"line {lineno}: {len(row)} columns, expected {N_COLS}")
        if row[3] != "kWh":
            raise EmiError(f"line {lineno}: Gen_Measure {row[3]!r} != 'kWh'")
        if row[4] != KEEP_FLOW and row[4] not in DROP_FLOW:
            raise EmiError(f"line {lineno}: unexpected Flow_Direction {row[4]!r}")
        if row[5] != KEEP_STATUS and row[5] not in DROP_STATUS:
            raise EmiError(f"line {lineno}: unexpected Gen_Type {row[5]!r}")
        if not row[0] or not row[1]:
            raise EmiError(f"line {lineno}: blank POC or Unit_Code")
        if row[1] == "STN":
            raise EmiError(f"line {lineno}: station-level 'STN' unit (post-202609 layout)")
        day = parse_date(row[6])
        if (day.year, day.month) != (year, month):
            raise EmiError(f"line {lineno}: Trading_date {row[6]} outside {year_month}")
        if row[4] != KEEP_FLOW:
            # X (extraction) rows are dropped before any TP or key check; the
            # matching I row of the same POC/unit/participant/date is kept.
            dropped_flow_rows += 1
            continue
        key = (row[0], row[1], row[2], day)
        if key in keys:
            raise EmiError(f"line {lineno}: duplicate POC/unit/participant/date key")
        keys.add(key)
        n = expected_periods(day)
        tps = row[N_META:]
        status[row[5]] += 1
        if row[5] != KEEP_STATUS:
            dropped_rows += 1
            continue
        for i in range(n):
            if tps[i] == "":
                interior_blanks += 1  # skipped, never zero-filled
                continue
            values.append(parse_cell(tps[i]))
        for i in range(n, 50):
            if tps[i] != "":
                raise EmiError(f"line {lineno}: TP{i + 1}={tps[i]!r} beyond the {n} periods of {day}")
        periods[n] += 1
        units.add((row[0], row[1]))
        dates.add(day)
        rows += 1
    if rows == 0 or len(values) == 0:
        raise EmiError("no data rows")
    vmax = max(values)
    n_big = sum(1 for v in values if v > U16_MAX)
    n_zero = values.count(0)
    stats = {
        "row_count": rows,
        "unit_count": len(units),
        "trading_dates": len(dates),
        "gen_type_rows": dict(sorted(status.items())),
        "dropped_non_f_rows": dropped_rows,
        "dropped_flow_x_rows": dropped_flow_rows,
        "rows_by_period_count": {str(k): v for k, v in sorted(periods.items())},
        "interior_blank_cells": interior_blanks,
        "value_count": len(values),
        "min": min(values),
        "max": vmax,
        "count_gt_65535": n_big,
        "share_gt_65535": round(n_big / len(values), 6),
        "zero_share": round(n_zero / len(values), 6),
    }
    return values, stats


def to_le_bytes(values: array.array) -> bytes:
    if values.itemsize != 4:
        raise EmiError("platform unsigned int is not 32-bit")
    out = array.array("I", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def read_sources(path: Path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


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
        m = re.fullmatch(r".*/(\d{6})_Unit_level_generation\.csv", name)
        if not m:
            continue
        ym = m.group(1)
        if not (args.first_month <= ym <= args.last_month) or ym in EXCLUDED_MONTHS:
            continue
        out.append([ym, f"{ym}_Unit_level_generation.csv", tag(b, "Content-Length"),
                    tag(b, "Content-MD5"), tag(b, "Etag"), tag(b, "Last-Modified"), tag(b, "Url")])
    for r in out:
        print("\t".join(r))
    return 0


def check_structure(raw: bytes, year_month: str) -> int:
    """Download-time payload check: UTF-8 CSV with the EMI unit-generation
    header, 57 columns per row, kWh measure and dates inside the file month.
    Returns the data row count. Content policy (flow, Gen_Type, STN, TP cells,
    DST) is enforced by build/verify, and only reported at download time."""
    text = raw.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if header is None or [h.strip().lower() for h in header] != EXPECTED_HEADER:
        raise EmiError(f"unexpected header {(header or [])[:8]}...")
    year, month = int(year_month[:4]), int(year_month[4:])
    n = 0
    for lineno, row in enumerate(reader, start=2):
        if len(row) != N_COLS:
            raise EmiError(f"line {lineno}: {len(row)} columns, expected {N_COLS}")
        if row[3] != "kWh":
            raise EmiError(f"line {lineno}: Gen_Measure {row[3]!r} != 'kWh'")
        day = parse_date(row[6])
        if (day.year, day.month) != (year, month):
            raise EmiError(f"line {lineno}: Trading_date {row[6]} outside {year_month}")
        n += 1
    if n == 0:
        raise EmiError("no data rows")
    return n


def cmd_validate(args) -> int:
    path = Path(args.file)
    sha = check_identity(path, args.size, args.content_md5 or "")
    raw = path.read_bytes()
    lines = check_structure(raw, args.month)
    try:
        _, stats = parse_month(raw, args.month)
        stats["policy_ok"] = True
    except EmiError as e:
        # Not a corrupt payload; build/verify will fail on it. Report loudly.
        print(f"WARNING policy anomaly in {path.name}: {e}", file=sys.stderr)
        stats = {"policy_ok": False, "policy_error": str(e), "row_count": lines, "value_count": -1}
    print(json.dumps({"file": path.name, "sha256": sha, **stats}, sort_keys=True))
    return 0


def cmd_build(args) -> int:
    data = Path(args.data_dir)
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
        if ym in EXCLUDED_MONTHS:
            raise EmiError(f"sources.tsv lists excluded month {ym}")
        path = dl / src["filename"]
        source_sha = check_identity(path, int(src["size_bytes"]), src["content_md5_b64"])
        try:
            values, stats = parse_month(path.read_bytes(), ym)
        except EmiError as e:
            raise EmiError(f"{src['filename']}: {e}")
        blob = to_le_bytes(values)
        sample = out_dir / f"{ym}.bin"
        sample.write_bytes(blob)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.relative_to(data).as_posix(),
            "numeric_kind": "uint",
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
        print(f"{ym} rows={stats['row_count']} units={stats['unit_count']} values={len(values)} "
              f"max={stats['max']} gt_u16={stats['count_gt_65535']} ({100 * stats['share_gt_65535']:.2f}%) "
              f"zero={100 * stats['zero_share']:.1f}% gen_type={stats['gen_type_rows']} "
              f"periods={stats['rows_by_period_count']} interior_blank={stats['interior_blank_cells']} "
              f"dropped_x={stats['dropped_flow_x_rows']}")
    with (idx_dir / "samples.jsonl").open("w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    shares = sorted(r["share_gt_65535"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "first_month": index_rows[0]["year_month"],
        "last_month": index_rows[-1]["year_month"],
        "median_sample_values": sizes[len(sizes) // 2],
        "global_max": max(r["max"] for r in index_rows),
        "global_count_gt_65535": sum(r["count_gt_65535"] for r in index_rows),
        "per_sample_share_gt_65535_min": shares[0],
        "per_sample_share_gt_65535_median": shares[len(shares) // 2],
        "per_sample_share_gt_65535_max": shares[-1],
        "months_fully_inside_uint16": [r["year_month"] for r in index_rows if r["count_gt_65535"] == 0],
        "interior_blank_cells": sum(r["interior_blank_cells"] for r in index_rows),
        "dropped_non_f_rows": sum(r["dropped_non_f_rows"] for r in index_rows),
        "dropped_flow_x_rows": sum(r["dropped_flow_x_rows"] for r in index_rows),
        "gen_type_rows": dict(sum((collections.Counter(r["gen_type_rows"]) for r in index_rows), collections.Counter())),
        "rows_by_period_count": dict(sum((collections.Counter(r["rows_by_period_count"]) for r in index_rows),
                                         collections.Counter())),
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
def cmd_selftest(args) -> int:
    hdr_old = "POC,Unit_Code,Participant_Code,Gen_Measure,Flow_Direction,Gen_Type,Trading_date," + \
        ",".join(f"TP{i}" for i in range(1, 51))
    hdr_new = "POC,Unit_Code,Participant_Code,Gen_Measure,Flow_Direction,Gen_Type,Trading_Date," + \
        ",".join(f"TP{i}" for i in range(1, 51))

    def row(date, vals, fmt="{}", unit="G1", measure="kWh", flow="I", status="F", poc="AVI2201"):
        cells = [("" if v is None else fmt.format(v)) for v in vals] + [""] * (50 - len(vals))
        return ",".join([poc, unit, "MERI", measure, flow, status, date] + cells)

    v48 = list(range(0, 48))
    v48[5] = 194115
    v48[6] = 4294967295
    # old layout, CRLF, pre-2007 DST start (2000-10-01, first Sunday of October, 46 periods)
    old = "\r\n".join([hdr_old, row("02/10/2000", v48), row("01/10/2000", v48[:46], status="I"),
                       row("01/10/2000", v48[:46], unit="G2")]) + "\r\n"
    vals, st = parse_month(old.encode(), "200010")
    assert list(vals) == v48 + v48[:46], "old layout values (Gen_Type I row dropped)"
    assert st["rows_by_period_count"] == {"46": 1, "48": 1}, st
    assert st["gen_type_rows"] == {"F": 2, "I": 1} and st["dropped_non_f_rows"] == 1
    assert st["count_gt_65535"] == 4 and st["unit_count"] == 2 and st["row_count"] == 2
    # 2000 DST end: third Sunday of March (2000-03-19), 50 periods
    v50 = list(range(100, 150))
    vals, st = parse_month((hdr_old + "\n" + row("19/03/2000", v50) + "\n").encode(), "200003")
    assert list(vals) == v50
    # new layout, '.0000' cells, DST-end day (2024-04-07 first Sunday of April, 50 periods), BOM
    new = "\ufeff" + "\n".join([hdr_new, row("2024-04-07", v50, fmt="{}.0000"),
                                row("2024-04-08", v48, fmt="{}.0000")]) + "\n"
    vals, st = parse_month(new.encode(), "202404")
    assert list(vals) == v50 + v48
    b = to_le_bytes(vals)
    assert b[:4] == (100).to_bytes(4, "little")
    assert b[4 * 55:4 * 56] == (194115).to_bytes(4, "little")
    assert b[4 * 56:4 * 57] == b"\xff\xff\xff\xff"
    # Flow_Direction X row (same key as the I row) is dropped and counted
    vx = [None if i % 2 else 0 for i in range(48)]
    vi = [v48[i] if i % 2 else None for i in range(48)]
    xs = "\n".join([hdr_old, row("01/04/2000", vi, poc="SFD2201"),
                     row("01/04/2000", vx, poc="SFD2201", flow="X")]) + "\n"
    vals, st = parse_month(xs.encode(), "200004")
    assert list(vals) == [v48[i] for i in range(1, 48, 2)], "X row dropped, I row blanks skipped"
    assert st["dropped_flow_x_rows"] == 1 and st["interior_blank_cells"] == 24 and st["row_count"] == 1
    assert check_structure(xs.encode(), "200004") == 2
    # interior blank is skipped and counted, not zero-filled
    vb = list(v48)
    vb[10] = None
    vals, st = parse_month((hdr_new + "\n" + row("2024-04-08", vb) + "\n").encode(), "202404")
    assert list(vals) == v48[:10] + v48[11:] and st["interior_blank_cells"] == 1
    # 2007 transitions: end 2007-03-18 (third Sunday March), start 2007-09-30 (last Sunday Sept)
    for d, n in [("2000-03-19", 50), ("2000-10-01", 46), ("2006-03-19", 50), ("2006-10-01", 46),
                 ("2007-03-18", 50), ("2007-09-30", 46), ("2008-04-06", 50), ("2008-09-28", 46),
                 ("2013-04-07", 50), ("2019-09-29", 46), ("2024-04-07", 50), ("2026-04-05", 50),
                 ("2026-09-27", 46), ("2007-10-07", 48), ("2008-03-16", 48), ("2024-09-22", 48)]:
        assert expected_periods(dt.date.fromisoformat(d)) == n, d
    # failure cases
    bad = [
        (row("2024-04-08", v48, fmt="{}.5000"), "fractional"),
        (row("2024-04-08", [-5] + v48[1:]), "negative"),
        (row("2024-04-08", v48, measure="kVArh"), "Gen_Measure"),
        (row("2024-04-08", v48, flow="Y"), "Flow_Direction"),
        (row("2024-04-08", v48 + [None, 7]), "beyond"),
        (row("2024-04-08", v48 + [1]), "beyond"),
        (row("2024-05-01", v48), "outside"),
        (row("2024-04-08", v48, status="Z"), "Gen_Type"),
        (row("2024-04-08", v48, unit="STN"), "STN"),
        (row("2024-04-08", [4294967296] + v48[1:]), "uint32"),
        (row("2024-04-08", v48) + "\n" + row("2024-04-08", v48), "duplicate"),
    ]
    for line, why in bad:
        try:
            parse_month((hdr_new + "\n" + line + "\n").encode(), "202404")
        except EmiError as e:
            assert why in str(e), (why, str(e))
        else:
            raise AssertionError(f"accepted bad input: {why}")
    try:
        parse_month(("A,B\n" + row("2024-04-08", v48)).encode(), "202404")
    except EmiError:
        pass
    else:
        raise AssertionError("accepted bad header")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing", required=True)
    p.add_argument("--first-month", default=FIRST_MONTH)
    p.add_argument("--last-month", default=LAST_MONTH)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--month", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--content-md5", default="")
    p = sub.add_parser("build")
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
