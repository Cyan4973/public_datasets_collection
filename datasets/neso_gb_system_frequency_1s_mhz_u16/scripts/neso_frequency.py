#!/usr/bin/env python3
"""NESO historic GB system frequency (1 s) -> integer millihertz uint16.

Subcommands
  check-package      validate the CKAN package_show JSON (licence, pinned resources)
  validate-download  check one downloaded resource (size, MD5 == pinned R2 ETag,
                     CSV/ZIP structure, full line scan)
  build              emit one little-endian uint16 sample per pinned monthly file
  verify             independently re-derive every sample and statistic

Pure standard library.  The build path parses with byte slicing and integer
arithmetic; the verify path uses csv, datetime.fromisoformat, a regex and
decimal.Decimal so the two are independent implementations of the same rules.
"""
from __future__ import annotations

import argparse
import array
import calendar
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import struct
import sys
import tomllib
import zipfile
from decimal import Decimal
from pathlib import Path

DATASET_ID = "neso_gb_system_frequency_1s_mhz_u16"
SERIES_ID = "gb_system_frequency_1s_mhz_u16"
RECIPE_DIR = Path(__file__).resolve().parents[1]
SOURCES_TSV = RECIPE_DIR / "sources.tsv"

EXPECTED_LICENSE_TITLE = "NESO Open Data Licence"
EXPECTED_LICENSE_ID = "ESO"
PACKAGE_ID = "cb1cc925-ecd8-4406-b021-3a3f368196e1"

# Value policy (shared by build and verify).
VALUE_MIN_MHZ = 47000            # 47.000 Hz
VALUE_MAX_MHZ = 52000            # 52.000 Hz
MISSING_TOKENS = {"", "null", "nan", "na", "n/a"}
MAX_DROPPED_FRACTION = 0.005     # more dropped rows than this in a month is fatal
# Month rules (build excludes a failing month; verify rejects it if indexed and
# requires every passing pinned month to be indexed).
MIN_COVERAGE = 0.90              # kept values / calendar seconds of the month
FINE_DIGITS = (1, 3, 4, 6, 8, 9)  # last mHz digits absent from the 2.5 mHz lattice
MIN_DAY_FINE_SHARE = 0.40        # 1 mHz lattice ~0.60, 2.5 mHz lattice ~0.01
MIN_DAY_VALUES_FOR_RULE = 3600
# Degeneracy (fatal in verify).
MIN_DISTINCT = 100
MIN_RANGE_MHZ = 100
MIN_DATA_ROWS = 2_000_000        # download validation: a month file has ~2.68 M rows


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def load_sources() -> list[dict]:
    rows = []
    with SOURCES_TSV.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            row = dict(zip(header, line.split("\t")))
            row["size_bytes"] = int(row["size_bytes"])
            row["zip_member_size"] = int(row["zip_member_size"]) if row["zip_member_size"] else 0
            rows.append(row)
    return rows


def data_root(args) -> Path:
    d = Path(args.data_dir)
    return d if d.is_absolute() else Path(args.repo_root) / d


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def open_member_binary(path: Path, src: dict):
    """Return (binary file object, closer list) of the CSV payload."""
    if src["container"] == "csv":
        fh = path.open("rb")
        return fh, [fh]
    if src["container"] != "zip":
        fail(f"{src['month']}: unknown container {src['container']!r}")
    zf = zipfile.ZipFile(path)
    infos = zf.infolist()
    if len(infos) != 1:
        fail(f"{src['month']}: zip has {len(infos)} members, expected exactly 1")
    info = infos[0]
    if info.filename != src["zip_member"]:
        fail(f"{src['month']}: zip member {info.filename!r} != pinned {src['zip_member']!r}")
    if info.file_size != src["zip_member_size"]:
        fail(f"{src['month']}: zip member size {info.file_size} != pinned {src['zip_member_size']}")
    if f"{info.CRC:08x}" != src["zip_member_crc32"]:
        fail(f"{src['month']}: zip member CRC {info.CRC:08x} != pinned {src['zip_member_crc32']}")
    if not info.filename.lower().endswith(".csv"):
        fail(f"{src['month']}: zip member is not a .csv")
    member = zf.open(info)  # reading to EOF checks the CRC32
    return member, [member, zf]


