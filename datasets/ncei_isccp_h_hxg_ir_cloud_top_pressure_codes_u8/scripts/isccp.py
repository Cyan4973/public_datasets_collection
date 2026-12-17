#!/usr/bin/env python3
"""ISCCP H-series HXG 'iprs' (IR cloud-top / surface pressure counts) recipe helper.

Pure standard library.  HDF5 structures are decoded with the repository's
pure-stdlib reader ``datasets/cloudnet_juelich_target_classification_u8/
scripts/h5lite.py`` (imported, not copied).

Local layout per source file (downloads/<id>/files/<YYYYMMDD>/):
    r_<offset:011d>_<length>.bin  byte ranges of the upstream NetCDF4 file
                                  (head metadata range, tail global-attribute
                                  range, the four iprs deflate chunks)
    pieces.sha256                 sha256 of every piece, written by download.sh
                                  after full validation (local-integrity pin)
    COMPLETE                      marker written last

Sub-commands:
    selftest                      synthetic tests of stitching/assembly/inflate
    check-headers                 validate a range response header file
    plan                          parse the head/tail pieces, print the ranges
                                  still needed (exit 3 = widen head/tail)
    check                         full validation + decode of one file's pieces
    build / verify                emit / independently re-derive the samples
"""
from __future__ import annotations

import argparse
import collections
import email.utils
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
H5LITE_DIR = REPO_ROOT / "datasets" / "cloudnet_juelich_target_classification_u8" / "scripts"
sys.path.insert(0, str(H5LITE_DIR))
import h5lite  # noqa: E402
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8"
SERIES_ID = "isccp_hxg_iprs_0000utc_u8"
BASE_URL = ("https://www.ncei.noaa.gov/data/international-satellite-cloud-climate-project-"
            "isccp-h-series-data/access/isccp/hxg")
SOURCES_SHA256 = "c00a776c35fb8d896dc103d7446afd6b413e5911d103b04af6f1c1a42d8ff5f7"
EXPECTED_FILES = 72

ROWS, COLS = 1800, 3600
CROWS, CCOLS = 900, 1800
CHUNK_BYTES = CROWS * CCOLS            # 1,620,000
SAMPLE_BYTES = ROWS * COLS             # 6,480,000
FILL = 255
EXPECTED_OFFSETS = {(0, 0, 0), (0, 1800, 0), (900, 0, 0), (900, 1800, 0)}

# Datatype message bytes: fixed-point, LE, unsigned, 1 byte, precision 8.
IPRS_DATATYPE = bytes.fromhex("100000000100000000000800")
# IEEE float32 LE.
F32_DATATYPE_PREFIX = bytes.fromhex("11201f0004000000")
# sha256 of the decoded 256 x float32 LE pretab table (identical in the probed
# 2005-03, 2010-01, 2011-01 and 2016-11 files).  pretab[0]=10 hPa,
# pretab[242]=1013 hPa, pretab[246]=1025 hPa, pretab[247..255]=-1000 (no value).
PRETAB_SHA256 = "a2048e323a71fafc1583fc40a22e351888d692db48591f2342a6b2da0a619e0e"
MAX_VALID_CODE = 246                    # last code with a physical pressure
IPRS_ATTRS = {
    "long_name": "IR retrieved cloud top or surface pressure",
    "units": "count",
    "valid_min": [0],
    "valid_max": [254],
    "_FillValue": [255],
    "conversion_table": "pretab",
}
LICENSE_ATTR = "No constraints on data access or use."

# Head/tail widening levels used by download.sh (plan exit code 3 -> next).
LEVELS = [(262144, 65536), (1048576, 1048576), (4194304, 4194304)]

# Acceptance thresholds (same in build and verify).
MAX_FILL_FRACTION = 0.25
MAX_NOVALUE_FRACTION = 0.001            # codes 247..254 (pretab = -1000)
MIN_DISTINCT_CODES = 100
MAX_TOP_FRACTION = 0.80

PIECE_RE = re.compile(r"^r_(\d{11})_(\d+)\.bin$")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


