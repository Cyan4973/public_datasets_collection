#!/usr/bin/env python3
"""NZ EMI FinalEnergyPrices ByMonth CSV -> int32 nodal price samples (cents).

Subcommands
  discover  parse an Azure container listing into sources.tsv rows
            (quarterly months Jan/Apr/Jul/Oct within [first, last])
  validate  check one downloaded monthly CSV (size, Content-MD5, schema,
            exact prices (fixed 2-decimal, or the 2021 canonical
            trailing-zero-stripped re-export profile), DST-aware period coverage, row order)
  build     emit one little-endian int32 sample per monthly CSV + samples.jsonl
  selftest  run the parser on small synthetic CSVs (good and bad inputs)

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

DATASET_ID = "nz_emi_final_energy_nodal_price_cents_i32"
SERIES_ID = "final_energy_nodal_price_cents_i32"
EXPECTED_HEADER = ["TradingDate", "TradingPeriod", "PointOfConnection", "DollarsPerMegawattHour"]
QUARTER_MONTHS = ("01", "04", "07", "10")
PRICE_RE = re.compile(r"^(-?)([0-9]+)\.([0-9]{2})$")
# The 2021 re-exports (202101..202112, the only files with Content-MD5 besides
# 200002/200302) print the same 2-decimal prices in shortest form with the
# trailing zeros stripped: "126.6" = 126.60, "123" = 123.00, "0" = 0.00. A
# value of that profile must be canonical: no fraction ending in 0, no bare
# ".", no leading zero in the integer part, no "-0".
STRIPPED_RE = re.compile(r"^(-?)(0|[1-9][0-9]*)(?:\.([0-9]?[1-9]))?$")
FORMAT_FIXED2 = "fixed2"
FORMAT_STRIPPED = "trailing_zeros_stripped"
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
POC_RE = re.compile(r"^[A-Z0-9]{3,12}$")
INT32_MIN, INT32_MAX = -(2**31), 2**31 - 1
MIN_NODES_PER_PERIOD = 100


class EmiError(Exception):
    pass


# --------------------------------------------------------------------------
# NZ daylight-saving statute (Pacific/Auckland) as it applies to trading days
# 1997..2026. verify.sh checks the same thing independently through zoneinfo.
#   1990..2006: DST starts first Sunday of October (46 periods),
#               ends third Sunday of March (50 periods).
#   2007:       ends third Sunday of March, starts last Sunday of September.
#   2008..:     ends first Sunday of April, starts last Sunday of September.
# --------------------------------------------------------------------------
def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(days=7 * (n - 1))


def _last_sunday(year: int, month: int) -> dt.date:
    d = dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - 6) % 7)


def expected_periods(day: dt.date) -> int:
    y = day.year
    if y < 1990:
        raise EmiError(f"trading date {day} predates the 1990 NZ DST rule")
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


def parse_price_cents(text: str) -> int:
    """Exact decimal-string conversion of a 2-decimal $/MWh price to cents."""
    m = PRICE_RE.match(text)
    if not m:
        raise EmiError(f"price {text!r} is not a plain 2-decimal number")
    v = int(m.group(2)) * 100 + int(m.group(3))
    if m.group(1):
        v = -v
    if not (INT32_MIN <= v <= INT32_MAX):
        raise EmiError(f"price {text!r} outside int32 cents")
    return v


def parse_price_cents_stripped(text: str) -> int:
    """Exact conversion of a canonical trailing-zero-stripped price to cents."""
    m = STRIPPED_RE.match(text)
    if not m:
        raise EmiError(f"price {text!r} is not a canonical trailing-zero-stripped number")
    frac = (m.group(3) or "").ljust(2, "0")
    v = int(m.group(2)) * 100 + int(frac)
    if m.group(1):
        if v == 0:
            raise EmiError(f"price {text!r} is a signed zero")
        v = -v
    if not (INT32_MIN <= v <= INT32_MAX):
        raise EmiError(f"price {text!r} outside int32 cents")
    return v


def line_terminator(raw: bytes) -> str:
    lf = raw.count(b"\n")
    crlf = raw.count(b"\r\n")
    if raw.count(b"\r") != crlf:
        raise EmiError("bare CR in file")
    if crlf == 0:
        return "LF"
    if crlf == lf:
        return "CRLF"
    raise EmiError(f"mixed line endings ({crlf} CRLF of {lf} LF)")


def parse_month(raw: bytes, year_month: str):
    """Return (array('i') cents in published order, stats dict)."""
    text = raw.decode("utf-8-sig")  # strict; any non-UTF-8 byte fails
    eol = line_terminator(raw)
    year, month = int(year_month[:4]), int(year_month[4:])
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise EmiError("empty file")
    if header != EXPECTED_HEADER:
        raise EmiError(f"unexpected header {header!r}")
    values = array.array("i")
    day_periods: dict[dt.date, list[int]] = {}
    nodes_per_period = collections.Counter()
    prev_key = None
    group_pocs: set[str] = set()
    group_size = 0
    neg_minus_zero = 0
    rows = 0
    price_texts: list[str] = []

    def close_group():
        if prev_key is not None:
            if group_size < MIN_NODES_PER_PERIOD:
                raise EmiError(f"{prev_key}: only {group_size} nodes in the period")
            nodes_per_period[group_size] += 1

    for lineno, row in enumerate(reader, start=2):
        if len(row) != 4:
            raise EmiError(f"line {lineno}: {len(row)} columns, expected 4")
        d_txt, tp_txt, poc, price = row
        m = DATE_RE.match(d_txt)
        if not m:
            raise EmiError(f"line {lineno}: TradingDate {d_txt!r} not YYYY-MM-DD")
        day = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if (day.year, day.month) != (year, month):
            raise EmiError(f"line {lineno}: TradingDate {d_txt} outside {year_month}")
        if not tp_txt.isdigit():
            raise EmiError(f"line {lineno}: TradingPeriod {tp_txt!r} not an integer")
        tp = int(tp_txt)
        if not (1 <= tp <= expected_periods(day)):
            raise EmiError(f"line {lineno}: TradingPeriod {tp} invalid on {day} ({expected_periods(day)} periods)")
        if not POC_RE.match(poc):
            raise EmiError(f"line {lineno}: malformed PointOfConnection {poc!r}")
        key = (day, tp)
        if key != prev_key:
            if prev_key is not None and key < prev_key:
                raise EmiError(f"line {lineno}: rows out of (date, period) order at {key}")
            close_group()
            periods = day_periods.setdefault(day, [])
            if periods and tp != periods[-1] + 1:
                raise EmiError(f"line {lineno}: period {tp} follows {periods[-1]} on {day}")
            if not periods and tp != 1:
                raise EmiError(f"line {lineno}: {day} starts at period {tp}")
            periods.append(tp)
            prev_key = key
            group_pocs = set()
            group_size = 0
        if poc in group_pocs:
            raise EmiError(f"line {lineno}: duplicate POC {poc} in {key}")
        group_pocs.add(poc)
        group_size += 1
        if price == "-0.00":
            neg_minus_zero += 1
        price_texts.append(price)
        rows += 1
    close_group()
    if rows == 0:
        raise EmiError("no data rows")
    # One price-text profile per file: all fixed 2-decimal, or (2021
    # re-exports) all canonical trailing-zero-stripped. Never a mixture.
    if all(PRICE_RE.match(t) for t in price_texts):
        price_format = FORMAT_FIXED2
        values.extend(parse_price_cents(t) for t in price_texts)
    else:
        bad = next((t for t in price_texts if not PRICE_RE.match(t)), None)
        if not STRIPPED_RE.match(bad):
            raise EmiError(f"price {bad!r} is not a plain 2-decimal number")
        fixed_ending_zero = next((t for t in price_texts if PRICE_RE.match(t) and not STRIPPED_RE.match(t)), None)
        if fixed_ending_zero is not None:
            raise EmiError(f"mixed price formats: {bad!r} (stripped) and {fixed_ending_zero!r} (fixed 2-decimal)")
        price_format = FORMAT_STRIPPED
        values.extend(parse_price_cents_stripped(t) for t in price_texts)
    shape = collections.Counter(0 if "." not in t else len(t) - t.index(".") - 1 for t in price_texts)
    if price_format == FORMAT_STRIPPED and shape[2] < 0.5 * rows:
        # Stripping trailing zeros from uniformly distributed cents leaves ~90%
        # of values with 2 decimals; far fewer means the upstream precision
        # itself dropped (e.g. a 1-decimal export), which is not this format.
        raise EmiError(f"stripped-format file has only {shape[2]} of {rows} 2-decimal prices")
    del price_texts
    # Every calendar day of the month present, each with its full period count.
    ndays = (dt.date(year + (month == 12), month % 12 + 1, 1) - dt.date(year, month, 1)).days
    want_days = [dt.date(year, month, i) for i in range(1, ndays + 1)]
    if sorted(day_periods) != want_days:
        missing = sorted(set(want_days) - set(day_periods))
        raise EmiError(f"trading dates incomplete; missing {missing[:5]}")
    by_len = collections.Counter()
    for day, ps in day_periods.items():
        n = expected_periods(day)
        if len(ps) != n:
            raise EmiError(f"{day}: {len(ps)} periods, expected {n}")
        by_len[n] += 1
    n = len(values)
    counts = collections.Counter(values)
    mode_val, mode_cnt = counts.most_common(1)[0]
    stats = {
        "row_count": rows,
        "value_count": n,
        "line_terminator": eol,
        "price_text_format": price_format,
        "price_text_2dec_count": shape[2],
        "price_text_1dec_count": shape[1],
        "price_text_int_count": shape[0],
        "trading_dates": len(day_periods),
        "days_by_period_count": {str(k): v for k, v in sorted(by_len.items())},
        "periods": sum(nodes_per_period.values()),
        "nodes_per_period_min": min(nodes_per_period),
        "nodes_per_period_max": max(nodes_per_period),
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "mode_value": mode_val,
        "mode_share": round(mode_cnt / n, 6),
        "negative_count": sum(1 for v in values if v < 0),
        "minus_zero_text_count": neg_minus_zero,
        "count_gt_32767": sum(1 for v in values if v > 32767),
        "count_gt_65535": sum(1 for v in values if v > 65535),
        "count_abs_gt_32767": sum(1 for v in values if abs(v) > 32767),
    }
    stats["share_gt_32767"] = round(stats["count_gt_32767"] / n, 6)
    stats["share_gt_65535"] = round(stats["count_gt_65535"] / n, 6)
    return values, stats


def to_le_bytes(values: array.array) -> bytes:
    if values.itemsize != 4:
        raise EmiError("platform int is not 32-bit")
    out = array.array("i", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def read_sources(path: Path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def check_identity(data: bytes, name: str, size: int, content_md5_b64: str) -> str:
    if len(data) != size:
        raise EmiError(f"{name}: size {len(data)} != pinned {size}")
    if content_md5_b64:
        want = base64.b64decode(content_md5_b64).hex()
        got = hashlib.md5(data).hexdigest()
        if got != want:
            raise EmiError(f"{name}: md5 {got} != pinned Content-MD5 {want}")
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
def cmd_discover(args) -> int:
    xml = Path(args.listing).read_text(encoding="utf-8-sig")
    blobs = re.findall(r"<Blob>(.*?)</Blob>", xml, re.S)

    def tag(b, t):
        m = re.search(rf"<{t}>([^<]*)</{t}>", b)
        return m.group(1) if m else ""

    out = [["year_month", "filename", "size_bytes", "content_md5_b64", "etag", "last_modified", "url"]]
    seen = set()
    for b in blobs:
        name = tag(b, "Name")
        # Strict name: excludes e.g. 202512_FinalEnergyPrices_incomplete.csv.
        m = re.fullmatch(r"Datasets/Wholesale/DispatchAndPricing/FinalEnergyPrices/ByMonth/(\d{6})_FinalEnergyPrices\.csv", name)
        if not m:
            continue
        ym = m.group(1)
        if ym[4:] not in QUARTER_MONTHS or not (args.first_month <= ym <= args.last_month):
            continue
        if ym in seen:
            raise EmiError(f"duplicate listing entry for {ym}")
        seen.add(ym)
        out.append([ym, f"{ym}_FinalEnergyPrices.csv", tag(b, "Content-Length"), tag(b, "Content-MD5"),
                    tag(b, "Etag"), tag(b, "Last-Modified"), tag(b, "Url")])
    out[1:] = sorted(out[1:])
    # Every quarterly month in range must be present.
    want = []
    y, mo = int(args.first_month[:4]), int(args.first_month[4:])
    while f"{y:04d}{mo:02d}" <= args.last_month:
        if f"{mo:02d}" in QUARTER_MONTHS:
            want.append(f"{y:04d}{mo:02d}")
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
    got = [r[0] for r in out[1:]]
    if got != want:
        raise EmiError(f"listing misses quarterly months {sorted(set(want) - set(got))}")
    w = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    w.writerows(out)
    return 0


def cmd_validate(args) -> int:
    path = Path(args.file)
    data = path.read_bytes()
    sha = check_identity(data, path.name, args.size, args.content_md5)
    _, stats = parse_month(data, args.month)
    print(json.dumps({"sha256": sha, **stats}, sort_keys=True))
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_dir)
    src_dir = data_root / "downloads" / DATASET_ID / "csv"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    sources = read_sources(Path(args.sources))
    index_rows = []
    total_values = total_bytes = 0
    agg = collections.Counter()
    for rec in sources:
        ym = rec["year_month"]
        f = src_dir / rec["filename"]
        if not f.is_file():
            raise EmiError(f"missing local file {f} (run download.sh)")
        data = f.read_bytes()
        sha = check_identity(data, f.name, int(rec["size_bytes"]), rec["content_md5_b64"])
        values, stats = parse_month(data, ym)
        payload = to_le_bytes(values)
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"{ym}.bin"
        (data_root / rel).write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "year_month": ym,
            "source_file": rec["filename"],
            "source_size_bytes": int(rec["size_bytes"]),
            "source_etag": rec["etag"],
            "source_sha256": sha,
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update(stats)
        index_rows.append(row)
        total_values += len(values)
        total_bytes += len(payload)
        for k in ("count_gt_32767", "count_gt_65535", "negative_count"):
            agg[k] += stats[k]
        print(f"built {ym}: values={len(values)} min={stats['min']} max={stats['max']} "
              f">32767={stats['share_gt_32767']:.4f} >65535={stats['share_gt_65535']:.4f} "
              f"mode={stats['mode_value']}@{stats['mode_share']:.3f}", flush=True)
    tmp = idx_dir / "samples.jsonl.tmp"
    with tmp.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp.replace(idx_dir / "samples.jsonl")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2],
        "min": min(r["min"] for r in index_rows),
        "max": max(r["max"] for r in index_rows),
        "share_gt_32767": round(agg["count_gt_32767"] / total_values, 6),
        "share_gt_65535": round(agg["count_gt_65535"] / total_values, 6),
        "negative_count": agg["negative_count"],
        "max_mode_share": max(r["mode_share"] for r in index_rows),
    }
    (flt_dir / "build_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
def cmd_selftest(_args) -> int:
    def mk(rows):
        return ("\ufeff" + ",".join(EXPECTED_HEADER) + "\n" + "".join(",".join(r) + "\n" for r in rows)).encode()

    pocs = [f"N{i:03d}1101" for i in range(MIN_NODES_PER_PERIOD)]

    def month_rows(year, month, price_fn):
        rows = []
        ndays = (dt.date(year + (month == 12), month % 12 + 1, 1) - dt.date(year, month, 1)).days
        for dd in range(1, ndays + 1):
            day = dt.date(year, month, dd)
            for tp in range(1, expected_periods(day) + 1):
                for j, p in enumerate(pocs):
                    rows.append([day.isoformat(), str(tp), p, price_fn(dd, tp, j)])
        return rows

    # DST unit checks against the statute table.
    assert expected_periods(dt.date(1999, 10, 3)) == 46
    assert expected_periods(dt.date(1997, 3, 16)) == 50
    assert expected_periods(dt.date(2007, 9, 30)) == 46
    assert expected_periods(dt.date(2007, 3, 18)) == 50
    assert expected_periods(dt.date(2026, 4, 5)) == 50
    assert expected_periods(dt.date(2026, 9, 27)) == 46
    assert expected_periods(dt.date(2024, 7, 1)) == 48
    # Exact decimal conversion.
    for txt, want in [("0.00", 0), ("0.01", 1), ("-2.66", -266), ("100000.00", 10_000_000),
                      ("-100000.00", -10_000_000), ("2550.91", 255091), ("12.30", 1230), ("-0.00", 0)]:
        assert parse_price_cents(txt) == want, txt
    for bad in ["1", "1.5", "1.234", ".50", "1e3", " 1.00", "+1.00", "", "NaN", "1,00", "21474836.48"]:
        try:
            parse_price_cents(bad)
        except EmiError:
            continue
        raise AssertionError(f"accepted bad price {bad!r}")
    # A good April 2026 month (DST end day with 50 periods).
    vals, st = parse_month(mk(month_rows(2026, 4, lambda d, t, j: f"{d}.{t % 100:02d}" if j else "-1.05")), "202604")
    assert st["days_by_period_count"] == {"48": 29, "50": 1}, st
    assert st["value_count"] == (29 * 48 + 50) * MIN_NODES_PER_PERIOD
    assert vals[0] == -105 and vals[1] == 101, (vals[0], vals[1])
    le = to_le_bytes(vals)
    assert le[:4] == (-105).to_bytes(4, "little", signed=True)
    # A good October 1999 month (DST start day with 46 periods).
    _, st = parse_month(mk(month_rows(1999, 10, lambda d, t, j: "45.50")), "199910")
    assert st["days_by_period_count"] == {"46": 1, "48": 30}, st
    # Failure cases.
    good = month_rows(2010, 1, lambda d, t, j: f"38.{(t * 7 + j) % 100:02d}")
    cases = {
        "one-decimal price": lambda r: r[5].__setitem__(3, "38.6"),
        "integer price": lambda r: r[5].__setitem__(3, "38"),
        "date outside month": lambda r: r[-1].__setitem__(0, "2010-02-01"),
        "bad period": lambda r: r[-1].__setitem__(1, "49"),
        "duplicate poc": lambda r: r[1].__setitem__(2, r[0][2]),
        "missing day": lambda r: [r.pop() for _ in range(48 * MIN_NODES_PER_PERIOD)],
        "out of order": lambda r: r.insert(0, r.pop(MIN_NODES_PER_PERIOD * 50)),
    }
    for label, mutate in cases.items():
        rows = [list(x) for x in good]
        mutate(rows)
        try:
            parse_month(mk(rows), "201001")
        except EmiError:
            continue
        raise AssertionError(f"selftest case not rejected: {label}")
    # The 2021 re-export profile: CRLF and canonical trailing-zero-stripped.
    for txt, want in [("126.6", 12660), ("123", 12300), ("0", 0), ("0.05", 5), ("-21.4", -2140),
                      ("100000", 10_000_000), ("99.99", 9999)]:
        assert parse_price_cents_stripped(txt) == want, txt
    for bad in ["12.30", "12.0", "12.", "-0", "007", "01.5", "+1", "1.234", "", "1e3", " 1"]:
        try:
            parse_price_cents_stripped(bad)
        except EmiError:
            continue
        raise AssertionError(f"stripped parser accepted {bad!r}")

    def strip_txt(c):
        a = abs(c)
        t = str(a // 100) + ("" if a % 100 == 0 else "." + f"{a % 100:02d}".rstrip("0"))
        return ("-" if c < 0 else "") + t

    cents_fn = lambda d, t, j: (d * 997 + t * 131 + j * 17) % 40000 - 50
    srows = month_rows(2021, 4, lambda d, t, j: strip_txt(cents_fn(d, t, j)))
    crlf = mk(srows).replace(b"\n", b"\r\n")
    vals, st = parse_month(crlf, "202104")
    assert st["price_text_format"] == FORMAT_STRIPPED and st["line_terminator"] == "CRLF", st
    assert st["price_text_1dec_count"] > 0 and st["price_text_int_count"] > 0, st
    assert list(vals[:3]) == [cents_fn(1, 1, j) for j in range(3)], vals[:3]
    assert list(vals) == [cents_fn(int(r[0][8:]), int(r[1]), int(r[2][1:4])) for r in srows]
    _, st = parse_month(mk(good), "201001")
    assert st["price_text_format"] == FORMAT_FIXED2 and st["line_terminator"] == "LF", st
    bad_cases = {
        "fixed value in stripped file": lambda r: r[3].__setitem__(3, "12.30"),
        "signed zero in stripped file": lambda r: r[3].__setitem__(3, "-0"),
        "3 decimals in stripped file": lambda r: r[3].__setitem__(3, "1.234"),
    }
    for label, mutate in bad_cases.items():
        rows = [list(x) for x in srows]
        mutate(rows)
        try:
            parse_month(mk(rows), "202104")
        except EmiError:
            continue
        raise AssertionError(f"selftest case not rejected: {label}")
    one_dec = [r[:3] + [f"{int(r[1]) % 10}.{(int(r[2][1:4]) % 9) + 1}"] for r in good]
    try:
        parse_month(mk(one_dec), "201001")
        raise AssertionError("1-decimal-only export accepted")
    except EmiError:
        pass
    try:
        parse_month(mk(good).replace(b"\n", b"\r\n", 5), "201001")
        raise AssertionError("mixed line endings accepted")
    except EmiError:
        pass
    try:
        parse_month(b"TradingDate,TradingPeriod,PointOfConnection,Price\n", "201001")
        raise AssertionError("bad header accepted")
    except EmiError:
        pass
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
    p.add_argument("--data-dir", required=True)
    p.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        return {"discover": cmd_discover, "validate": cmd_validate, "build": cmd_build,
                "selftest": cmd_selftest}[args.cmd](args)
    except EmiError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