# --------------------------------------------------------------------------
# check-package / validate-download


def cmd_check_package(args) -> None:
    doc = json.loads(Path(args.json).read_text(encoding="utf-8"))
    if doc.get("success") is not True:
        fail("package_show success != true")
    res = doc["result"]
    if res.get("id") != PACKAGE_ID:
        fail(f"package id {res.get('id')!r} != {PACKAGE_ID}")
    if res.get("license_title") != EXPECTED_LICENSE_TITLE or res.get("license_id") != EXPECTED_LICENSE_ID:
        fail(f"licence changed: license_id={res.get('license_id')!r} license_title={res.get('license_title')!r}")
    by_id = {r["id"]: r for r in res.get("resources", [])}
    for src in load_sources():
        r = by_id.get(src["resource_id"])
        if r is None:
            fail(f"{src['month']}: resource {src['resource_id']} no longer listed in package_show")
        if r.get("url") != src["url"]:
            fail(f"{src['month']}: resource URL changed: {r.get('url')!r}")
    log(f"package_show ok: license_title={res['license_title']!r} license_id={res['license_id']!r} "
        f"license_url={res.get('license_url')!r} resources={len(by_id)} pinned={len(load_sources())} "
        f"metadata_modified={res.get('metadata_modified')}")


def cmd_validate_download(args) -> None:
    srcs = {s["month"]: s for s in load_sources()}
    src = srcs.get(args.month) or fail(f"unknown month {args.month}")
    path = Path(args.file)
    size = path.stat().st_size
    if size != src["size_bytes"]:
        fail(f"{args.month}: size {size} != pinned {src['size_bytes']}")
    md5 = md5_file(path)
    if md5 != src["etag_md5"]:
        fail(f"{args.month}: MD5 {md5} != pinned R2 ETag {src['etag_md5']}")
    if args.quick:
        log(f"validate quick ok month={args.month} size={size} md5={md5}")
        return
    fh, closers = open_member_binary(path, src)
    try:
        header = fh.readline().rstrip(b"\r\n")
        if header != b"dtm,f":
            fail(f"{args.month}: header {header[:40]!r} != b'dtm,f'")
        rows = 0
        for line in fh:
            line = line.rstrip(b"\r\n")
            if not line:
                continue
            if line.count(b",") != 1:
                fail(f"{args.month}: data row {rows + 1} has {line.count(b',')} commas: {line[:60]!r}")
            rows += 1
    finally:
        for c in closers:
            c.close()
    if rows < MIN_DATA_ROWS:
        fail(f"{args.month}: only {rows} data rows (< {MIN_DATA_ROWS})")
    log(f"validate ok month={args.month} size={size} md5={md5} container={src['container']} data_rows={rows}")


# --------------------------------------------------------------------------
# build (fast path)

_ORD_CACHE: dict[bytes, int] = {}


def _ordinal(key: bytes, y: int, m: int, d: int) -> int:
    o = _ORD_CACHE.get(key)
    if o is None:
        o = dt.date(y, m, d).toordinal()
        _ORD_CACHE[key] = o
    return o


