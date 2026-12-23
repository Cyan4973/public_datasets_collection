#!/usr/bin/env python3
"""NZ EMI BidsAndOffers/Offers daily CSV -> uint32 energy-offer tranche kW samples.

Subcommands
  discover  parse an Azure container listing into sources.tsv rows
            (first-of-month daily Offers files within [first, last] month)
  validate  check one downloaded daily Offers CSV (size, exact 21-column
            header, trading date, product/class vocabulary, exact 3-decimal
            Megawatts on every Energy/Injection row, tranche and submission
            fields, DST-aware trading-period coverage, unique offer keys)
  build     emit one little-endian uint32 sample per daily CSV + samples.jsonl
  selftest  run the parser on small synthetic CSVs (good and bad inputs)

Pure standard library. Network I/O is done by curl in download.sh only.

Kept rows: ProductType == "Energy" and ProductClass == "Injection" (generator
energy offers). Reserve offers (FIR/SIR, Injection and Offtake) are a
different product and are skipped. Every submission revision is kept
(IsLatestYesNo Y and N).

Value: Megawatts (always exactly 3 decimals upstream) -> integer kW by exact
string arithmetic, int(whole) * 1000 + int(frac3).

Order: rows are stably sorted by the canonical offer key
  (TradingPeriod, ParticipantCode, PointOfConnection, Unit, Tranche, SubmissionOrder)
which is exactly the published row order of most files; a few exports
(e.g. 20140101, 20180401, 2022 files) are written in other block orders, and
the sort puts every sample in the same layout. The number of adjacent
inversions of the file order relative to the key is recorded per sample.
"""
from __future__ import annotations

import argparse
import array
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

DATASET_ID = "nz_emi_energy_offer_tranche_megawatts_kw_u32"
SERIES_ID = "energy_offer_tranche_megawatts_kw_u32"
EXPECTED_HEADER = [
    "TradingDate", "TradingPeriod", "ParticipantCode", "PointOfConnection", "Unit",
    "ProductType", "ProductClass", "ReserveType", "ProductDescription",
    "UTCSubmissionDate", "UTCSubmissionTime", "SubmissionOrder", "IsLatestYesNo",
    "Tranche", "MaximumRampUpMegawattsPerHour", "MaximumRampDownMegawattsPerHour",
    "PartiallyLoadedSpinningReservePercent", "MaximumOutputMegawatts",
    "ForecastOfGenerationPotentialMegawatts", "Megawatts", "DollarsPerMegawattHour",
]
COL = {name: i for i, name in enumerate(EXPECTED_HEADER)}
MW_RE = re.compile(r"^([0-9]+)\.([0-9]{3})$")
INT_RE = re.compile(r"^[1-9][0-9]*$")
FILE_RE = re.compile(r"^Datasets/Wholesale/BidsAndOffers/Offers/(\d{4})/((\d{4})(\d{2})(\d{2})_Offers\.csv)$")
URL_PREFIX = "https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/BidsAndOffers/Offers/"
PRODUCT_TYPES = {"Energy", "Reserve"}
PRODUCT_CLASSES = {"Injection", "Offtake"}
UINT32_MAX = 2**32 - 1
MIN_ENERGY_ROWS = 1000


class EmiError(Exception):
    pass


# --------------------------------------------------------------------------
# NZ daylight saving (Pacific/Auckland) from 2008: DST ends on the first
# Sunday of April (50 trading periods) and starts on the last Sunday of
# September (46 periods). verify.sh checks the same thing through zoneinfo.
# --------------------------------------------------------------------------
def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(days=7 * (n - 1))


def _last_sunday(year: int, month: int) -> dt.date:
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - 6) % 7)


def periods_in_day(day: dt.date) -> int:
    if day.year < 2008:
        raise EmiError(f"DST table only covers 2008+: {day}")
    if day == _nth_sunday(day.year, 4, 1):
        return 50
    if day == _last_sunday(day.year, 9):
        return 46
    return 48