# ------------------------------------------------------------------ sources
def load_sources(path: Path, check_pin: bool = True) -> list[dict]:
    data = path.read_bytes()
    if check_pin and hashlib.sha256(data).hexdigest() != SOURCES_SHA256:
        fail(f"{path} sha256 does not match the pinned {SOURCES_SHA256}")
    lines = data.decode("utf-8").splitlines()
    if lines[0].split("\t") != ["date", "filename", "size", "listed_mtime"]:
        fail("unexpected sources.tsv header")
    rows = []
    for line in lines[1:]:
        date, filename, size, mtime = line.split("\t")
        y, m, d = date.split("-")
        if filename != f"ISCCP.HXG.v01r00.GLOBAL.{y}.{m}.{d}.0000.GPC.10KM.{filename.split('.10KM.', 1)[1]}":
            fail(f"filename {filename} does not match date {date}")
        rows.append({"date": date, "ymd": f"{y}{m}{d}", "year": int(y), "month": int(m), "day": int(d),
                     "filename": filename, "size": int(size), "mtime": mtime,
                     "url": f"{BASE_URL}/{y}{m}/{filename}"})
    if len(rows) != EXPECTED_FILES or len({r["date"] for r in rows}) != EXPECTED_FILES:
        fail(f"expected {EXPECTED_FILES} distinct pinned files, got {len(rows)}")
    return rows


def find_row(rows: list[dict], date: str) -> dict:
    for row in rows:
        if row["date"] == date:
            return row
    fail(f"date {date} not pinned")
    raise AssertionError


# ----------------------------------------------------------- sparse image
def list_pieces(directory: Path) -> list[tuple[int, int, Path]]:
    out = []
    for p in sorted(directory.iterdir()):
        m = PIECE_RE.match(p.name)
        if m:
            off, length = int(m.group(1)), int(m.group(2))
            if p.stat().st_size != length:
                fail(f"{p} has {p.stat().st_size} bytes, name says {length}")
            out.append((off, length, p))
    return out


def assemble(pieces: list[tuple[int, int, bytes]], size: int) -> tuple[bytes, list[tuple[int, int]]]:
    """Paste (offset, length, data) pieces into a zero-filled image of `size` bytes.

    Overlapping pieces must agree byte for byte.  Returns the image and the
    merged covered intervals [start, end).
    """
    image = bytearray(size)
    covered: list[tuple[int, int]] = []
    for off, length, data in sorted(pieces, key=lambda t: t[0]):
        if len(data) != length or off < 0 or off + length > size or length <= 0:
            raise ValueError(f"piece {off}+{length} invalid for file size {size}")
        for a, b in covered:
            lo, hi = max(a, off), min(b, off + length)
            if lo < hi and image[lo:hi] != data[lo - off:hi - off]:
                raise ValueError(f"overlapping pieces disagree in [{lo},{hi})")
        image[off:off + length] = data
        covered.append((off, off + length))
    covered.sort()
    merged: list[tuple[int, int]] = []
    for a, b in covered:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return bytes(image), merged


def is_covered(covered: list[tuple[int, int]], off: int, length: int) -> bool:
    return any(a <= off and off + length <= b for a, b in covered)


def load_image(directory: Path, size: int) -> tuple[bytes, list[tuple[int, int]], list[tuple[int, int, Path]]]:
    pieces = list_pieces(directory)
    if not pieces:
        fail(f"no pieces in {directory}")
    image, covered = assemble([(o, n, p.read_bytes()) for o, n, p in pieces], size)
    return image, covered, pieces


# ------------------------------------------------------------- inflating
def inflate_exact(buf: bytes, expected: int) -> bytes:
    """zlib-inflate one whole chunk; the zlib adler32 trailer is checked by zlib."""
    d = zlib.decompressobj()
    out = d.decompress(buf, expected + 1)
    if not d.eof or d.unused_data or d.unconsumed_tail or len(out) != expected:
        raise ValueError(f"chunk inflates to {len(out)} bytes (eof={d.eof}), expected exactly {expected}")
    return out


def inflate_streamed(buf: bytes, expected: int, step: int = 65536) -> bytes:
    """Independent streamed inflate used by verify."""
    d = zlib.decompressobj()
    parts = []
    total = 0
    for pos in range(0, len(buf), step):
        piece = d.decompress(buf[pos:pos + step])
        total += len(piece)
        if total > expected:
            raise ValueError("chunk inflates beyond its expected size")
        parts.append(piece)
    parts.append(d.flush())
    out = b"".join(parts)
    if not d.eof or d.unused_data or len(out) != expected:
        raise ValueError(f"streamed inflate gave {len(out)} bytes (eof={d.eof}), expected {expected}")
    return out