def fast_ts(ts: bytes, fmt: str) -> tuple[int, bytes]:
    """Return (seconds, day key) for one timestamp; offsets are applied."""
    if fmt == "iso_gmt" or fmt == "iso_offset":
        if fmt == "iso_gmt":
            if len(ts) != 19:
                raise ValueError("bad iso_gmt length")
            off = 0
        else:
            if len(ts) != 25 or ts[19:20] != b" " or ts[20:21] not in (b"+", b"-"):
                raise ValueError("bad iso_offset form")
            off = int(ts[21:23]) * 3600 + int(ts[23:25]) * 60
            if ts[20:21] == b"-":
                off = -off
        if ts[4:5] != b"-" or ts[7:8] != b"-" or ts[10:11] != b" " or ts[13:14] != b":" or ts[16:17] != b":":
            raise ValueError("bad iso separators")
        day = ts[0:10]
        o = _ORD_CACHE.get(day)
        if o is None:
            o = _ordinal(day, int(ts[0:4]), int(ts[5:7]), int(ts[8:10]))
    elif fmt == "dmy_local":
        if len(ts) != 19 or ts[2:3] != b"/" or ts[5:6] != b"/" or ts[10:11] != b" " or ts[13:14] != b":" or ts[16:17] != b":":
            raise ValueError("bad dmy form")
        off = 0
        day = ts[0:10]
        o = _ORD_CACHE.get(day)
        if o is None:
            o = _ordinal(day, int(ts[6:10]), int(ts[3:5]), int(ts[0:2]))
    else:
        raise ValueError(f"unknown timestamp format {fmt}")
    hh, mm, ss = int(ts[11:13]), int(ts[14:16]), int(ts[17:19])
    if hh > 23 or mm > 59 or ss > 59:
        raise ValueError("bad clock")
    return o * 86400 + hh * 3600 + mm * 60 + ss - off, day


def fast_value(tok: bytes) -> tuple[int, int]:
    """Return (millihertz, decimals) for a decimal token; raise on malformed."""
    ip, dot, fr = tok.partition(b".")
    if not ip or not ip.isdigit() or not ip.isascii():
        raise ValueError("bad integer part")
    if fr:
        if len(fr) > 3 or not fr.isdigit() or not fr.isascii():
            raise ValueError("bad fraction")
        return int(ip) * 1000 + int(fr + b"000"[: 3 - len(fr)]), len(fr)
    return int(ip) * 1000, 0


def month_seconds(month: str) -> int:
    y, m = map(int, month.split("-"))
    return calendar.monthrange(y, m)[1] * 86400


def finalize_stats(month: str, values: list[int], st: dict, day_counts: dict, day_fine: dict) -> dict:
    shares = [day_fine[d] / n for d, n in day_counts.items() if n >= MIN_DAY_VALUES_FOR_RULE]
    st["days"] = len(day_counts)
    st["days_ruled"] = len(shares)
    st["min_day_fine_digit_share"] = round(min(shares), 6) if shares else None
    st["values_kept"] = len(values)
    st["coverage"] = round(len(values) / month_seconds(month), 6)
    if values:
        st["value_min"] = min(values)
        st["value_max"] = max(values)
        st["distinct_values"] = len(set(values))
    reasons = []
    if not shares or min(shares) < MIN_DAY_FINE_SHARE:
        reasons.append("lattice_rule")
    if st["coverage"] < MIN_COVERAGE:
        reasons.append("coverage_rule")
    st["exclusion_reasons"] = reasons
    return st


