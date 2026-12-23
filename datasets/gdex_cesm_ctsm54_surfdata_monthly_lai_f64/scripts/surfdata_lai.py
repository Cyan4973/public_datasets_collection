#!/usr/bin/env python3
"""Helper for gdex_cesm_ctsm54_surfdata_monthly_lai_f64.

Subcommands
  selftest     synthetic CDF-5 surfdata-like file: header parse, record
               layout, slab planning, slab slicing, build conversion and the
               independent verify conversion
  check-http   validate a curl --dump-header file: final status 206 and the
               exact Content-Range start-end/total
  check-head   parse every fetched header prefix, check it against the pins
               in selection.tsv and write the per-month slab range plan
  check-slabs  decode every fetched slab and check sizes, values, zero share,
               distinctness and (when pinned) the payload sha256
  build        emit one little-endian float64 sample per grid + index
  verify       independent re-derivation of every sample and index row

Only the Python standard library is used. Network I/O is done by curl in
download.sh; this script only reads local files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf5  # noqa: E402

DATASET_ID = "gdex_cesm_ctsm54_surfdata_monthly_lai_f64"
SERIES_ID = "ctsm54_surfdata_monthly_lai_f64"
VARIABLE = "MONTHLY_LAI"
NUM_MONTHS = 12
PFT_SLABS = 17  # fetched lsmpft 0..16: bare ground + 14 natural PFTs + 2 generic C3 crops
# Emitted lsmpft 1..15: 14 natural PFTs + generic C3 rainfed crop. lsmpft 0
# (bare ground) is identically zero and lsmpft 16 (C3 irrigated) is a
# byte-for-byte copy of lsmpft 15 in the source; both properties are checked
# (fatal) before they are dropped, so nothing informative is discarded.
OUT_FIRST, OUT_LAST = 1, 15
OUT_SLABS = OUT_LAST - OUT_FIRST + 1
NATPFT = 15
EXPECTED_VERSION = "alpha-ctsm5.4.CMIP7.14.ctsm5.3.079"
EXPECTED_LAI_RAW = "mksrf_pftlai_clm6_histLUH3_2005_c251012.nc"
EXPECTED_VEG_RAW = "mksrf_landuse_clm6_histLUH3_2000.c251012.nc"
VALUE_MIN, VALUE_MAX = 0.0, 20.0  # LAI m2/m2 decode-garbage guard (observed max 7.0)
MAX_ZERO_SHARE = 0.80
MIN_SAMPLE_MAX = 1.0
STAT_STRIDE = 16  # subsample stride for distinct/f32-exact diagnostics
HEAD_BYTES = 65536

COLUMNS = ["ordinal", "grid", "grid_family", "file", "file_size", "lsmpft", "ncell",
           "spatial_dims", "lai_begin", "recsize", "input_grid_dataset", "payload_sha256"]


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def read_selection(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    if not lines or lines[0].split("\t") != COLUMNS:
        fail(f"{path}: unexpected header {lines[:1]}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != len(COLUMNS):
            fail(f"{path}: bad row {line!r}")
        row = dict(zip(COLUMNS, parts))
        for key in ("ordinal", "file_size", "lsmpft", "ncell", "lai_begin", "recsize"):
            row[key] = int(row[key])
        rows.append(row)
    grids = [r["grid"] for r in rows]
    if len(set(grids)) != len(grids):
        fail("duplicate grid in selection")
    if [r["ordinal"] for r in rows] != list(range(len(rows))):
        fail("ordinals must be 0..n-1")
    return rows


def slab_bytes(row: dict) -> int:
    return PFT_SLABS * row["ncell"] * 8


def head_path(download_dir: Path, row: dict) -> Path:
    return download_dir / "heads" / f"{row['file']}.head"


def slab_path(download_dir: Path, row: dict, month: int) -> Path:
    return download_dir / "slabs" / f"{row['file']}.m{month + 1:02d}.be"


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['ordinal']:02d}_{row['grid']}.f64le.bin"


# ---------------------------------------------------------------------------
# Header validation


def validate_header(header: cdf5.Header, row: dict) -> list[tuple[int, int, int]]:
    """Check one parsed header against its pins; return [(month, start, end)]."""
    name = row["file"]
    if header.version != 5:
        fail(f"{name}: expected CDF-5, got CDF-{header.version}")
    if header.numrecs != NUM_MONTHS:
        fail(f"{name}: numrecs {header.numrecs} != {NUM_MONTHS}")
    if header.dim("time").length != 0:
        fail(f"{name}: time is not the record dimension")
    lsmpft = header.dim("lsmpft").length
    if lsmpft != row["lsmpft"] or lsmpft not in (17, 79):
        fail(f"{name}: lsmpft {lsmpft} (pinned {row['lsmpft']}, allowed 17/79)")
    if header.dim("natpft").length != NATPFT:
        fail(f"{name}: natpft {header.dim('natpft').length} != {NATPFT}")
    if header.dim("cft").length != lsmpft - NATPFT:
        fail(f"{name}: cft {header.dim('cft').length} != lsmpft - natpft")
    gattrs = header.gattrs
    for key, want in (("Version", EXPECTED_VERSION), ("lai_raw_data_file_name", EXPECTED_LAI_RAW),
                      ("Vegetation_type_raw_data_filename", EXPECTED_VEG_RAW),
                      ("Input_grid_dataset", row["input_grid_dataset"])):
        if gattrs.get(key) != want:
            fail(f"{name}: global attribute {key}={gattrs.get(key)!r} != {want!r}")
    var = header.var(VARIABLE)
    if var.nc_type != cdf5.NC_DOUBLE:
        fail(f"{name}: {VARIABLE} is {var.type_name}, not NC_DOUBLE")
    if not var.is_record:
        fail(f"{name}: {VARIABLE} is not a record variable")
    dim_names = [header.dims[d].name for d in var.dimids]
    if dim_names[:2] != ["time", "lsmpft"]:
        fail(f"{name}: {VARIABLE} dims {dim_names}")
    spatial = ",".join(f"{header.dims[d].name}={header.dims[d].length}" for d in var.dimids[2:])
    if spatial != row["spatial_dims"]:
        fail(f"{name}: spatial dims {spatial} != pinned {row['spatial_dims']}")
    ncell = 1
    for d in var.dimids[2:]:
        ncell *= header.dims[d].length
    if ncell != row["ncell"] or ncell <= 0:
        fail(f"{name}: ncell {ncell} != pinned {row['ncell']}")
    if var.attrs.get("long_name") != "monthly leaf area index" or var.attrs.get("units") != "unitless":
        fail(f"{name}: unexpected {VARIABLE} attributes {var.attrs}")
    for key in ("_FillValue", "missing_value", "scale_factor", "add_offset"):
        if key in var.attrs:
            fail(f"{name}: {VARIABLE} unexpectedly carries {key}")
    if var.vsize != lsmpft * ncell * 8:
        fail(f"{name}: vsize {var.vsize} != lsmpft*ncell*8")
    if var.begin != row["lai_begin"]:
        fail(f"{name}: begin {var.begin} != pinned {row['lai_begin']}")
    recs = header.record_vars()
    if len(recs) < 2:
        fail(f"{name}: expected several record variables")
    recsize = header.recsize()
    if recsize != row["recsize"]:
        fail(f"{name}: recsize {recsize} != pinned {row['recsize']}")
    first_rec_begin = min(v.begin for v in recs)
    cursor = first_rec_begin
    for v in recs:  # record variables must tile one record contiguously, in header order
        if v.begin != cursor:
            fail(f"{name}: record variable {v.name} begins at {v.begin}, expected {cursor}")
        cursor += v.vsize
    if first_rec_begin + NUM_MONTHS * recsize != row["file_size"]:
        fail(f"{name}: record section end {first_rec_begin + NUM_MONTHS * recsize} != file size {row['file_size']}")
    if header.header_end > HEAD_BYTES:
        fail(f"{name}: header ({header.header_end} bytes) larger than fetched prefix")
    plan = []
    for month in range(NUM_MONTHS):
        start = var.begin + month * recsize
        end = start + PFT_SLABS * ncell * 8 - 1
        plan.append((month, start, end))
    return plan


def cmd_check_head(args) -> None:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    out_lines = ["file\tmonth\tstart\tend"]
    for row in rows:
        data = head_path(download_dir, row).read_bytes()
        if len(data) != HEAD_BYTES:
            fail(f"{row['file']}: header prefix has {len(data)} bytes")
        plan = validate_header(cdf5.parse_header(data), row)
        for month, start, end in plan:
            out_lines.append(f"{row['file']}\t{month + 1}\t{start}\t{end}")
        print(f"header ok: {row['grid']} lsmpft={row['lsmpft']} ncell={row['ncell']} "
              f"begin={row['lai_begin']} recsize={row['recsize']}")
    tmp = Path(args.plan + ".tmp")
    tmp.write_text("\n".join(out_lines) + "\n")
    tmp.replace(args.plan)
    print(f"plan written: {len(out_lines) - 1} ranges, "
          f"{sum(NUM_MONTHS * slab_bytes(r) for r in rows)} payload bytes")


# ---------------------------------------------------------------------------
# HTTP header-dump validation


def parse_http_dump(text: str) -> tuple[int, dict]:
    blocks = re.split(r"\r?\n\r?\n", text.strip())
    blocks = [b for b in blocks if b.startswith("HTTP/")]
    if not blocks:
        fail("no HTTP response block in header dump")
    lines = blocks[-1].splitlines()
    status = int(lines[0].split()[1])
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    return status, headers


def check_http(text: str, start: int, end: int, total: int) -> None:
    status, headers = parse_http_dump(text)
    if status != 206:
        fail(f"HTTP status {status}, expected 206")
    want = f"bytes {start}-{end}/{total}"
    if headers.get("content-range") != want:
        fail(f"Content-Range {headers.get('content-range')!r} != {want!r}")


def cmd_check_http(args) -> None:
    check_http(Path(args.hdr).read_text(errors="replace"), args.start, args.end, args.total)


# ---------------------------------------------------------------------------
# Payload statistics


def be_to_le_array(raw: bytes) -> array:
    values = array("d")
    values.frombytes(raw)
    if sys.byteorder == "little":
        values.byteswap()
    return values


def sample_stats(values: array, ncell: int, slabs: int) -> dict:
    n = len(values)
    if n != NUM_MONTHS * slabs * ncell:
        fail(f"value count {n} != 12*{slabs}*{ncell}")
    for value in (min(values), max(values)):
        if not math.isfinite(value):
            fail("non-finite value")
    vmin, vmax = min(values), max(values)
    zero_count = values.count(0.0)
    per_month = slabs * ncell
    month_max = [max(values[m * per_month:(m + 1) * per_month]) for m in range(NUM_MONTHS)]
    sub = values[::STAT_STRIDE]
    nonzero_sub = [v for v in sub if v != 0.0]
    f32_exact = sum(1 for v in nonzero_sub if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    return {
        "value_count": n,
        "min": vmin,
        "max": vmax,
        "zero_count": zero_count,
        "zero_share": zero_count / n,
        "month_max_min": min(month_max),
        "stride_nonzero_distinct_share": (len(set(nonzero_sub)) / len(nonzero_sub)) if nonzero_sub else 0.0,
        "stride_nonzero_f32_exact_share": (f32_exact / len(nonzero_sub)) if nonzero_sub else 0.0,
    }


def check_stats(name: str, stats: dict) -> None:
    if not (stats["min"] >= VALUE_MIN and stats["max"] <= VALUE_MAX):
        fail(f"{name}: values outside [{VALUE_MIN}, {VALUE_MAX}]: min {stats['min']} max {stats['max']}")
    if stats["min"] == stats["max"]:
        fail(f"{name}: constant sample")
    if stats["max"] < MIN_SAMPLE_MAX:
        fail(f"{name}: implausibly small maximum LAI {stats['max']}")
    if stats["month_max_min"] <= 0.0:
        fail(f"{name}: some month is all zeros")
    if stats["zero_share"] > MAX_ZERO_SHARE:
        fail(f"{name}: zero share {stats['zero_share']:.4f} > {MAX_ZERO_SHARE}")


def read_be_payload(download_dir: Path, row: dict) -> bytes:
    parts = []
    for month in range(NUM_MONTHS):
        path = slab_path(download_dir, row, month)
        raw = path.read_bytes()
        if len(raw) != slab_bytes(row):
            fail(f"{path.name}: {len(raw)} bytes, expected {slab_bytes(row)}")
        parts.append(raw)
    return b"".join(parts)


def trim_payload(name: str, payload: bytes, ncell: int) -> bytes:
    """Check slab 0 is all +0.0 and slab 16 == slab 15 per month; return slabs 1..15 (big-endian)."""
    slab = ncell * 8
    month_bytes = PFT_SLABS * slab
    if len(payload) != NUM_MONTHS * month_bytes:
        fail(f"{name}: payload size {len(payload)} != {NUM_MONTHS * month_bytes}")
    zero_slab = bytes(slab)
    parts = []
    for month in range(NUM_MONTHS):
        base = month * month_bytes
        if payload[base:base + slab] != zero_slab:
            fail(f"{name}: month {month + 1} lsmpft 0 (bare ground) is not identically zero; trim rule invalid")
        if payload[base + 15 * slab:base + 16 * slab] != payload[base + 16 * slab:base + 17 * slab]:
            fail(f"{name}: month {month + 1} lsmpft 16 differs from lsmpft 15; trim rule invalid")
        parts.append(payload[base + OUT_FIRST * slab:base + (OUT_LAST + 1) * slab])
    return b"".join(parts)


def cmd_check_slabs(args) -> None:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    seen: dict[str, str] = {}
    lines = ["grid\tvalue_count\tzero_share\tmin\tmax\tpayload_sha256"]
    for row in rows:
        payload = read_be_payload(download_dir, row)
        digest = hashlib.sha256(payload).hexdigest()
        if row["payload_sha256"] and row["payload_sha256"] != digest:
            fail(f"{row['grid']}: payload sha256 {digest} != pinned {row['payload_sha256']}")
        if digest in seen:
            fail(f"{row['grid']}: payload identical to {seen[digest]}")
        seen[digest] = row["grid"]
        stats = sample_stats(be_to_le_array(payload), row["ncell"], PFT_SLABS)
        check_stats(row["grid"], stats)
        lines.append(f"{row['grid']}\t{stats['value_count']}\t{stats['zero_share']:.4f}\t"
                     f"{stats['min']!r}\t{stats['max']!r}\t{digest}")
        print(f"payload ok: {row['grid']} values={stats['value_count']} zero_share={stats['zero_share']:.4f} "
              f"max={stats['max']!r} sha256={digest}")
    out = Path(args.report)
    out.write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Build


def cmd_build(args) -> None:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for directory in (sample_dir, index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*"):
        stale.unlink()
    index_rows = []
    seen: dict[str, str] = {}
    for row in rows:
        header = cdf5.parse_header(head_path(download_dir, row).read_bytes())
        validate_header(header, row)
        payload = read_be_payload(download_dir, row)
        digest_be = hashlib.sha256(payload).hexdigest()
        if row["payload_sha256"] and row["payload_sha256"] != digest_be:
            fail(f"{row['grid']}: payload sha256 {digest_be} != pinned {row['payload_sha256']}")
        values = be_to_le_array(trim_payload(row["grid"], payload, row["ncell"]))
        del payload
        stats = sample_stats(values, row["ncell"], OUT_SLABS)
        check_stats(row["grid"], stats)
        out_bytes = values.tobytes() if sys.byteorder == "little" else _swap(values)
        digest = hashlib.sha256(out_bytes).hexdigest()
        if digest in seen:
            fail(f"{row['grid']}: sample identical to {seen[digest]}")
        seen[digest] = row["grid"]
        rel = sample_rel(row)
        path = data_root / rel
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(out_bytes)
        tmp.replace(path)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(out_bytes),
            "value_count": stats["value_count"],
            "shape": [NUM_MONTHS, OUT_SLABS, row["ncell"]],
            "axes": ["month", "lsmpft", "gridcell"],
            "lsmpft_range": [OUT_FIRST, OUT_LAST],
            "grid": row["grid"],
            "grid_family": row["grid_family"],
            "spatial_dims": row["spatial_dims"],
            "source_file": row["file"],
            "source_lsmpft": row["lsmpft"],
            "source_payload_sha256": digest_be,
            "sha256": digest,
            "min": stats["min"],
            "max": stats["max"],
            "zero_count": stats["zero_count"],
            "zero_share": round(stats["zero_share"], 6),
            "stride_nonzero_distinct_share": round(stats["stride_nonzero_distinct_share"], 6),
            "stride_nonzero_f32_exact_share": round(stats["stride_nonzero_f32_exact_share"], 6),
        })
        print(f"sample {rel}: {stats['value_count']} values, {len(out_bytes)} bytes, "
              f"zero_share={stats['zero_share']:.4f}, max={stats['max']!r}, "
              f"nonzero distinct~{stats['stride_nonzero_distinct_share']:.3f}, "
              f"nonzero f32-exact~{stats['stride_nonzero_f32_exact_share']:.3f}")
    index_path = index_dir / "samples.jsonl"
    tmp = index_path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows))
    tmp.replace(index_path)
    summary = {
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "zero_share_overall": sum(r["zero_count"] for r in index_rows) / sum(r["value_count"] for r in index_rows),
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


def _swap(values: array) -> bytes:
    copy = array("d", values)
    copy.byteswap()
    return copy.tobytes()


# ---------------------------------------------------------------------------
# Verify (independent path: struct big-endian unpack -> struct little-endian
# pack per month slab; stats recomputed from Python floats)


def read_manifest(path: Path) -> dict:
    import tomllib
    with open(path, "rb") as handle:
        return tomllib.load(handle)


def cmd_verify(args) -> None:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    manifest = read_manifest(Path(args.manifest))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]
    for key, want in (("role", "primary"), ("numeric_kind", "float"), ("bit_width", 64), ("endianness", "little")):
        if series.get(key) != want:
            fail(f"manifest series {key}={series.get(key)!r} != {want!r}")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(index_rows) != len(rows):
        fail(f"index has {len(index_rows)} rows, selection {len(rows)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r)).name for r in rows)
    if on_disk != expected_names:
        fail(f"sample directory contents {on_disk} != expected {expected_names}")
    digests: dict[str, str] = {}
    total_bytes = 0
    total_values = 0
    zero_total = 0
    for row, entry in zip(rows, index_rows):
        name = row["grid"]
        header = cdf5.parse_header(head_path(download_dir, row).read_bytes())
        plan = validate_header(header, row)
        rel = sample_rel(row)
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
        }
        for key, want in expect.items():
            if entry.get(key) != want:
                fail(f"{name}: index {key}={entry.get(key)!r} != {want!r}")
        sample = (data_root / rel).read_bytes()
        ncell = row["ncell"]
        per_month = OUT_SLABS * ncell
        n = NUM_MONTHS * per_month
        if len(sample) != n * 8 or entry["sample_size_bytes"] != len(sample) or entry["value_count"] != n:
            fail(f"{name}: size/value_count mismatch")
        vmin, vmax, zeros = math.inf, -math.inf, 0
        for month, start, end in plan:
            raw = slab_path(download_dir, row, month).read_bytes()
            if len(raw) != end - start + 1:
                fail(f"{name}: month {month + 1} slab size {len(raw)} != planned {end - start + 1}")
            bare = struct.unpack(f">{ncell}d", raw[:ncell * 8])
            if any(v != 0.0 or math.copysign(1.0, v) < 0 for v in bare):
                fail(f"{name}: month {month + 1} lsmpft 0 not identically +0.0")
            if struct.unpack(f">{ncell}d", raw[15 * ncell * 8:16 * ncell * 8]) != \
                    struct.unpack(f">{ncell}d", raw[16 * ncell * 8:17 * ncell * 8]):
                fail(f"{name}: month {month + 1} lsmpft 16 != lsmpft 15")
            be_values = struct.unpack(f">{per_month}d", raw[OUT_FIRST * ncell * 8:(OUT_LAST + 1) * ncell * 8])
            chunk = sample[month * per_month * 8:(month + 1) * per_month * 8]
            if struct.pack(f"<{per_month}d", *be_values) != chunk:
                fail(f"{name}: month {month + 1} bytes differ from independent re-derivation")
            for value in be_values:
                if value != value or value in (math.inf, -math.inf):
                    fail(f"{name}: non-finite value")
            mmax = max(be_values)
            if mmax <= 0.0:
                fail(f"{name}: month {month + 1} all zero")
            vmin = min(vmin, min(be_values))
            vmax = max(vmax, mmax)
            zeros += be_values.count(0.0)
        if vmin != entry["min"] or vmax != entry["max"] or zeros != entry["zero_count"]:
            fail(f"{name}: index stats differ (min {vmin} max {vmax} zeros {zeros})")
        if not (vmin >= VALUE_MIN and vmax <= VALUE_MAX) or vmin == vmax or vmax < MIN_SAMPLE_MAX:
            fail(f"{name}: degenerate or out-of-range sample (min {vmin} max {vmax})")
        if zeros / n > MAX_ZERO_SHARE:
            fail(f"{name}: zero share {zeros / n:.4f} > {MAX_ZERO_SHARE}")
        digest = hashlib.sha256(sample).hexdigest()
        if entry.get("sha256") != digest:
            fail(f"{name}: index sha256 mismatch")
        if digest in digests:
            fail(f"{name}: sample identical to {digests[digest]}")
        digests[digest] = name
        total_bytes += len(sample)
        total_values += n
        zero_total += zeros
        print(f"verified {rel}: {n} values zero_share={zeros / n:.4f} min={vmin!r} max={vmax!r}")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    values_sorted = sorted(r["value_count"] for r in index_rows)
    median = values_sorted[len(values_sorted) // 2]
    if total_values < 10_000 or median < 1_000:
        fail("below acceptance floor")
    print(f"verify ok: {len(rows)} samples, {total_values} values, {total_bytes} bytes, "
          f"overall zero share {zero_total / total_values:.4f}")


# ---------------------------------------------------------------------------
# Self-test


def cmd_selftest(_args) -> None:
    import random
    rng = random.Random(20251022)
    for lsmpft, spatial in ((79, [("lsmlat", 3), ("lsmlon", 4)]), (17, [("gridcell", 5)])):
        ncell = 1
        for _, length in spatial:
            ncell *= length
        dims = [("time", 0)] + spatial + [("lsmpft", lsmpft), ("natpft", NATPFT), ("cft", lsmpft - NATPFT), ("odd", 3)]
        spatial_names = [n for n, _ in spatial]
        lai = []  # lai[month] = list of lsmpft*ncell values
        for _month in range(NUM_MONTHS):
            vals = []
            for k in range(lsmpft * ncell):
                vals.append(0.0 if rng.random() < 0.5 else round(rng.uniform(0.01, 7.0), rng.choice([3, 17])))
            vals[ncell] = 1.5  # keep every month non-zero (lsmpft 1)
            vals[:ncell] = [0.0] * ncell  # bare ground identically zero, as in the source
            vals[16 * ncell:17 * ncell] = vals[15 * ncell:16 * ncell]  # irrigated == rainfed C3 crop
            lai.append(vals)
        sai = [[v * 0.25 for v in month] for month in lai]
        odd = [struct.pack(">3h", m, -m, 7) for m in range(NUM_MONTHS)]  # 6 bytes -> vsize 8 (padding)
        gattrs = [("Version", 2, EXPECTED_VERSION), ("lai_raw_data_file_name", 2, EXPECTED_LAI_RAW),
                  ("Vegetation_type_raw_data_filename", 2, EXPECTED_VEG_RAW),
                  ("Input_grid_dataset", 2, "synthetic_ESMFmesh.nc")]
        variables = [
            ("PCT_NAT_PFT", ["natpft"] + spatial_names, [], 6,
             struct.pack(f">{NATPFT * ncell}d", *[float(i) for i in range(NATPFT * ncell)])),
            ("MONTHLY_LAI", ["time", "lsmpft"] + spatial_names,
             [("long_name", 2, "monthly leaf area index"), ("units", 2, "unitless")], 6,
             [struct.pack(f">{len(m)}d", *m) for m in lai]),
            ("ODD_SHORT", ["time", "odd"], [], 3, odd),
            ("MONTHLY_SAI", ["time", "lsmpft"] + spatial_names, [], 6,
             [struct.pack(f">{len(m)}d", *m) for m in sai]),
            ("time", ["time"], [], 4, [struct.pack(">i", m + 1) for m in range(NUM_MONTHS)]),
        ]
        blob = cdf5.write_synthetic(5, dims, gattrs, variables, numrecs=NUM_MONTHS)
        header = cdf5.parse_header(blob)
        var = header.var(VARIABLE)
        recsize = 2 * lsmpft * ncell * 8 + 8 + 4
        assert header.recsize() == recsize, (header.recsize(), recsize)
        assert header.var("ODD_SHORT").vsize == 8
        row = {
            "ordinal": 0, "grid": "synthetic", "grid_family": "synthetic", "file": "synthetic.nc",
            "file_size": len(blob), "lsmpft": lsmpft, "ncell": ncell,
            "spatial_dims": ",".join(f"{n}={l}" for n, l in spatial), "lai_begin": var.begin,
            "recsize": recsize, "input_grid_dataset": "synthetic_ESMFmesh.nc", "payload_sha256": "",
        }
        plan = validate_header(header, row)
        slabs = [blob[s:e + 1] for _, s, e in plan]
        expected = []
        for month in range(NUM_MONTHS):
            expected.extend(lai[month][OUT_FIRST * ncell:(OUT_LAST + 1) * ncell])
            # the planned range must start exactly at the month's MONTHLY_LAI record
            assert len(slabs[month]) == PFT_SLABS * ncell * 8
            assert struct.unpack(">d", slabs[month][ncell * 8:ncell * 8 + 8])[0] == lai[month][ncell]
        payload = b"".join(slabs)
        values = be_to_le_array(trim_payload("synthetic", payload, ncell))
        assert list(values) == expected, "build conversion mismatch"
        out = values.tobytes() if sys.byteorder == "little" else _swap(values)
        k = OUT_SLABS * ncell
        indep = b"".join(struct.pack(f"<{k}d", *struct.unpack(f">{k}d", s[OUT_FIRST * ncell * 8:(OUT_LAST + 1) * ncell * 8]))
                         for s in slabs)
        assert out == indep, "verify conversion mismatch"
        stats = sample_stats(values, ncell, OUT_SLABS)
        assert stats["zero_count"] == expected.count(0.0)
        # trim-rule guards: nonzero bare ground or differing crop slabs must be fatal
        for offset in (5 * PFT_SLABS * ncell * 8, 5 * PFT_SLABS * ncell * 8 + 16 * ncell * 8):
            tampered = bytearray(payload)
            tampered[offset:offset + 8] = struct.pack(">d", 2.5)
            try:
                trim_payload("synthetic", bytes(tampered), ncell)
            except SystemExit:
                pass
            else:
                raise AssertionError("trim-rule violation not detected")
        # tampering checks
        bad = dict(row, recsize=recsize + 4)
        try:
            validate_header(header, bad)
        except SystemExit:
            pass
        else:
            raise AssertionError("recsize pin mismatch not detected")
        try:
            validate_header(cdf5.parse_header(blob.replace(b"monthly leaf area index", b"monthly stem area index")), row)
        except SystemExit:
            pass
        else:
            raise AssertionError("attribute mismatch not detected")
    dump = ("HTTP/1.1 200 Connection established\r\nVia: proxy\r\n\r\n"
            "HTTP/2 206 \r\ncontent-range: bytes 10-19/100\r\ncontent-length: 10\r\n\r\n")
    check_http(dump, 10, 19, 100)
    for bad_dump in (dump.replace("206", "200"), dump.replace("10-19/100", "10-19/101")):
        try:
            check_http(bad_dump, 10, 19, 100)
        except SystemExit:
            continue
        raise AssertionError("bad HTTP dump accepted")
    print("selftest ok: CDF-5 record layout, slab plan, trim rule, conversion, HTTP checks")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-http")
    p.add_argument("--hdr", required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--total", type=int, required=True)
    p = sub.add_parser("check-head")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("check-slabs")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--report", required=True)
    p = sub.add_parser("build")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p = sub.add_parser("verify")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    args = parser.parse_args()
    {"selftest": cmd_selftest, "check-http": cmd_check_http, "check-head": cmd_check_head,
     "check-slabs": cmd_check_slabs, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