# ------------------------------------------------------------- stitching
def stitch_chunkwise(chunks: dict[tuple[int, int], bytes], rows: int, cols: int, crows: int, ccols: int) -> bytearray:
    """Build path: paste each chunk (keyed by its (row, col) element offset) into a row-major image."""
    if rows % crows or cols % ccols:
        raise ValueError("chunk grid must tile the array exactly")
    want = {(r, c) for r in range(0, rows, crows) for c in range(0, cols, ccols)}
    if set(chunks) != want:
        raise ValueError(f"chunk offsets {sorted(chunks)} != expected {sorted(want)}")
    out = bytearray(rows * cols)
    for (r0, c0), data in chunks.items():
        if len(data) != crows * ccols:
            raise ValueError("chunk size mismatch")
        mv = memoryview(data)
        for r in range(crows):
            dst = (r0 + r) * cols + c0
            out[dst:dst + ccols] = mv[r * ccols:(r + 1) * ccols]
    return out


def stitch_rowwise(chunks: dict[tuple[int, int], bytes], rows: int, cols: int, crows: int, ccols: int) -> bytes:
    """Verify path: gather each output row from the chunks it crosses."""
    parts = []
    for r in range(rows):
        cr, rr = divmod(r, crows)
        for cc in range(cols // ccols):
            data = chunks[(cr * crows, cc * ccols)]
            parts.append(data[rr * ccols:(rr + 1) * ccols])
    return b"".join(parts)


# ----------------------------------------------------------- HDF5 checks
def _attr_scalar(value):
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def check_globals(f: H5File, row: dict) -> dict:
    g = f.attributes(f.root_addr)
    problems = []
    if g.get("id") != row["filename"]:
        problems.append(f"id={g.get('id')!r}")
    if not str(g.get("product_version", "")).startswith("v01r00"):
        problems.append(f"product_version={g.get('product_version')!r}")
    for key, want in (("isccp_year", row["year"]), ("isccp_month", row["month"]),
                      ("isccp_day", row["day"]), ("isccp_gmt", 0)):
        if _attr_scalar(g.get(key)) != want:
            problems.append(f"{key}={g.get(key)!r} want {want}")
    if g.get("license") != LICENSE_ATTR:
        problems.append(f"license={g.get('license')!r}")
    if "ISCCP HXG" not in str(g.get("title", "")):
        problems.append(f"title={g.get('title')!r}")
    if problems:
        raise ValueError("global attribute mismatch: " + "; ".join(problems))
    return {
        "satellites_contributing": _attr_scalar(g.get("isccp_number_of_satellites_contributing")),
        "percent_full_cells": _attr_scalar(g.get("isccp_percent_full_cells")),
        "platform": g.get("platform"),
        "time_coverage_start": g.get("time_coverage_start"),
    }


def inspect_file(image: bytes, row: dict) -> dict:
    """Parse metadata (needs only head + tail pieces).  Returns layout facts and needed ranges."""
    f = H5File(image)
    links = f.links(f.root_addr)
    for name in ("iprs", "pretab", "lat", "lon"):
        if name not in links:
            raise ValueError(f"root link {name!r} missing")
    info = {"globals": check_globals(f, row)}

    ds = f.dataset(links["iprs"])
    if ds["shape"] != (ROWS, COLS):
        raise ValueError(f"iprs shape {ds['shape']}")
    if ds["datatype"] != IPRS_DATATYPE:
        raise ValueError(f"iprs datatype {ds['datatype'].hex()}")
    if ds["layout_class"] != 2 or tuple(ds["chunk_dims"]) != (CROWS, CCOLS, 1):
        raise ValueError(f"iprs layout {ds['layout_class']} {ds.get('chunk_dims')}")
    if [fid for fid, _fl, _cd in ds["filters"]] != [1]:
        raise ValueError(f"iprs filter pipeline {ds['filters']} is not [deflate]")
    attrs = f.attributes(links["iprs"])
    for key, want in IPRS_ATTRS.items():
        if attrs.get(key) != want:
            raise ValueError(f"iprs attribute {key}={attrs.get(key)!r}, want {want!r}")
    entries, final_key = f.chunk_index(ds["chunk_btree"], 3)
    if len(entries) != 4 or {e[2] for e in entries} != EXPECTED_OFFSETS:
        raise ValueError(f"iprs chunk offsets {[e[2] for e in entries]}")
    spans = []
    for size, mask, _offs, addr in entries:
        if mask != 0 or size <= 0 or size > CHUNK_BYTES + 4096 or addr + size > row["size"]:
            raise ValueError(f"bad iprs chunk entry size={size} mask={mask} addr={addr}")
        spans.append((addr, addr + size))
    spans.sort()
    for (a0, a1), (b0, _b1) in zip(spans, spans[1:]):
        if b0 < a1:
            raise ValueError("iprs chunks overlap")
    info["iprs_chunks"] = sorted(((offs[0], offs[1]), addr, size) for size, _m, offs, addr in entries)
    info["iprs_deflate_level"] = ds["filters"][0][2]

    pds = f.dataset(links["pretab"])
    if pds["shape"] != (256,) or pds["datatype"][:8] != F32_DATATYPE_PREFIX:
        raise ValueError("pretab is not a 256-entry float32 LE table")
    pattrs = f.attributes(links["pretab"])
    if pattrs.get("units") != "hPa" or pattrs.get("long_name") != "Count to pressure conversion table":
        raise ValueError(f"pretab attributes {pattrs}")
    if pds["layout_class"] != 2:
        raise ValueError("pretab is not chunked")
    pent, _ = f.chunk_index(pds["chunk_btree"], 2)
    if len(pent) != 1 or pent[0][1] != 0 or pent[0][2] != (0, 0):
        raise ValueError(f"pretab chunk index {pent}")
    info["pretab_chunk"] = (pent[0][3], pent[0][0])
    info["pretab_filters"] = [fid for fid, _fl, _cd in pds["filters"]]
    return info


def needed_ranges(info: dict, covered: list[tuple[int, int]]) -> list[tuple[int, int]]:
    want = [(addr, size) for _o, addr, size in info["iprs_chunks"]]
    want.append(info["pretab_chunk"])
    return sorted((a, n) for a, n in want if not is_covered(covered, a, n))


def decode_pretab(image: bytes, info: dict) -> tuple[float, ...]:
    addr, size = info["pretab_chunk"]
    raw = image[addr:addr + size]
    table = inflate_exact(raw, 1024) if info["pretab_filters"] == [1] else raw
    if info["pretab_filters"] not in ([1], []):
        raise ValueError(f"pretab filters {info['pretab_filters']}")
    if hashlib.sha256(table).hexdigest() != PRETAB_SHA256:
        raise ValueError("pretab table differs from the pinned copy")
    tab = struct.unpack("<256f", table)
    if tab[0] != 10.0 or tab[242] != 1013.0:
        raise ValueError("pretab anchor values differ")
    return tab


def decode_iprs(image: bytes, info: dict, verify_route: bool = False) -> bytes:
    chunks = {}
    for (r0, c0), addr, size in info["iprs_chunks"]:
        raw = image[addr:addr + size]
        chunks[(r0, c0)] = (inflate_streamed(raw, CHUNK_BYTES) if verify_route
                            else inflate_exact(raw, CHUNK_BYTES))
    if verify_route:
        return stitch_rowwise(chunks, ROWS, COLS, CROWS, CCOLS)
    return bytes(stitch_chunkwise(chunks, ROWS, COLS, CROWS, CCOLS))


def code_counts(values: bytes) -> list[int]:
    return [values.count(bytes([c])) for c in range(256)]


def sample_stats(values: bytes, counts: list[int]) -> dict:
    n = len(values)
    valid = [c for c in range(255) if counts[c]]
    top_code = max(range(256), key=lambda c: counts[c])
    return {
        "value_count": n,
        "fill_count": counts[FILL],
        "fill_fraction": round(counts[FILL] / n, 6),
        "novalue_code_count": sum(counts[MAX_VALID_CODE + 1:FILL]),
        "distinct_codes": sum(1 for c in counts if c),
        "valid_min_code": min(valid) if valid else None,
        "valid_max_code": max(valid) if valid else None,
        "min": min(c for c in range(256) if counts[c]),
        "max": max(c for c in range(256) if counts[c]),
        "top_code": top_code,
        "top_fraction": round(counts[top_code] / n, 6),
        "code_1013hpa_fraction": round(counts[242] / n, 6),
    }


def check_policy(stats: dict, label: str) -> None:
    n = stats["value_count"]
    if n != SAMPLE_BYTES:
        fail(f"{label}: {n} values, expected {SAMPLE_BYTES}")
    if stats["fill_fraction"] > MAX_FILL_FRACTION:
        fail(f"{label}: fill fraction {stats['fill_fraction']} > {MAX_FILL_FRACTION}")
    if stats["novalue_code_count"] > MAX_NOVALUE_FRACTION * n:
        fail(f"{label}: {stats['novalue_code_count']} values use codes 247..254 (pretab -1000)")
    if stats["distinct_codes"] < MIN_DISTINCT_CODES:
        fail(f"{label}: only {stats['distinct_codes']} distinct codes (degenerate)")
    if stats["top_fraction"] >= MAX_TOP_FRACTION:
        fail(f"{label}: code {stats['top_code']} covers {stats['top_fraction']} of the map")


# ------------------------------------------------------------- commands
def cmd_check_headers(args) -> None:
    text = Path(args.headers).read_text(encoding="latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    last = blocks[-1]
    status = last.splitlines()[0]
    if " 206 " not in status + " ":
        fail(f"range request status {status!r} (want 206)")
    hdrs = {}
    for line in last.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    m = re.match(r"bytes (\d+)-(\d+)/(\d+)$", hdrs.get("content-range", ""))
    if not m:
        fail(f"missing Content-Range: {hdrs.get('content-range')!r}")
    a, b, total = map(int, m.groups())
    if total != args.size or a != args.start or b != args.end:
        fail(f"Content-Range {a}-{b}/{total}, expected {args.start}-{args.end}/{args.size}")
    lm = hdrs.get("last-modified")
    if lm is None:
        fail("missing Last-Modified")
    dt = email.utils.parsedate_to_datetime(lm)
    if dt.strftime("%Y-%m-%d %H:%M") != args.mtime:
        fail(f"Last-Modified {lm!r} does not match the pinned listing time {args.mtime} (UTC)")


def cmd_plan(args) -> None:
    row = find_row(load_sources(Path(args.sources)), args.date)
    image, covered, _ = load_image(Path(args.dir), row["size"])
    try:
        info = inspect_file(image, row)
    except (H5Error, ValueError, KeyError, struct.error, IndexError) as exc:
        print(f"metadata not resolvable from current head/tail: {exc}", file=sys.stderr)
        raise SystemExit(3)
    for addr, size in needed_ranges(info, covered):
        print(addr, size)


def validate_dir(row: dict, directory: Path, pieces_pin: bool, verify_route: bool = False) -> dict:
    image, covered, pieces = load_image(directory, row["size"])
    if pieces_pin:
        pin_file = directory / "pieces.sha256"
        if not pin_file.is_file() or not (directory / "COMPLETE").is_file():
            fail(f"{directory}: download not marked complete")
        pinned = {}
        for line in pin_file.read_text().splitlines():
            digest, name = line.split("  ", 1)
            pinned[name] = digest
        names = {p.name for _o, _n, p in pieces}
        if set(pinned) != names:
            fail(f"{directory}: piece set differs from pieces.sha256")
        for _o, _n, p in pieces:
            if hashlib.sha256(p.read_bytes()).hexdigest() != pinned[p.name]:
                fail(f"{p}: sha256 differs from pieces.sha256")
    info = inspect_file(image, row)
    missing = needed_ranges(info, covered)
    if missing:
        fail(f"{row['date']}: ranges not downloaded: {missing}")
    tab = decode_pretab(image, info)
    values = decode_iprs(image, info, verify_route=verify_route)
    return {"info": info, "values": values, "pretab": tab, "pieces": pieces}


def cmd_check(args) -> None:
    row = find_row(load_sources(Path(args.sources)), args.date)
    directory = Path(args.dir)
    res = validate_dir(row, directory, pieces_pin=False)
    counts = code_counts(res["values"])
    stats = sample_stats(res["values"], counts)
    check_policy(stats, row["date"])
    if args.record:
        lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for _o, _n, p in res["pieces"]]
        tmp = directory / "pieces.sha256.part"
        tmp.write_text("\n".join(lines) + "\n")
        tmp.replace(directory / "pieces.sha256")
        (directory / "COMPLETE").write_text(json.dumps({"filename": row["filename"], "size": row["size"]}) + "\n")
    print(f"{row['date']} ok fill={stats['fill_fraction']:.4%} distinct={stats['distinct_codes']} "
          f"sats={res['info']['globals']['satellites_contributing']}")


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/isccp_hxg_iprs_{row['ymd']}_0000utc.u8"


def index_row(row: dict, stats: dict, sample_sha: str, info: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(row),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": SAMPLE_BYTES,
        "value_count": SAMPLE_BYTES,
        "shape": [ROWS, COLS],
        "axes": ["lat_south_to_north_0p1deg", "lon_east_from_0_0p1deg"],
        "date_utc": f"{row['date']}T00:00Z",
        "source_file": row["filename"],
        "source_url": row["url"],
        "source_size_bytes": row["size"],
        "fill_value": FILL,
        "conversion_table": "pretab (count -> hPa; sha256 " + PRETAB_SHA256[:16] + "...)",
        "satellites_contributing": info["globals"]["satellites_contributing"],
        "sha256": sample_sha,
        **stats,
    }


def family_checks(rows: list[dict], family_counts: list[int]) -> dict:
    total = sum(family_counts)
    shas = [r["sha256"] for r in rows]
    if len(set(shas)) != len(shas):
        fail("duplicate samples")
    distinct = sum(1 for c in family_counts if c)
    top = max(range(256), key=lambda c: family_counts[c])
    if distinct < 200:
        fail(f"family uses only {distinct} distinct codes")
    if family_counts[top] / total >= 0.5:
        fail(f"family dominated by code {top}")
    fills = sorted(r["fill_fraction"] for r in rows)
    return {
        "samples": len(rows),
        "total_values": total,
        "distinct_codes": distinct,
        "top_code": top,
        "top_fraction": round(family_counts[top] / total, 6),
        "fill_fraction_overall": round(family_counts[FILL] / total, 6),
        "fill_fraction_min": fills[0],
        "fill_fraction_median": fills[len(fills) // 2],
        "fill_fraction_max": fills[-1],
        "code_counts": family_counts,
    }


def manifest_series(path: Path) -> dict:
    with open(path, "rb") as fh:
        man = tomllib.load(fh)
    for s in man.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    fail(f"series {SERIES_ID} missing from manifest")
    raise AssertionError


def cmd_build(args) -> None:
    rows = load_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir = data_root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = data_root / "filtered" / DATASET_ID
    filt_dir.mkdir(parents=True, exist_ok=True)
    keep = {Path(sample_rel(r)).name for r in rows}
    for stale in out_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    index = []
    family = [0] * 256
    for row in rows:
        res = validate_dir(row, downloads / "files" / row["ymd"], pieces_pin=True)
        values = res["values"]
        counts = code_counts(values)
        stats = sample_stats(values, counts)
        check_policy(stats, row["date"])
        for c in range(256):
            family[c] += counts[c]
        target = data_root / sample_rel(row)
        tmp = target.with_suffix(".part")
        tmp.write_bytes(values)
        tmp.replace(target)
        rec = index_row(row, stats, hashlib.sha256(values).hexdigest(), res["info"])
        index.append(rec)
        print(f"{row['date']} fill={stats['fill_fraction']:.4%} distinct={stats['distinct_codes']} "
              f"top={stats['top_code']}:{stats['top_fraction']:.3f} sats={rec['satellites_contributing']}")
    summary = family_checks(index, family)
    tmp = index_dir / "samples.jsonl.part"
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index))
    tmp.replace(index_dir / "samples.jsonl")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"samples={len(index)} bytes={len(index) * SAMPLE_BYTES} distinct={summary['distinct_codes']} "
          f"fill overall={summary['fill_fraction_overall']:.4%} "
          f"(min {summary['fill_fraction_min']:.4%}, median {summary['fill_fraction_median']:.4%}, "
          f"max {summary['fill_fraction_max']:.4%})")