# --------------------------------------------------------------------------
def parse_mw_kw(text: str) -> int:
    m = MW_RE.match(text)
    if not m:
        raise EmiError(f"Megawatts not a non-negative exact 3-decimal value: {text!r}")
    v = int(m.group(1)) * 1000 + int(m.group(2))
    if v > UINT32_MAX:
        raise EmiError(f"Megawatts out of uint32 kW range: {text!r}")
    return v


def parse_offers(stream, trading_date: dt.date) -> dict:
    """Parse one daily Offers CSV text stream. Returns values and stats."""
    reader = csv.reader(stream)
    try:
        header = next(reader)
    except StopIteration:
        raise EmiError("empty file") from None
    if header != EXPECTED_HEADER:
        raise EmiError(f"unexpected header: {header}")
    want_date = trading_date.isoformat()
    n_periods = periods_in_day(trading_date)
    c_date, c_per, c_part, c_poc, c_unit = (COL[k] for k in ("TradingDate", "TradingPeriod", "ParticipantCode", "PointOfConnection", "Unit"))
    c_pt, c_pc, c_sub, c_lat, c_tr, c_mw = (COL[k] for k in ("ProductType", "ProductClass", "SubmissionOrder", "IsLatestYesNo", "Tranche", "Megawatts"))
    recs = []
    product_counts = collections.Counter()
    latest = collections.Counter()
    tranche_counts = collections.Counter()
    periods_seen = set()
    rows = 0
    inversions = 0
    prev_key = None
    for lineno, row in enumerate(reader, start=2):
        rows += 1
        if len(row) != 21:
            raise EmiError(f"line {lineno}: {len(row)} columns")
        if row[c_date] != want_date:
            raise EmiError(f"line {lineno}: TradingDate {row[c_date]!r} != {want_date}")
        pt, pc = row[c_pt], row[c_pc]
        if pt not in PRODUCT_TYPES or pc not in PRODUCT_CLASSES:
            raise EmiError(f"line {lineno}: unknown product {pt!r}/{pc!r}")
        product_counts[f"{pt}/{pc}"] += 1
        if not INT_RE.match(row[c_per]):
            raise EmiError(f"line {lineno}: bad TradingPeriod {row[c_per]!r}")
        period = int(row[c_per])
        if period > n_periods:
            raise EmiError(f"line {lineno}: TradingPeriod {period} > {n_periods}")
        if pt != "Energy" or pc != "Injection":
            continue
        if not row[c_part] or not row[c_poc] or not row[c_unit]:
            raise EmiError(f"line {lineno}: blank participant/POC/unit")
        if not INT_RE.match(row[c_tr]) or not 1 <= int(row[c_tr]) <= 5:
            raise EmiError(f"line {lineno}: bad Tranche {row[c_tr]!r}")
        if not INT_RE.match(row[c_sub]):
            raise EmiError(f"line {lineno}: bad SubmissionOrder {row[c_sub]!r}")
        if row[c_lat] not in ("Y", "N"):
            raise EmiError(f"line {lineno}: bad IsLatestYesNo {row[c_lat]!r}")
        try:
            kw = parse_mw_kw(row[c_mw])
        except EmiError as exc:
            raise EmiError(f"line {lineno}: {exc}") from None
        key = (period, row[c_part], row[c_poc], row[c_unit], int(row[c_tr]), int(row[c_sub]))
        if prev_key is not None and key < prev_key:
            inversions += 1
        prev_key = key
        recs.append((key, kw))
        periods_seen.add(period)
        latest[row[c_lat]] += 1
        tranche_counts[int(row[c_tr])] += 1
    if len(recs) < MIN_ENERGY_ROWS:
        raise EmiError(f"only {len(recs)} Energy/Injection rows")
    if periods_seen != set(range(1, n_periods + 1)):
        missing = sorted(set(range(1, n_periods + 1)) - periods_seen)
        raise EmiError(f"energy offers do not cover periods 1..{n_periods}; missing {missing[:10]}")
    recs.sort(key=lambda kv: kv[0])
    for a, b in zip(recs, recs[1:]):
        if a[0] == b[0]:
            raise EmiError(f"duplicate offer key {a[0]}")
    values = array.array("I", (kv for _, kv in recs))
    if values.itemsize != 4:
        raise EmiError("array('I') is not 4 bytes on this platform")
    return {
        "values": values,
        "row_count": rows,
        "energy_row_count": len(recs),
        "product_counts": dict(sorted(product_counts.items())),
        "latest_y_count": latest["Y"],
        "latest_n_count": latest["N"],
        "tranche_counts": {str(k): tranche_counts[k] for k in sorted(tranche_counts)},
        "trading_periods": n_periods,
        "units": len({k[1:4] for k, _ in recs}),
        "file_order_inversions": inversions,
    }