def build_month(path: Path, src: dict) -> tuple[list[int], dict]:
    fmt = src["timestamp_format"]
    month = src["month"]
    values: list[int] = []
    append = values.append
    st = {"rows_total": 0, "dropped_missing": 0, "dropped_out_of_range": 0, "duplicate_timestamp_rows": 0,
          "gap_count": 0, "gap_missing_seconds": 0, "max_gap_seconds": 0, "decimals_hist": [0, 0, 0, 0],
          "first_timestamp": None, "last_timestamp": None}
    day_counts: dict[bytes, int] = {}
    day_fine: dict[bytes, int] = {}
    fine = set(FINE_DIGITS)
    dec = st["decimals_hist"]
    prev = None
    fh, closers = open_member_binary(path, src)
    try:
        header = fh.readline().rstrip(b"\r\n")
        if header != b"dtm,f":
            fail(f"{month}: header {header!r}")
        rows = 0
        for line in fh:
            line = line.rstrip(b"\r\n")
            if not line:
                continue
            rows += 1
            ts, comma, tok = line.partition(b",")
            if not comma or b"," in tok:
                fail(f"{month}: row {rows}: malformed line {line[:60]!r}")
            try:
                sec, day = fast_ts(ts, fmt)
            except ValueError as exc:
                fail(f"{month}: row {rows}: bad timestamp {ts!r}: {exc}")
            if st["first_timestamp"] is None:
                st["first_timestamp"] = ts.decode()
            st["last_timestamp"] = ts.decode()
            if prev is not None:
                step = sec - prev
                if step < 0:
                    fail(f"{month}: row {rows}: timestamp goes backwards ({ts!r})")
                if step == 0:
                    st["duplicate_timestamp_rows"] += 1
                elif step > 1:
                    st["gap_count"] += 1
                    st["gap_missing_seconds"] += step - 1
                    if step - 1 > st["max_gap_seconds"]:
                        st["max_gap_seconds"] = step - 1
            prev = sec
            tok = tok.strip()
            if tok.lower().decode("ascii", "replace") in MISSING_TOKENS:
                st["dropped_missing"] += 1
                continue
            try:
                v, nd = fast_value(tok)
            except ValueError as exc:
                fail(f"{month}: row {rows}: bad value {tok[:30]!r}: {exc}")
            if v < VALUE_MIN_MHZ or v > VALUE_MAX_MHZ:
                st["dropped_out_of_range"] += 1
                continue
            dec[nd] += 1
            append(v)
            day_counts[day] = day_counts.get(day, 0) + 1
            if v % 10 in fine:
                day_fine[day] = day_fine.get(day, 0) + 1
            else:
                day_fine.setdefault(day, 0)
        st["rows_total"] = rows
    finally:
        for c in closers:
            c.close()
    dropped = st["dropped_missing"] + st["dropped_out_of_range"]
    if rows == 0 or dropped / rows > MAX_DROPPED_FRACTION:
        fail(f"{month}: dropped {dropped} of {rows} rows (> {MAX_DROPPED_FRACTION:.3%})")
    return values, finalize_stats(month, values, st, day_counts, day_fine)


def to_le_u16(values: list[int]) -> bytes:
    arr = array.array("H", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def cmd_build(args) -> None:
    root = data_root(args)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows, summary = [], []
    for src in load_sources():
        path = dl / src["filename"]
        if not path.is_file():
            fail(f"missing local download {path}")
        if path.stat().st_size != src["size_bytes"]:
            fail(f"{path}: size differs from pinned {src['size_bytes']}")
        values, st = build_month(path, src)
        st.update({"month": src["month"], "source_resource_id": src["resource_id"], "source_filename": src["filename"]})
        if st["exclusion_reasons"]:
            log(f"EXCLUDED month={src['month']} reasons={st['exclusion_reasons']} stats={json.dumps(st)}")
            summary.append(st)
            continue
        raw = to_le_u16(values)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{src['month']}.bin"
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, root / rel)
        st["sample_sha256"] = hashlib.sha256(raw).hexdigest()
        summary.append(st)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(values),
            "unit": "mHz",
        }
        row.update({k: st[k] for k in INDEX_STAT_KEYS})
        index_rows.append(row)
        log(f"month={src['month']} values={len(values)} min={st['value_min']} max={st['value_max']} "
            f"distinct={st['distinct_values']} coverage={st['coverage']} gaps={st['gap_count']} "
            f"missing_s={st['gap_missing_seconds']} dup={st['duplicate_timestamp_rows']} "
            f"dropped={st['dropped_missing']}+{st['dropped_out_of_range']} fine_min={st['min_day_fine_digit_share']}")
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    agg = hashlib.sha256()
    for row in index_rows:
        agg.update(bytes.fromhex(row["sample_sha256"]))
    total = {"samples": len(index_rows), "values": sum(r["value_count"] for r in index_rows),
             "bytes": sum(r["sample_size_bytes"] for r in index_rows),
             "excluded": [s["month"] for s in summary if s["exclusion_reasons"]],
             "aggregate_sha256_of_sample_sha256s": agg.hexdigest()}
    (filt_dir / "build_summary.json").write_text(json.dumps({"total": total, "months": summary}, indent=1) + "\n")
    log(f"build total {json.dumps(total)}")