def parse_btree_leaf(image: bytes, layout_raw: bytes) -> list[tuple[int, int, tuple[int, int], int]]:
    """Verify path: read the iprs chunk index straight from the layout message and one v1 leaf node."""
    if layout_raw[0] != 3 or layout_raw[1] != 2 or layout_raw[2] != 3:
        raise ValueError("unexpected iprs layout message")
    btree = struct.unpack_from("<Q", layout_raw, 3)[0]
    dims = struct.unpack_from("<3I", layout_raw, 11)
    if dims != (CROWS, CCOLS, 1):
        raise ValueError(f"layout chunk dims {dims}")
    if image[btree:btree + 4] != b"TREE" or image[btree + 4] != 1:
        raise ValueError("chunk index is not a v1 raw-data B-tree")
    level, used = image[btree + 5], struct.unpack_from("<H", image, btree + 6)[0]
    left, right = struct.unpack_from("<QQ", image, btree + 8)
    if level != 0 or used != 4 or left != h5lite.UNDEF or right != h5lite.UNDEF:
        raise ValueError(f"expected one leaf with 4 chunks, got level={level} used={used}")
    out = []
    pos = btree + 24
    for _ in range(used):
        size, mask, r0, c0, e0 = struct.unpack_from("<IIQQQ", image, pos)
        addr = struct.unpack_from("<Q", image, pos + 32)[0]
        if e0 != 0 or mask != 0:
            raise ValueError("unexpected chunk key")
        out.append((size, mask, (r0, c0), addr))
        pos += 40
    return out


