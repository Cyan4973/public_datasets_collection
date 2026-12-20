#!/usr/bin/env python3
"""EDGAR 2025 GHG CH4 TOTALS yearly gridmaps -> raw float32 samples.

Pure standard library.  Subcommands:

  selftest                      synthetic checks of the new decoding code
  check-zip  --sources --year --file
                                validate one downloaded zip (size, sha256 if
                                pinned, member names, CRC, HDF5 structure,
                                pinned attributes, float32 contiguous layout)
  build      --sources --downloads --data-root --manifest
  verify     --sources --downloads --data-root --manifest

The netCDF4/HDF5 container is read with h5lite.py (copied unchanged from the
accepted recipe datasets/cloudnet_lindenberg_chm15k_beta_raw_f32, sha256
f4ad5f14...).  The 'emissions' variable of these files is stored with a
version-3 contiguous Data Layout message (class 1) and no filter pipeline, so
the sample is exactly the 25,920,000 bytes at the layout address.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import tomllib
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import h5lite  # noqa: E402

DATASET_ID = "jrc_edgar2025_ch4_totals_grid_emissions_f32"
SERIES_ID = "edgar2025_ch4_totals_emissions_f32"
H5LITE_SHA256 = "f4ad5f143c12decdb7fcc36e6017c91464643b240318d575fed486b6c9c9fa91"
NLAT, NLON = 1800, 3600
NVALUES = NLAT * NLON
NBYTES = NVALUES * 4
# IEEE float32 little-endian: class 1, version 1, bit field 0x20 0x1f 0x00
# (LE, implied-1 mantissa normalization, sign bit 31), size 4, bit offset 0,
# precision 32, exponent at 23 size 8, mantissa at 0 size 23, bias 127.
DTYPE_F32_LE = bytes.fromhex("11201f000400000000002000170800177f000000")
DTYPE_F64_LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
EXPECTED_YEARS = list(range(1970, 2025, 2))
SOURCES_COLUMNS = ["year", "zip_name", "nc_member", "size_bytes", "sha256", "last_modified"]
TOTAL_UNITS = {"t": 1.0, "kt": 1e3, "Mt": 1e6, "Gt": 1e9}


class EdgarError(ValueError):
    pass


def fail(msg: str) -> None:
    raise EdgarError(msg)


# --------------------------------------------------------------------- sources
def load_sources(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        lines = [line.rstrip("\n") for line in fh if line.strip()]
    if lines[0].split("\t") != SOURCES_COLUMNS:
        fail(f"sources.tsv header {lines[0]!r} != {SOURCES_COLUMNS}")
    rows = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != len(SOURCES_COLUMNS):
            fail(f"bad sources.tsv line {line!r}")
        row = dict(zip(SOURCES_COLUMNS, parts))
        y = int(row["year"])
        row["year"] = y
        row["size_bytes"] = int(row["size_bytes"])
        if row["zip_name"] != f"EDGAR_2025_GHG_CH4_{y}_TOTALS_emi_nc.zip":
            fail(f"unexpected zip name {row['zip_name']}")
        if row["nc_member"] != f"EDGAR_2025_GHG_CH4_{y}_TOTALS_emi.nc":
            fail(f"unexpected member name {row['nc_member']}")
        if row["sha256"] and not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            fail(f"bad sha256 for {y}")
        rows.append(row)
    if [r["year"] for r in rows] != EXPECTED_YEARS:
        fail(f"sources.tsv years {[r['year'] for r in rows]} != fixed list {EXPECTED_YEARS}")
    return rows


def source_row(rows: list[dict], year: int) -> dict:
    for row in rows:
        if row["year"] == year:
            return row
    fail(f"year {year} not in sources.tsv")
    return {}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------------- layout
def decode_contiguous_layout(layout: bytes) -> tuple[int, int]:
    """(address, size) of a version-3 contiguous Data Layout message."""
    if len(layout) < 2 or layout[0] != 3:
        fail(f"data layout version {layout[0] if layout else None} != 3")
    if layout[1] != 1:
        fail(f"data layout class {layout[1]} != 1 (contiguous); the release changed storage")
    if len(layout) != 18:
        fail(f"contiguous layout message length {len(layout)} != 18")
    addr, size = struct.unpack_from("<QQ", layout, 2)
    if addr == h5lite.UNDEF:
        fail("contiguous dataset has no storage allocated")
    return addr, size


def contiguous_dataset(f: h5lite.H5File, addr: int, shape: tuple, dtype: bytes) -> tuple[int, int]:
    info = f.dataset(addr)
    if tuple(info["shape"]) != tuple(shape):
        fail(f"shape {info['shape']} != {shape}")
    if info["datatype"] != dtype:
        fail(f"datatype {info['datatype'].hex()} != {dtype.hex()}")
    if info["filters"]:
        fail(f"filter pipeline present: {info['filters']}")
    data_addr, size = decode_contiguous_layout(info["layout_raw"])
    item = struct.unpack_from("<I", dtype, 4)[0]
    expected = item
    for dim in shape:
        expected *= dim
    if size != expected:
        fail(f"contiguous size {size} != {expected}")
    if data_addr + size > len(f.raw):
        fail("contiguous data exceeds file")
    return data_addr, size


def parse_total(text: str) -> tuple[float, int, float]:
    """(tonnes, decimals, unit multiplier) of a global_total string like 316.63Mt."""
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(t|kt|Mt|Gt)\s*", text)
    if not m:
        fail(f"unparseable global_total {text!r}")
    return float(m.group(1)) * TOTAL_UNITS[m.group(2)], len(m.group(1).split(".")[1]) if "." in m.group(1) else 0, TOTAL_UNITS[m.group(2)]


def inspect_nc(raw: bytes, year: int) -> dict:
    """Validate one EDGAR CH4 TOTALS netCDF4 file and locate its arrays."""
    f = h5lite.H5File(raw)
    links = f.links(f.root_addr)
    if set(links) != {"lat", "lon", "emissions"}:
        fail(f"root links {sorted(links)} != lat/lon/emissions")
    gattrs = f.attributes(f.root_addr)
    if gattrs.get("institution") != "European Commission, Joint Research Centre":
        fail(f"institution {gattrs.get('institution')!r}")
    if gattrs.get("source") != "https://edgar.jrc.ec.europa.eu/dataset_ghg2025":
        fail(f"source {gattrs.get('source')!r}")
    attrs = f.attributes(links["emissions"])
    want = {"release": "EDGAR_2025_GHG", "substance": "CH4", "long_name": "TOTALS",
            "description": "TOTALS", "units": "Tonnes", "year": str(year)}
    for key, value in want.items():
        if attrs.get(key) != value:
            fail(f"emissions attribute {key}={attrs.get(key)!r} != {value!r}")
    fill = attrs.get("_FillValue")
    if not (isinstance(fill, list) and len(fill) == 1 and math.isnan(fill[0])):
        fail(f"_FillValue {fill!r} is not NaN")
    em_addr, _ = contiguous_dataset(f, links["emissions"], (NLAT, NLON), DTYPE_F32_LE)
    lat_addr, _ = contiguous_dataset(f, links["lat"], (NLAT,), DTYPE_F64_LE)
    lon_addr, _ = contiguous_dataset(f, links["lon"], (NLON,), DTYPE_F64_LE)
    lat = struct.unpack_from(f"<{NLAT}d", raw, lat_addr)
    lon = struct.unpack_from(f"<{NLON}d", raw, lon_addr)
    if max(abs(v - (-89.95 + 0.1 * i)) for i, v in enumerate(lat)) > 1e-9:
        fail("lat is not the ascending 0.1-degree cell-centre lattice -89.95..89.95")
    if max(abs(v - (-179.95 + 0.1 * i)) for i, v in enumerate(lon)) > 1e-9:
        fail("lon is not the ascending 0.1-degree cell-centre lattice -179.95..179.95")
    return {"data_addr": em_addr, "global_total": attrs.get("global_total"), "links": links}


def check_members(zf: zipfile.ZipFile, member: str) -> None:
    names = sorted(zf.namelist())
    if names != sorted(["_readme.html", member]):
        fail(f"zip members {names} != ['_readme.html', {member!r}]")
    info = zf.getinfo(member)
    if info.file_size < NBYTES:
        fail(f"member {member} is only {info.file_size} bytes")


# ----------------------------------------------------------------------- stats
def sample_stats(a: array.array) -> dict:
    """Statistics of one float32 grid under the recipe's missing-value policy.

    Policy: NaN (the declared _FillValue) and +-inf are fatal; exact zeros are
    natural (no source in the cell) and kept.  Negative cells are kept as
    stored (the EDGAR 2025 2024 grid has a few, e.g. -4384.34 t) but bounded:
    at most MAX_NEG_CELLS cells and a total negative mass of at most
    MAX_NEG_MASS_FRAC of the grid sum, else fatal.
    """
    n = len(a)
    if n != NVALUES:
        fail(f"value count {n} != {NVALUES}")
    total = math.fsum(a)  # nan/inf propagate
    if math.isnan(total) or math.isinf(total):
        nan = sum(1 for v in a if v != v)
        fail(f"grid contains NaN/inf (nan={nan})")
    lo, hi = min(a), max(a)
    negatives = [v for v in a if v < 0] if lo < 0 else []
    check_negatives(len(negatives), math.fsum(negatives), total)
    zeros = a.count(0.0)
    mean = total / n
    var = math.fsum((v - mean) * (v - mean) for v in a) / n
    positive = [v for v in a if v > 0]
    distinct_sub = len(set(a[::8]))
    stats = {
        "min": lo, "max": hi, "mean": mean, "std": math.sqrt(var),
        "sum_tonnes": total, "zero_count": zeros,
        "negative_count": len(negatives), "negative_sum_tonnes": math.fsum(negatives),
        "min_positive": min(positive) if positive else 0.0,
        "distinct_stride8": distinct_sub,
    }
    zf = zeros / n
    if not (0.05 <= zf <= 0.80):
        fail(f"zero fraction {zf:.4f} outside 0.05..0.80")
    if hi <= lo or var <= 0:
        fail("constant grid")
    if distinct_sub < 100_000:
        fail(f"only {distinct_sub} distinct values in stride-8 subsample")
    return stats


MAX_NEG_CELLS = 1000
MAX_NEG_MASS_FRAC = 1e-3


def check_negatives(count: int, neg_sum: float, total: float) -> None:
    if count > MAX_NEG_CELLS:
        fail(f"{count} negative cells > {MAX_NEG_CELLS}")
    if count and -neg_sum > MAX_NEG_MASS_FRAC * total:
        fail(f"negative mass {neg_sum:.1f} t exceeds {MAX_NEG_MASS_FRAC} of grid sum {total:.1f} t")


def check_total(stats: dict, attr: str, year: int) -> None:
    expected, decimals, unit = parse_total(attr)
    tol = 0.5 * unit * 10 ** (-decimals) + 1e-6 * expected
    if abs(stats["sum_tonnes"] - expected) > tol:
        fail(f"{year}: grid sum {stats['sum_tonnes']:.1f} t disagrees with global_total {attr!r}")


# ------------------------------------------------------------------- check-zip
def cmd_check_zip(args) -> None:
    rows = load_sources(args.sources)
    row = source_row(rows, args.year)
    size = os.path.getsize(args.file)
    if size != row["size_bytes"]:
        fail(f"{args.year}: size {size} != pinned {row['size_bytes']}")
    digest = sha256_file(args.file)
    if row["sha256"]:
        if digest != row["sha256"]:
            fail(f"{args.year}: sha256 {digest} != pinned {row['sha256']}")
    else:
        print(f"WARN {args.year}: sha256 not pinned yet; observed {digest}")
    with zipfile.ZipFile(args.file) as zf:
        check_members(zf, row["nc_member"])
        bad = zf.testzip()
        if bad is not None:
            fail(f"{args.year}: CRC error in {bad}")
        raw = zf.read(row["nc_member"])
    meta = inspect_nc(raw, args.year)
    a = array.array("f")
    a.frombytes(raw[meta["data_addr"]:meta["data_addr"] + NBYTES])
    if sys.byteorder != "little":
        a.byteswap()
    stats = sample_stats(a)
    check_total(stats, meta["global_total"], args.year)
    print(f"ok {args.year} sha256={digest} zeros={stats['zero_count']} "
          f"neg={stats['negative_count']} ({stats['negative_sum_tonnes']:.6g} t) max={stats['max']:.6g} "
          f"sum={stats['sum_tonnes'] / 1e6:.4f}Mt global_total={meta['global_total']}")


# ----------------------------------------------------------------------- build
def sample_rel(year: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/edgar2025_ch4_totals_{year}.f32"


def check_h5lite() -> None:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "h5lite.py")
    if sha256_file(path) != H5LITE_SHA256:
        fail("scripts/h5lite.py differs from the pinned copy")


def cmd_build(args) -> None:
    check_h5lite()
    rows = load_sources(args.sources)
    missing = [r["year"] for r in rows if not r["sha256"]]
    if missing:
        print(f"WARN sha256 not pinned for years {missing}")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))
    index_rows = []
    seen = {}
    for row in rows:
        year = row["year"]
        zpath = os.path.join(args.downloads, row["zip_name"])
        size = os.path.getsize(zpath)
        if size != row["size_bytes"]:
            fail(f"{year}: size {size} != pinned")
        digest = sha256_file(zpath)
        if row["sha256"] and digest != row["sha256"]:
            fail(f"{year}: sha256 mismatch")
        with zipfile.ZipFile(zpath) as zf:
            check_members(zf, row["nc_member"])
            raw = zf.read(row["nc_member"])
        meta = inspect_nc(raw, year)
        payload = raw[meta["data_addr"]:meta["data_addr"] + NBYTES]
        a = array.array("f")
        a.frombytes(payload)
        if sys.byteorder != "little":
            a.byteswap()
        stats = sample_stats(a)
        check_total(stats, meta["global_total"], year)
        sample_sha = hashlib.sha256(payload).hexdigest()
        if sample_sha in seen:
            fail(f"{year}: identical to {seen[sample_sha]}")
        seen[sample_sha] = year
        rel = sample_rel(year)
        tmp = os.path.join(args.data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(payload)  # source bytes are already IEEE float32 LE
        os.replace(tmp, os.path.join(args.data_root, rel))
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": NBYTES, "value_count": NVALUES,
            "shape": [NLAT, NLON], "axes": ["lat_south_to_north", "lon_west_to_east"],
            "year": year, "source_resource": row["zip_name"], "source_member": row["nc_member"],
            "source_sha256": digest, "source_data_offset": meta["data_addr"],
            "sample_sha256": sample_sha, "global_total_attr": meta["global_total"],
            **stats,
        })
        print(f"built {year}: zeros={stats['zero_count']} neg={stats['negative_count']} "
              f"({stats['negative_sum_tonnes']:.6g} t) max={stats['max']:.6g} "
              f"sum={stats['sum_tonnes'] / 1e6:.4f}Mt ({meta['global_total']})", flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "samples": len(index_rows), "values": NVALUES * len(index_rows),
        "bytes": NBYTES * len(index_rows), "years": [r["year"] for r in index_rows],
        "zero_fraction_min": min(r["zero_count"] for r in index_rows) / NVALUES,
        "zero_fraction_max": max(r["zero_count"] for r in index_rows) / NVALUES,
        "max_value": max(r["max"] for r in index_rows),
        "min_positive": min(r["min_positive"] for r in index_rows),
        "min_value": min(r["min"] for r in index_rows),
        "negative_cells_by_year": {str(r["year"]): r["negative_count"]
                                   for r in index_rows if r["negative_count"]},
    }
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary))
    check_manifest(args.manifest, summary["samples"], summary["bytes"])


def check_manifest(path: str, count: int, nbytes: int) -> None:
    with open(path, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != count or s["total_size_bytes"] != nbytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {count}/{nbytes}")


# ---------------------------------------------------------------------- verify
def find_emissions_independently(raw: bytes) -> int:
    """Locate the emissions data address without h5lite.links/dataset.

    Walks the root object header messages, decodes the compact Link messages
    itself, then scans the emissions object header for its own Datatype,
    Filter Pipeline and Layout messages.
    """
    f = h5lite.H5File(raw)
    target = None
    for mtype, _flags, payload in f.messages(f.root_addr):
        if mtype != h5lite.MSG_LINK:
            continue
        flags = payload[1]
        pos = 2 + (1 if flags & 0x08 else 0) + (8 if flags & 0x04 else 0) + (1 if flags & 0x10 else 0)
        nlen_size = 1 << (flags & 0x03)
        nlen = int.from_bytes(payload[pos:pos + nlen_size], "little")
        pos += nlen_size
        if payload[pos:pos + nlen] == b"emissions":
            target = struct.unpack_from("<Q", payload, pos + nlen)[0]
    if target is None:
        fail("verify: no compact link named 'emissions' in the root group")
    dtype = layout = None
    for mtype, _flags, payload in f.messages(target):
        if mtype == h5lite.MSG_FILTERS:
            fail("verify: emissions has a filter pipeline")
        if mtype == h5lite.MSG_DATATYPE:
            dtype = payload
        if mtype == h5lite.MSG_LAYOUT:
            layout = payload
        if mtype == h5lite.MSG_DATASPACE:
            if payload[0] != 2 or payload[1] != 2 or struct.unpack_from("<2Q", payload, 4) != (NLAT, NLON):
                fail("verify: dataspace is not (1800, 3600)")
    if dtype != DTYPE_F32_LE:
        fail("verify: datatype is not IEEE float32 LE")
    if layout is None or layout[:2] != b"\x03\x01" or struct.unpack_from("<Q", layout, 10)[0] != NBYTES:
        fail("verify: layout is not v3 contiguous of 25,920,000 bytes")
    return struct.unpack_from("<Q", layout, 2)[0]


def stats_by_struct(blob: bytes) -> dict:
    """Recompute statistics with struct.iter_unpack (build uses array)."""
    lo, hi = math.inf, -math.inf
    zeros = 0
    acc = []
    nan = 0
    minpos = math.inf
    neg = []
    for (v,) in struct.iter_unpack("<f", blob):
        if v != v or v in (math.inf, -math.inf):
            nan += 1
            continue
        if v < lo:
            lo = v
        if v > hi:
            hi = v
        if v == 0.0:
            zeros += 1
        elif v < 0.0:
            neg.append(v)
        elif v < minpos:
            minpos = v
        acc.append(v)
    if nan:
        fail(f"verify: {nan} NaN/inf values")
    total = math.fsum(acc)
    check_negatives(len(neg), math.fsum(neg), total)
    return {"min": lo, "max": hi, "zero_count": zeros, "sum_tonnes": total,
            "mean": total / len(acc), "min_positive": minpos,
            "negative_count": len(neg), "negative_sum_tonnes": math.fsum(neg)}


def cmd_verify(args) -> None:
    check_h5lite()
    rows = load_sources(args.sources)
    index_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if [r["year"] for r in index] != EXPECTED_YEARS:
        fail(f"verify: index years {[r['year'] for r in index]} != {EXPECTED_YEARS}")
    sample_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    expected_files = {os.path.basename(sample_rel(y)) for y in EXPECTED_YEARS}
    if set(os.listdir(sample_dir)) != expected_files:
        fail("verify: sample directory holds unexpected or missing files")
    hashes = set()
    sums = []
    for row, rec in zip(rows, index):
        year = row["year"]
        for key, value in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID),
                           ("sample_path", sample_rel(year)), ("numeric_kind", "float"),
                           ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                           ("sample_size_bytes", NBYTES), ("value_count", NVALUES)):
            if rec.get(key) != value:
                fail(f"verify {year}: index {key}={rec.get(key)!r} != {value!r}")
        zpath = os.path.join(args.downloads, row["zip_name"])
        if os.path.getsize(zpath) != row["size_bytes"]:
            fail(f"verify {year}: zip size mismatch")
        digest = sha256_file(zpath)
        if row["sha256"] and digest != row["sha256"]:
            fail(f"verify {year}: zip sha256 mismatch")
        if rec["source_sha256"] != digest:
            fail(f"verify {year}: index source_sha256 mismatch")
        with zipfile.ZipFile(zpath) as zf:
            check_members(zf, row["nc_member"])
            raw = zf.read(row["nc_member"])
            addr = find_emissions_independently(raw)
            with zf.open(row["nc_member"]) as stream:  # streamed re-read of the payload
                skipped = 0
                while skipped < addr:
                    skipped += len(stream.read(min(1 << 20, addr - skipped)))
                blob = io.BytesIO()
                while blob.tell() < NBYTES:
                    chunk = stream.read(min(1 << 22, NBYTES - blob.tell()))
                    if not chunk:
                        fail(f"verify {year}: member truncated")
                    blob.write(chunk)
                blob = blob.getvalue()
        if addr != rec["source_data_offset"]:
            fail(f"verify {year}: data offset {addr} != index {rec['source_data_offset']}")
        with open(os.path.join(args.data_root, sample_rel(year)), "rb") as fh:
            sample = fh.read()
        if sample != blob:
            fail(f"verify {year}: sample bytes differ from the source payload")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != rec["sample_sha256"] or sha in hashes:
            fail(f"verify {year}: sample sha256 mismatch or duplicate sample")
        hashes.add(sha)
        st = stats_by_struct(sample)
        for key in ("min", "max", "zero_count", "min_positive", "negative_count",
                    "negative_sum_tonnes"):
            if st[key] != rec[key]:
                fail(f"verify {year}: {key} {st[key]!r} != index {rec[key]!r}")
        for key in ("sum_tonnes", "mean"):
            if abs(st[key] - rec[key]) > 1e-9 * max(1.0, abs(rec[key])):
                fail(f"verify {year}: {key} {st[key]!r} != index {rec[key]!r}")
        zfrac = st["zero_count"] / NVALUES
        if not (0.05 <= zfrac <= 0.80) or st["max"] <= st["min"]:
            fail(f"verify {year}: degenerate grid (zero fraction {zfrac:.4f})")
        if rec["distinct_stride8"] < 100_000 or len(set(array.array("f", sample)[3::8])) < 100_000:
            fail(f"verify {year}: too few distinct values")
        check_total(st, rec["global_total_attr"], year)
        sums.append(st["sum_tonnes"])
        print(f"verified {year}: offset={addr} zeros={st['zero_count']} max={st['max']:.6g} "
              f"sum={st['sum_tonnes'] / 1e6:.4f}Mt", flush=True)
    if len(set(round(s) for s in sums)) != len(sums):
        fail("verify: two years share the same global sum")
    check_manifest(args.manifest, len(index), NBYTES * len(index))
    print(f"verify ok: {len(index)} samples, {NBYTES * len(index)} bytes, {NVALUES * len(index)} values")


# -------------------------------------------------------------------- selftest
def cmd_selftest(_args) -> None:
    check_h5lite()
    # contiguous layout decode
    good = b"\x03\x01" + struct.pack("<QQ", 51249, NBYTES)
    assert decode_contiguous_layout(good) == (51249, NBYTES)
    for bad in (b"\x03\x02" + good[2:], b"\x04\x01" + good[2:], good[:-1],
                b"\x03\x01" + struct.pack("<QQ", h5lite.UNDEF, NBYTES)):
        try:
            decode_contiguous_layout(bad)
        except EdgarError:
            pass
        else:
            raise AssertionError(f"accepted bad layout {bad.hex()}")
    # datatype constant: little-endian float32 round trip
    assert DTYPE_F32_LE[0] & 0x0F == 1 and DTYPE_F32_LE[1] & 0x01 == 0
    assert struct.unpack_from("<I", DTYPE_F32_LE, 4)[0] == 4
    # global_total parsing
    assert parse_total("316.63Mt") == (316.63e6, 2, 1e6)
    assert parse_total("12kt")[0] == 12e3
    for bad in ("316,63Mt", "abc", "1.0 Tg"):
        try:
            parse_total(bad)
        except EdgarError:
            pass
        else:
            raise AssertionError(f"accepted bad total {bad}")
    # stats policy on a synthetic grid: zeros kept, NaN/inf fatal, negatives bounded
    import random
    rng = random.Random(7)
    vals = [0.0 if rng.random() < 0.3 else 10 ** rng.uniform(-12, 6) for _ in range(NVALUES)]
    a = array.array("f", vals)
    st = sample_stats(a)
    blob = a.tobytes() if sys.byteorder == "little" else None
    st2 = stats_by_struct(blob)
    assert st["min"] == st2["min"] and st["max"] == st2["max"] and st["zero_count"] == st2["zero_count"]
    assert st["min_positive"] == st2["min_positive"]
    assert abs(st["sum_tonnes"] - st2["sum_tonnes"]) <= 1e-9 * st["sum_tonnes"]
    # a few small negative cells are kept and counted identically by both paths
    b = array.array("f", a)
    b[12345] = -4384.33984375
    b[999] = -0.5
    sb, sb2 = sample_stats(b), stats_by_struct(b.tobytes())
    assert sb["negative_count"] == sb2["negative_count"] == 2
    assert sb["negative_sum_tonnes"] == sb2["negative_sum_tonnes"] == -4384.83984375
    assert sb["min"] == sb2["min"] == -4384.33984375
    assert sb["min_positive"] == sb2["min_positive"]
    many = array.array("f", a)
    for i in range(MAX_NEG_CELLS + 1):
        many[i * 7] = -1e-6
    heavy = array.array("f", a)
    heavy[5] = -0.01 * st["sum_tonnes"]
    for bad in (many, heavy):
        for fn in (sample_stats, lambda x: stats_by_struct(x.tobytes())):
            try:
                fn(bad)
            except EdgarError:
                pass
            else:
                raise AssertionError("accepted too many / too heavy negatives")
    for poison in (float("nan"), float("inf"), float("-inf")):
        b = array.array("f", a)
        b[12345] = poison
        try:
            sample_stats(b)
        except EdgarError:
            pass
        else:
            raise AssertionError(f"accepted poisoned grid {poison}")
    try:
        sample_stats(array.array("f", [0.0]) * NVALUES)
    except EdgarError:
        pass
    else:
        raise AssertionError("accepted all-zero grid")
    check_total({"sum_tonnes": 316.6313e6}, "316.63Mt", 2020)
    try:
        check_total({"sum_tonnes": 316.64e6}, "316.63Mt", 2020)
    except EdgarError:
        pass
    else:
        raise AssertionError("accepted wrong global total")
    # zip member check on an in-memory zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("_readme.html", "x")
        zf.writestr("EDGAR_2025_GHG_CH4_2020_TOTALS_emi.nc", b"\0" * NBYTES)
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
        check_members(zf, "EDGAR_2025_GHG_CH4_2020_TOTALS_emi.nc")
        try:
            check_members(zf, "EDGAR_2025_GHG_CH4_2022_TOTALS_emi.nc")
        except EdgarError:
            pass
        else:
            raise AssertionError("accepted wrong member name")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-zip")
    p.add_argument("--sources", required=True)
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "check-zip": cmd_check_zip,
         "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (EdgarError, h5lite.H5Error, zipfile.BadZipFile, AssertionError) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