INDEX_STAT_KEYS = [
    "month", "source_resource_id", "source_filename", "sample_sha256", "value_min", "value_max",
    "distinct_values", "rows_total", "values_kept", "dropped_missing", "dropped_out_of_range",
    "duplicate_timestamp_rows", "gap_count", "gap_missing_seconds", "max_gap_seconds", "coverage",
    "days", "days_ruled", "min_day_fine_digit_share", "decimals_hist", "first_timestamp", "last_timestamp",
]


# --------------------------------------------------------------------------
# verify (independent path)

VALUE_RE = re.compile(r"[0-9]+(?:\.[0-9]{0,3})?")
UTC = dt.timezone.utc


def slow_ts(ts: str, fmt: str) -> tuple[int, str]:
    if fmt == "dmy_local":
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4}) (\d{2}:\d{2}:\d{2})", ts)
        if not m:
            raise ValueError("dmy form")
        d = dt.datetime.fromisoformat(f"{m.group(3)}-{m.group(2)}-{m.group(1)}T{m.group(4)}")
        day = ts[:10]
    elif fmt == "iso_offset":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{4}", ts):
            raise ValueError("iso_offset form")
        d = dt.datetime.fromisoformat(ts[:19] + ts[20:])
        day = ts[:10]
    elif fmt == "iso_gmt":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", ts):
            raise ValueError("iso_gmt form")
        d = dt.datetime.fromisoformat(ts)
        day = ts[:10]
    else:
        raise ValueError(fmt)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return int(d.timestamp()), day


def verify_month(path: Path, src: dict) -> tuple[bytes, dict]:
    fmt = src["timestamp_format"]
    month = src["month"]
    st = {"rows_total": 0, "dropped_missing": 0, "dropped_out_of_range": 0, "duplicate_timestamp_rows": 0,
          "gap_count": 0, "gap_missing_seconds": 0, "max_gap_seconds": 0, "decimals_hist": [0, 0, 0, 0],
          "first_timestamp": None, "last_timestamp": None}
    out = array.array("H")
    day_counts: dict[str, int] = {}
    day_fine: dict[str, int] = {}
    prev = None
    fh, closers = open_member_binary(path, src)
    try:
        text = io.TextIOWrapper(fh, encoding="ascii", newline="")
        reader = csv.reader(text)
        if next(reader) != ["dtm", "f"]:
            fail(f"{month}: header mismatch")
        for row in reader:
            if not row:
                continue
            st["rows_total"] += 1
            if len(row) != 2:
                fail(f"{month}: row {st['rows_total']} has {len(row)} fields")
            ts, tok = row
            sec, day = slow_ts(ts, fmt)
            if st["first_timestamp"] is None:
                st["first_timestamp"] = ts
            st["last_timestamp"] = ts
            if prev is not None:
                step = sec - prev
                if step < 0:
                    fail(f"{month}: backwards timestamp {ts}")
                if step == 0:
                    st["duplicate_timestamp_rows"] += 1
                elif step > 1:
                    st["gap_count"] += 1
                    st["gap_missing_seconds"] += step - 1
                    st["max_gap_seconds"] = max(st["max_gap_seconds"], step - 1)
            prev = sec
            tok = tok.strip()
            if tok.lower() in MISSING_TOKENS:
                st["dropped_missing"] += 1
                continue
            if not VALUE_RE.fullmatch(tok):
                fail(f"{month}: malformed value {tok[:30]!r}")
            dval = Decimal(tok)
            exp = dval.as_tuple().exponent
            if exp < -3:
                fail(f"{month}: more than 3 decimals in {tok!r}")
            scaled = dval * 1000
            if scaled != scaled.to_integral_value():
                fail(f"{month}: {tok!r} is not integral in mHz")
            v = int(scaled)
            if not (VALUE_MIN_MHZ <= v <= VALUE_MAX_MHZ):
                st["dropped_out_of_range"] += 1
                continue
            st["decimals_hist"][min(3, max(0, -exp))] += 1
            out.append(v)
            day_counts[day] = day_counts.get(day, 0) + 1
            day_fine[day] = day_fine.get(day, 0) + (1 if v % 10 in FINE_DIGITS else 0)
    finally:
        for c in closers:
            c.close()
    rows = st["rows_total"]
    dropped = st["dropped_missing"] + st["dropped_out_of_range"]
    if rows == 0 or dropped / rows > MAX_DROPPED_FRACTION:
        fail(f"{month}: dropped {dropped} of {rows}")
    values = out.tolist()
    st = finalize_stats(month, values, st, day_counts, day_fine)
    raw = struct.pack(f"<{len(values)}H", *values)  # explicit little-endian, independent of array
    return raw, st