def cmd_verify(args) -> None:
    rows = load_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(index) != len(rows):
        fail(f"index has {len(index)} rows, expected {len(rows)}")
    by_path = {r["sample_path"]: r for r in index}
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    files_on_disk = sorted(p.name for p in out_dir.iterdir())
    if files_on_disk != sorted(Path(sample_rel(r)).name for r in rows):
        fail("sample directory content differs from the pinned file list")
    family = [0] * 256
    realized = []
    for row in rows:
        rel = sample_rel(row)
        rec = by_path.get(rel)
        if rec is None:
            fail(f"index row missing for {rel}")
        directory = downloads / "files" / row["ymd"]
        res = validate_dir(row, directory, pieces_pin=True, verify_route=True)
        # Independent chunk-index read (raw leaf node) must match h5lite's.
        image, _cov, _p = load_image(directory, row["size"])
        f = H5File(image)
        ds = f.dataset(f.links(f.root_addr)["iprs"])
        leaf = parse_btree_leaf(image, ds["layout_raw"])
        mine = sorted(((o[0], o[1]), a, s) for s, _m, o, a in leaf)
        if mine != res["info"]["iprs_chunks"]:
            fail(f"{row['date']}: raw leaf parse disagrees with h5lite chunk index")
        values = res["values"]
        sample = (data_root / rel).read_bytes()
        if sample != values:
            fail(f"{rel}: bytes differ from the independent re-derivation")
        counter = collections.Counter(sample)
        counts = [counter.get(c, 0) for c in range(256)]
        stats = sample_stats(sample, counts)
        check_policy(stats, row["date"])
        sha = hashlib.sha256(sample).hexdigest()
        expect = index_row(row, stats, sha, res["info"])
        for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                    "element_size_bytes", "sample_size_bytes", "value_count", "sha256", "fill_fraction",
                    "fill_count", "distinct_codes", "min", "max", "valid_min_code", "valid_max_code",
                    "novalue_code_count", "top_code", "source_file"):
            if rec.get(key) != expect[key]:
                fail(f"{rel}: index field {key}={rec.get(key)!r}, re-derived {expect[key]!r}")
        if os.path.getsize(data_root / rel) != rec["sample_size_bytes"]:
            fail(f"{rel}: size mismatch")
        for c in range(256):
            family[c] += counts[c]
        realized.append(rec)
    summary = family_checks(realized, family)
    series = manifest_series(Path(args.manifest))
    total = sum(r["sample_size_bytes"] for r in realized)
    if series.get("sample_count") != len(realized) or series.get("total_size_bytes") != total:
        fail(f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')}"
             f" != realized {len(realized)}/{total}")
    for key, want in (("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"), ("role", "primary")):
        if series.get(key) != want:
            fail(f"manifest series {key}={series.get(key)!r}")
    print(f"verify ok: samples={len(realized)} bytes={total} distinct={summary['distinct_codes']} "
          f"fill overall={summary['fill_fraction_overall']:.4%} max={summary['fill_fraction_max']:.4%} "
          f"top={summary['top_code']}:{summary['top_fraction']:.4f}")