def value_stats(values) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode, mode_n = counts.most_common(1)[0]
    gt16 = sum(c for v, c in counts.items() if v > 65535)
    return {
        "min": min(values),
        "max": max(values),
        "distinct_count": len(counts),
        "mode_value": mode,
        "mode_share": round(mode_n / n, 6),
        "zero_count": counts.get(0, 0),
        "count_gt_65535": gt16,
        "share_gt_65535": round(gt16 / n, 6),
        "non_whole_mw_count": sum(c for v, c in counts.items() if v % 1000),
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def date_from_name(filename: str) -> dt.date:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})_Offers\.csv$", filename)
    if not m:
        raise EmiError(f"bad filename {filename}")
    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def parse_file(path: Path) -> dict:
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        return parse_offers(fh, date_from_name(path.name))


def read_sources(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["trading_date", "filename", "size_bytes", "etag", "last_modified", "url"]:
            raise EmiError(f"bad sources.tsv header {header}")
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 6:
                raise EmiError(f"bad sources.tsv row {line!r}")
            rec = dict(zip(header, parts))
            rec["size_bytes"] = int(rec["size_bytes"])
            rows.append(rec)
    return rows


# --------------------------------------------------------------------------
def cmd_discover(args) -> int:
    import xml.etree.ElementTree as ET

    text = Path(args.listing).read_text(encoding="utf-8")
    # The listing file is a concatenation of paged XML documents.
    docs = re.findall(r"<\?xml.*?</EnumerationResults>", text, re.S)
    out = []
    for doc in docs:
        root = ET.fromstring(doc.split("?>", 1)[1])
        for blob in root.iter("Blob"):
            name = blob.findtext("Name")
            m = FILE_RE.match(name or "")
            if not m:
                continue
            ym = m.group(3) + m.group(4)
            if m.group(5) != "01" or not (args.first_month <= ym <= args.last_month):
                continue
            props = blob.find("Properties")
            out.append((
                m.group(3) + m.group(4) + m.group(5), m.group(2),
                props.findtext("Content-Length"), props.findtext("Etag"),
                props.findtext("Last-Modified"), URL_PREFIX + m.group(1) + "/" + m.group(2),
            ))
    out.sort()
    print("trading_date\tfilename\tsize_bytes\tetag\tlast_modified\turl")
    for row in out:
        print("\t".join(row))
    return 0


def cmd_validate(args) -> int:
    path = Path(args.file)
    size = path.stat().st_size
    if size != args.size:
        raise EmiError(f"{path.name}: size {size} != pinned {args.size}")
    res = parse_file(path)
    st = value_stats(res.pop("values"))
    res.update(st)
    res["sha256"] = sha256_file(path)
    print(json.dumps(res, sort_keys=True))
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_dir)
    sources = read_sources(Path(args.sources))
    csv_dir = data_root / "downloads" / DATASET_ID / "csv"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    plan_sha = {}
    plan = data_root / "downloads" / DATASET_ID / "download_plan.tsv"
    if plan.exists():
        with open(plan, encoding="utf-8") as fh:
            hdr = fh.readline().rstrip("\n").split("\t")
            for line in fh:
                rec = dict(zip(hdr, line.rstrip("\n").split("\t")))
                plan_sha[rec["filename"]] = rec["sha256"]
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    tot_values = tot_bytes = tot_gt16 = tot_zero = 0
    for src in sources:
        path = csv_dir / src["filename"]
        if not path.exists():
            raise EmiError(f"missing local file {path}")
        if path.stat().st_size != src["size_bytes"]:
            raise EmiError(f"{path.name}: size mismatch vs sources.tsv")
        sha = sha256_file(path)
        if plan_sha and plan_sha.get(src["filename"]) != sha:
            raise EmiError(f"{path.name}: sha256 differs from download_plan.tsv")
        res = parse_file(path)
        values = res.pop("values")
        if sys.byteorder != "little":
            values.byteswap()
        sample = out_dir / f"{src['trading_date']}.bin"
        tmp = sample.with_suffix(".bin.tmp")
        with open(tmp, "wb") as fh:
            values.tofile(fh)
        os.replace(tmp, sample)
        if sys.byteorder != "little":
            values.byteswap()
        st = value_stats(values)
        nbytes = len(values) * 4
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": nbytes,
            "value_count": len(values),
            "unit": "kW",
            "trading_date": src["trading_date"],
            "source_file": src["filename"],
            "source_size_bytes": src["size_bytes"],
            "source_sha256": sha,
            "source_etag": src["etag"],
        }
        row.update(res)
        row.update(st)
        index_rows.append(row)
        tot_values += len(values)
        tot_bytes += nbytes
        tot_gt16 += st["count_gt_65535"]
        tot_zero += st["zero_count"]
        print(f"built {sample.name} values={len(values)} gt65535={st['share_gt_65535']:.4f} "
              f"zero={st['zero_count'] / len(values):.4f} max={st['max']} inversions={res['file_order_inversions']}", flush=True)
    with open(index_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    stats = {
        "sample_count": len(index_rows),
        "total_values": tot_values,
        "total_size_bytes": tot_bytes,
        "share_gt_65535": round(tot_gt16 / tot_values, 6),
        "zero_share": round(tot_zero / tot_values, 6),
        "min_file_share_gt_65535": min(r["share_gt_65535"] for r in index_rows),
        "max_file_share_gt_65535": max(r["share_gt_65535"] for r in index_rows),
        "files_reordered": sum(1 for r in index_rows if r["file_order_inversions"]),
        "per_year_share_gt_65535": {
            y: round(sum(r["count_gt_65535"] for r in index_rows if r["trading_date"][:4] == y)
                     / sum(r["value_count"] for r in index_rows if r["trading_date"][:4] == y), 6)
            for y in sorted({r["trading_date"][:4] for r in index_rows})
        },
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
def _synthetic(rows_spec, date="2018-04-01", header=None) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(header or EXPECTED_HEADER)
    for r in rows_spec:
        w.writerow(r)
    return out.getvalue()


def _row(date, period, part, poc, unit, pt, pc, sub, latest, tranche, mw):
    rt = "FIR" if pt == "Reserve" else ""
    return [date, str(period), part, poc, unit, pt, pc, rt, "desc", "2018-03-31", "08:00:00.000",
            str(sub), latest, str(tranche), "999.000", "999.000", "", "60.000", "", mw, "0.00"]


def cmd_selftest(_args) -> int:
    day = dt.date(2018, 4, 1)  # DST end: 50 periods
    assert periods_in_day(day) == 50
    assert periods_in_day(dt.date(2018, 9, 30)) == 46
    assert periods_in_day(dt.date(2013, 1, 1)) == 48
    assert periods_in_day(dt.date(2019, 4, 7)) == 50 and periods_in_day(dt.date(2019, 4, 1)) == 48
    assert parse_mw_kw("0.000") == 0 and parse_mw_kw("730.000") == 730000
    assert parse_mw_kw("14.660") == 14660 and parse_mw_kw("4294967.295") == UINT32_MAX
    for bad in ("-1.000", "1.00", "1.0000", "1", "", " 1.000", "1e3", "+1.000", "4294967.296"):
        try:
            parse_mw_kw(bad)
        except EmiError:
            continue
        raise AssertionError(f"accepted bad Megawatts {bad!r}")
    d = day.isoformat()
    rows = []
    expect = []
    # Out-of-order file layout: periods descending, submissions interleaved.
    for p in range(50, 0, -1):
        for ui, unit, poc in ((0, "ZZZ0", "AAA2201"), (2, "CCC0", "BBB2201"), (1, "BBB0", "BBB2201")):
            for t in (1, 2, 3, 4, 5):
                for sub, lat in ((2, "Y"), (1, "N")):
                    mw = f"{(p * 7 + t * 3 + sub + ui * 11) % 900}.{(p + t + ui) % 1000:03d}"
                    rows.append(_row(d, p, "PART", poc, unit, "Energy", "Injection", sub, lat, t, mw))
        rows.append(_row(d, p, "PART", "BBB2201", "BBB0", "Reserve", "Injection", 1, "Y", 1, "999.999"))
        rows.append(_row(d, p, "CNTP", "", "", "Reserve", "Offtake", 1, "Y", 1, "5.000"))
    for p in range(1, 51):
        for ui in (0, 1, 2):  # sorted: AAA2201/ZZZ0, BBB2201/BBB0, BBB2201/CCC0
            for t in (1, 2, 3, 4, 5):
                for sub in (1, 2):
                    expect.append((p * 7 + t * 3 + sub + ui * 11) % 900 * 1000 + (p + t + ui) % 1000)
    # 50 periods * 3 units * 5 tranches * 2 submissions = 1500 energy rows
    res = parse_offers(io.StringIO(_synthetic(rows)), day)
    assert list(res["values"]) == expect, "sort/convert mismatch"
    assert res["energy_row_count"] == 1500 and res["latest_y_count"] == 750 and res["units"] == 3
    assert res["file_order_inversions"] > 0
    assert res["product_counts"] == {"Energy/Injection": 1500, "Reserve/Injection": 50, "Reserve/Offtake": 50}

    def expect_fail(text, label, date=day):
        try:
            parse_offers(io.StringIO(text), date)
        except EmiError:
            return
        raise AssertionError(f"accepted bad input: {label}")

    bad_hdr = list(EXPECTED_HEADER)
    bad_hdr[19] = "MW"
    expect_fail(_synthetic(rows, header=bad_hdr), "header")
    expect_fail(_synthetic(rows), "wrong date", dt.date(2018, 4, 2))  # date mismatch
    r2 = [list(r) for r in rows]
    r2[0][19] = "12.30"
    expect_fail(_synthetic(r2), "2-decimal MW")
    r2 = [list(r) for r in rows]
    r2[0][19] = "-1.000"
    expect_fail(_synthetic(r2), "negative MW")
    r2 = [list(r) for r in rows]
    r2[0][13] = "6"
    expect_fail(_synthetic(r2), "tranche 6")
    r2 = [list(r) for r in rows]
    r2[0][12] = "X"
    expect_fail(_synthetic(r2), "latest flag")
    r2 = [list(r) for r in rows]
    r2[0][6] = "Withdrawal"
    expect_fail(_synthetic(r2), "product class")
    r2 = [list(r) for r in rows] + [list(rows[0])]
    expect_fail(_synthetic(r2), "duplicate key")
    r2 = [r for r in rows if r[1] != "50"]
    expect_fail(_synthetic(r2), "missing period 50")
    r2 = [list(r) for r in rows]
    r2[0] = r2[0][:20]
    expect_fail(_synthetic(r2), "short row")
    # reserve rows with odd Megawatts are ignored, but a period > n is fatal
    r2 = [list(r) for r in rows]
    r2[0][1] = "51"
    expect_fail(_synthetic(r2), "period 51")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing", required=True)
    p.add_argument("--first-month", default="201301")
    p.add_argument("--last-month", default="202210")
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--size", type=int, required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        return {"discover": cmd_discover, "validate": cmd_validate, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except EmiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