def cmd_verify(args) -> None:
    root = data_root(args)
    dl = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((RECIPE_DIR / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series with the expected id")
    series = series[0]
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_month = {}
    for r in rows:
        if r["month"] in by_month:
            fail(f"duplicate index month {r['month']}")
        by_month[r["month"]] = r
    sample_files = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if sample_files != sorted(f"{m}.bin" for m in by_month):
        fail(f"sample directory {sample_files} does not match the index")
    hashes = set()
    srcs = load_sources()
    for src in srcs:
        path = dl / src["filename"]
        if path.stat().st_size != src["size_bytes"]:
            fail(f"{src['month']}: local download size changed")
        raw, st = verify_month(path, src)
        r = by_month.get(src["month"])
        if st["exclusion_reasons"]:
            if r is not None:
                fail(f"{src['month']}: indexed but fails month rules {st['exclusion_reasons']}")
            log(f"month={src['month']} excluded (agrees with build): {st['exclusion_reasons']}")
            continue
        if r is None:
            fail(f"{src['month']}: passes the month rules but is not indexed")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{src['month']}.bin",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(raw), "value_count": len(raw) // 2, "unit": "mHz", "month": src["month"],
            "source_resource_id": src["resource_id"], "source_filename": src["filename"],
            "sample_sha256": hashlib.sha256(raw).hexdigest(),
        }
        for k in INDEX_STAT_KEYS:
            if k not in expect:
                expect[k] = st[k]
        for k, v in expect.items():
            if r.get(k) != v:
                fail(f"{src['month']}: index field {k}={r.get(k)!r} but re-derived {v!r}")
        on_disk = (root / r["sample_path"]).read_bytes()
        if on_disk != raw:
            fail(f"{src['month']}: sample bytes differ from the independent re-derivation")
        # stored-dtype min/max cross-check
        stored = array.array("H")
        stored.frombytes(on_disk)
        if sys.byteorder != "little":
            stored.byteswap()
        if min(stored) != r["value_min"] or max(stored) != r["value_max"]:
            fail(f"{src['month']}: stored min/max mismatch")
        if st["distinct_values"] < MIN_DISTINCT or st["value_max"] - st["value_min"] < MIN_RANGE_MHZ:
            fail(f"{src['month']}: degenerate sample (distinct={st['distinct_values']}, "
                 f"range={st['value_max'] - st['value_min']} mHz)")
        if r["sample_sha256"] in hashes:
            fail(f"{src['month']}: byte-identical to another sample")
        hashes.add(r["sample_sha256"])
        log(f"verified month={src['month']} values={r['value_count']} min={r['value_min']} max={r['value_max']} "
            f"distinct={r['distinct_values']} coverage={r['coverage']} fine_min={r['min_day_fine_digit_share']}")
    extra = set(by_month) - {s["month"] for s in srcs}
    if extra:
        fail(f"index has months not pinned in sources.tsv: {sorted(extra)}")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        fail(f"manifest scope sample_count={series.get('sample_count')} total_size_bytes={series.get('total_size_bytes')} "
             f"!= realized {len(rows)} / {total_bytes}")
    log(f"verify ok samples={len(rows)} values={sum(r['value_count'] for r in rows)} bytes={total_bytes}")


# --------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-package")
    p.add_argument("--json", required=True)
    p = sub.add_parser("validate-download")
    p.add_argument("--month", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--quick", action="store_true")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", default=".data")
    args = ap.parse_args()
    {"check-package": cmd_check_package, "validate-download": cmd_validate_download,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