# --------------------------------------------------------------- selftest
def run_selftest() -> None:
    # 1. Stitch order: 6 x 8 array of 3 x 4 chunks, value = 10*row + col (mod 256),
    #    chunks supplied in a scrambled order; both routes must reproduce it.
    rows, cols, cr, cc = 6, 8, 3, 4
    truth = bytes((10 * r + c) % 256 for r in range(rows) for c in range(cols))
    chunks = {}
    for r0 in (3, 0):
        for c0 in (4, 0):
            chunks[(r0, c0)] = bytes(truth[(r0 + r) * cols + c0 + c] for r in range(cr) for c in range(cc))
    if bytes(stitch_chunkwise(chunks, rows, cols, cr, cc)) != truth:
        raise AssertionError("chunkwise stitch wrong")
    if stitch_rowwise(chunks, rows, cols, cr, cc) != truth:
        raise AssertionError("rowwise stitch wrong")
    swapped = dict(chunks)
    swapped[(0, 4)], swapped[(3, 0)] = chunks[(3, 0)], chunks[(0, 4)]
    if bytes(stitch_chunkwise(swapped, rows, cols, cr, cc)) == truth:
        raise AssertionError("stitch test is not sensitive to chunk order")
    try:
        stitch_chunkwise({k: v for k, v in chunks.items() if k != (3, 4)}, rows, cols, cr, cc)
        raise AssertionError("missing chunk accepted")
    except ValueError:
        pass
    # Full-size geometry with constant-per-chunk payloads.
    big = {(r0, c0): bytes([1 + r0 // CROWS * 2 + c0 // CCOLS]) * CHUNK_BYTES
           for r0 in (0, CROWS) for c0 in (0, CCOLS)}
    img = bytes(stitch_chunkwise(big, ROWS, COLS, CROWS, CCOLS))
    if img != stitch_rowwise(big, ROWS, COLS, CROWS, CCOLS):
        raise AssertionError("routes disagree on full geometry")
    if (img[0], img[CCOLS], img[CROWS * COLS], img[-1]) != (1, 2, 3, 4):
        raise AssertionError("full-geometry quadrant order wrong")
    if img[CCOLS - 1] != 1 or img[(CROWS - 1) * COLS + CCOLS] != 2 or img[CROWS * COLS + CCOLS - 1] != 3:
        raise AssertionError("quadrant edges wrong")
    # 2. Inflate: exact length required, trailing data / truncation rejected.
    payload = bytes(range(256)) * 50
    comp = zlib.compress(payload, 4)
    if inflate_exact(comp, len(payload)) != payload or inflate_streamed(comp, len(payload), 100) != payload:
        raise AssertionError("inflate wrong")
    for bad, n in ((comp, len(payload) - 1), (comp, len(payload) + 1), (comp[:-3], len(payload)),
                   (comp + b"x", len(payload))):
        for fn in (inflate_exact, inflate_streamed):
            try:
                fn(bad, n)
                raise AssertionError(f"{fn.__name__} accepted a bad stream")
            except (ValueError, zlib.error):
                pass
    corrupt = bytearray(comp)
    corrupt[len(corrupt) // 2] ^= 0xFF
    try:
        inflate_exact(bytes(corrupt), len(payload))
        raise AssertionError("corrupt stream accepted")
    except (ValueError, zlib.error):
        pass
    # 3. Sparse assembly.
    image, cov = assemble([(0, 4, b"abcd"), (2, 4, b"cdef"), (10, 2, b"zz")], 16)
    if image != b"abcdef\x00\x00\x00\x00zz\x00\x00\x00\x00" or cov != [(0, 6), (10, 12)]:
        raise AssertionError(f"assemble wrong {image!r} {cov}")
    if not is_covered(cov, 1, 5) or is_covered(cov, 5, 2) or is_covered(cov, 9, 2):
        raise AssertionError("is_covered wrong")
    for bad in ([(0, 4, b"abcd"), (2, 4, b"XXef")], [(14, 4, b"abcd")]):
        try:
            assemble(bad, 16)
            raise AssertionError("bad assembly accepted")
        except ValueError:
            pass
    # 4. Policy and stats on a synthetic map.
    synth = bytes([242]) * 1000000 + bytes([FILL]) * 100000 + bytes(i % 247 for i in range(SAMPLE_BYTES - 1100000))
    st = sample_stats(synth, code_counts(synth))
    if st["fill_count"] != 100000 + 0 or st["distinct_codes"] != 248 or st["top_code"] != 242:
        raise AssertionError(f"stats wrong {st}")
    check_policy(st, "synthetic")
    if collections.Counter(synth)[242] != code_counts(synth)[242]:
        raise AssertionError("count routes disagree")
    print("selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-headers")
    p.add_argument("--headers", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--mtime", required=True)
    for name in ("plan", "check"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--date", required=True)
        p.add_argument("--dir", required=True)
        if name == "check":
            p.add_argument("--record", action="store_true")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        run_selftest()
    elif args.cmd == "check-headers":
        cmd_check_headers(args)
    elif args.cmd == "plan":
        cmd_plan(args)
    elif args.cmd == "check":
        cmd_check(args)
    elif args.cmd == "build":
        run_selftest()
        cmd_build(args)
    elif args.cmd == "verify":
        run_selftest()
        cmd_verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
