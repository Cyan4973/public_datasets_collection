#!/usr/bin/env python3
"""STOFS-3D-Atlantic SCHISM hotstart vertical eddy viscosity (dfv) recipe tool.

Pure standard library.  Subcommands:

  check-listings   validate the per-object ListObjectsV2 responses against sources.tsv
  check-headers    parse every downloaded 64 KiB header prefix, assert the dfv layout
  plan             print the byte ranges of the node slabs that are still missing
  check-downloads  headers + slabs: exact sizes and value policy
  build            emit one raw little-endian float64 sample per pinned slab + index
  verify           independent re-derivation (creation-order link index, separate
                   value scan, byte comparison, index/manifest consistency)

Each restart file (stofs_3d_atl.t12z.restart.nc, NetCDF4/HDF5, superblock v0,
24,962,763,195 bytes) stores dfv as a CONTIGUOUS, unfiltered little-endian
IEEE float64 array of shape (node=2926236, nVert=49).  The layout address is
read from the file's own object header (it is never hard-coded); a slab of
whole node profiles is the byte range addr + 392*n0 .. addr + 392*(n0+N) - 1.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "noaa_stofs3d_atl_schism_hotstart_vertical_eddy_viscosity_f64"
SERIES_ID = "stofs3d_atl_hotstart_dfv_offshore_f64"
SOURCES_SHA256 = "fe03bfb0f86bc3b152bdaed5a6cac0fb562a09b9e2a250cbb388990c74a050ee"

FILE_SIZE = 24_962_763_195          # mesh era 2024-05-14 .. 2026-08-16
N_NODE = 2_926_236
N_LEVEL = 49
PROFILE_BYTES = N_LEVEL * 8         # 392 bytes per node profile
DFV_BYTES = N_NODE * PROFILE_BYTES  # 1,147,084,512
HEADER_BYTES = 65_536
SLAB_NODES = 20_000
SLAB_BYTES = SLAB_NODES * PROFILE_BYTES  # 7,840,000
SLOT_BASE = 24_000
SLOT_COUNT = 24
OFFSHORE_BLOCK = (20_084, 520_000)  # always-wet leading node block (see README)
N_SAMPLES = 48
DATE0 = dt.date(2024, 6, 1)
DATE_STEP = 17
MAX_DATE_SLIP = 3
FLOOR = 1e-6                        # SCHISM diffmin
CAP = 1.0                           # SCHISM diffmax
KEY_FMT = "STOFS-3D-Atl/stofs_3d_atl.{ymd}/rerun/stofs_3d_atl.t12z.restart.nc"

ROOT_LINKS = [
    "time", "node", "elem", "side", "nVert", "ntracers", "one_new", "idry_e", "idry_s",
    "idry", "eta2", "cumsum_eta", "we", "tr_el", "su2", "sv2", "tr_nd", "tr_nd0", "q2",
    "xl", "dfv", "dfh", "dfq1", "dfq2", "iths", "ifile", "nsteps_from_cold",
]
# Datatype message of an IEEE 754 binary64 little-endian float (class 1, version 1):
# bit field 0x20 0x3f 0x00, size 8, offset 0, precision 64, exponent at 52 (11 bits),
# mantissa at 0 (52 bits), bias 1023.
F64_LE_DATATYPE = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<IHHBBBBI", 8, 0, 64, 52, 11, 0, 52, 1023)
I32_LE_DATATYPE_PREFIX = bytes([0x10, 0x08, 0x00, 0x00]) + struct.pack("<I", 4)

# Per-sample value-policy thresholds (offshore block: floor share measured < 5%).
MAX_FLOOR_SHARE = 0.50
MAX_TOP_SHARE = 0.50
MIN_DISTINCT = 10_000


class RecipeError(RuntimeError):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# --------------------------------------------------------------------------- sources
def load_sources(path: Path, check_sha: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_sha and hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        fail(f"sources.tsv SHA-256 mismatch ({hashlib.sha256(raw).hexdigest()})")
    lines = raw.decode("utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["k", "date", "key", "size", "etag", "slot", "node_start", "node_count"]:
        fail("unexpected sources.tsv header")
    rows = []
    for line in lines[1:]:
        k, date, key, size, etag, slot, start, count = line.split("\t")
        rows.append({
            "k": int(k), "date": date, "key": key, "size": int(size), "etag": etag,
            "slot": int(slot), "node_start": int(start), "node_count": int(count),
        })
    validate_sources(rows)
    return rows


def validate_sources(rows: list[dict]) -> None:
    if len(rows) != N_SAMPLES:
        fail(f"expected {N_SAMPLES} source rows, found {len(rows)}")
    seen_dates = set()
    slot_uses = collections.Counter()
    for i, row in enumerate(rows):
        if row["k"] != i:
            fail(f"row {i}: k={row['k']}")
        day = dt.date.fromisoformat(row["date"])
        nominal = DATE0 + dt.timedelta(days=DATE_STEP * i)
        if not (nominal <= day <= nominal + dt.timedelta(days=MAX_DATE_SLIP)):
            fail(f"row {i}: date {day} off the 17-day lattice (nominal {nominal})")
        if day in seen_dates:
            fail(f"duplicate date {day}")
        seen_dates.add(day)
        if row["key"] != KEY_FMT.format(ymd=day.strftime("%Y%m%d")):
            fail(f"row {i}: unexpected key {row['key']}")
        if row["size"] != FILE_SIZE:
            fail(f"row {i}: size {row['size']} is not the pinned mesh-era size {FILE_SIZE}")
        if not re.fullmatch(r"[0-9a-f]{32}-2976", row["etag"]):
            fail(f"row {i}: unexpected ETag form {row['etag']}")
        if row["slot"] != (5 * i) % SLOT_COUNT:
            fail(f"row {i}: slot {row['slot']} != (5k mod 24)")
        if row["node_start"] != SLOT_BASE + SLAB_NODES * row["slot"] or row["node_count"] != SLAB_NODES:
            fail(f"row {i}: slab geometry mismatch")
        if not (OFFSHORE_BLOCK[0] <= row["node_start"] and row["node_start"] + SLAB_NODES <= OFFSHORE_BLOCK[1]):
            fail(f"row {i}: slab leaves the offshore node block")
        slot_uses[row["slot"]] += 1
    if sorted(slot_uses) != list(range(SLOT_COUNT)) or set(slot_uses.values()) != {N_SAMPLES // SLOT_COUNT}:
        fail("slots are not used exactly twice each")


def ymd(row: dict) -> str:
    return row["date"].replace("-", "")


def paths(downloads: Path, row: dict) -> dict[str, Path]:
    tag = ymd(row)
    return {
        "listing": downloads / "listings" / f"{tag}.xml",
        "header": downloads / "headers" / f"{tag}.h5head",
        "slab": downloads / "slabs" / f"{tag}_n{row['node_start']}_c{row['node_count']}.dfv.f64",
    }


# ------------------------------------------------------------------------ listings
def cmd_check_listings(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    for row in rows:
        text = paths(downloads, row)["listing"].read_text(encoding="utf-8")
        contents = re.findall(r"<Contents>(.*?)</Contents>", text, re.S)
        if len(contents) != 1:
            fail(f"{row['date']}: listing holds {len(contents)} objects (expected exactly 1)")
        c = contents[0]
        key = re.search(r"<Key>([^<]+)</Key>", c)
        size = re.search(r"<Size>(\d+)</Size>", c)
        etag = re.search(r"<ETag>(?:&quot;|\")([^&\"]+)(?:&quot;|\")</ETag>", c)
        if not (key and size and etag):
            fail(f"{row['date']}: unparseable listing entry")
        if key.group(1) != row["key"] or int(size.group(1)) != row["size"] or etag.group(1) != row["etag"]:
            fail(
                f"{row['date']}: listing ({key.group(1)}, {size.group(1)}, {etag.group(1)}) "
                f"differs from pinned ({row['key']}, {row['size']}, {row['etag']})"
            )
    print(f"listings ok: {len(rows)} objects match key/size/ETag")


# -------------------------------------------------------------------------- header
class PrefixH5(h5lite.H5File):
    """h5lite view over only the leading bytes of a (much larger) HDF5 file."""

    def __init__(self, prefix: bytes, file_size: int):  # noqa: D401 - deliberately not calling super
        self.raw = prefix
        self.checked_blocks = 0
        if prefix[:8] != h5lite.HDF5_SIGNATURE:
            raise h5lite.H5Error("missing HDF5 signature")
        self.superblock_version = prefix[8]
        if prefix[8] != 0:
            raise h5lite.H5Error(f"superblock version {prefix[8]} (expected 0)")
        fs_ver, root_ver, _r1, sh_ver, so, sl, _r2 = struct.unpack_from("<7B", prefix, 9)
        if (fs_ver, root_ver, sh_ver, so, sl) != (0, 0, 0, 8, 8):
            raise h5lite.H5Error("unexpected superblock v0 field values")
        base, _free, eof, _driver = struct.unpack_from("<4Q", prefix, 24)
        _name_offset, self.root_addr = struct.unpack_from("<QQ", prefix, 56)
        if base != 0:
            raise h5lite.H5Error("nonzero HDF5 base address")
        if eof != file_size:
            raise h5lite.H5Error(f"superblock end-of-file {eof} != object size {file_size}")


def contiguous(f: PrefixH5, addr: int) -> tuple[dict, int, int]:
    ds = f.dataset(addr)
    lay = ds["layout_raw"]
    if ds["layout_class"] != 1 or len(lay) != 18:
        fail(f"dataset at {addr} is not a version-3 contiguous layout")
    data_addr, size = struct.unpack_from("<QQ", lay, 2)
    if ds["filters"]:
        fail(f"dataset at {addr} has a filter pipeline")
    return ds, data_addr, size


def read_scalar(f: PrefixH5, addr: int, expect_type: str) -> float | int:
    ds, data_addr, size = contiguous(f, addr)
    dtb = ds["datatype"]
    if expect_type == "f64":
        if dtb != F64_LE_DATATYPE or size != 8:
            fail("scalar is not float64 LE")
        code = "<d"
    else:
        if dtb[:8] != I32_LE_DATATYPE_PREFIX or size != 4:
            fail("scalar is not int32 LE")
        code = "<i"
    if data_addr + size > len(f.raw):
        fail("scalar data outside the header prefix")
    return struct.unpack_from(code, f.raw, data_addr)[0]


def parse_header(prefix: bytes, file_size: int = FILE_SIZE, index: str = "name") -> dict:
    """Resolve dfv through the root group's dense link storage and check its layout."""
    if len(prefix) != HEADER_BYTES:
        fail(f"header prefix has {len(prefix)} bytes (expected {HEADER_BYTES})")
    try:
        f = PrefixH5(prefix, file_size)
        links = f.links(f.root_addr, index=index)
        names = list(links)
        if index == "creation_order":
            if names != ROOT_LINKS:
                fail(f"root link creation order differs: {names}")
        elif sorted(names) != sorted(ROOT_LINKS):
            fail(f"root link set differs: {sorted(names)}")
        ds, addr, size = contiguous(f, links["dfv"])
        if ds["shape"] != (N_NODE, N_LEVEL):
            fail(f"dfv shape {ds['shape']} != {(N_NODE, N_LEVEL)}")
        if ds["datatype"] != F64_LE_DATATYPE:
            fail(f"dfv datatype {ds['datatype'].hex()} is not little-endian IEEE float64")
        if size != DFV_BYTES:
            fail(f"dfv storage size {size} != {DFV_BYTES}")
        if addr < HEADER_BYTES or addr + size > file_size:
            fail(f"dfv address {addr} outside the file body")
        for dim, n in (("node", N_NODE), ("nVert", N_LEVEL)):
            dshape = f.dataset(links[dim])["shape"]
            if dshape != (n,):
                fail(f"dimension {dim} has shape {dshape}")
        # neighbours q2/xl/dfh: same geometry, used only to confirm the dfv extent
        neighbours = {}
        for name in ("xl", "dfh"):
            nds, naddr, nsize = contiguous(f, links[name])
            if nds["shape"] != (N_NODE, N_LEVEL) or nsize != DFV_BYTES:
                fail(f"{name} geometry differs")
            neighbours[name] = naddr
        if not (neighbours["xl"] + DFV_BYTES <= addr and addr + DFV_BYTES <= neighbours["dfh"]):
            fail("dfv extent overlaps its neighbours xl/dfh")
        time_value = read_scalar(f, links["time"], "f64") if f.dataset(links["time"])["shape"] == () else None
        info = {
            "dfv_object_header": links["dfv"],
            "dfv_address": addr,
            "dfv_size": size,
            "time": time_value,
            "iths": read_scalar(f, links["iths"], "i32"),
            "ifile": read_scalar(f, links["ifile"], "i32"),
            "nsteps_from_cold": read_scalar(f, links["nsteps_from_cold"], "i32"),
            "checked_metadata_blocks": f.checked_blocks,
        }
    except (h5lite.H5Error, struct.error, KeyError, IndexError) as exc:
        fail(f"HDF5 header parse failed: {type(exc).__name__}: {exc}")
    if info["iths"] <= 0 or info["nsteps_from_cold"] < info["iths"]:
        fail(f"implausible restart counters iths={info['iths']} nsteps={info['nsteps_from_cold']}")
    return info


def slab_range(info: dict, row: dict) -> tuple[int, int]:
    start = info["dfv_address"] + PROFILE_BYTES * row["node_start"]
    end = start + PROFILE_BYTES * row["node_count"] - 1
    if end >= info["dfv_address"] + DFV_BYTES:
        fail("slab extends past the dfv array")
    return start, end


def cmd_check_headers(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    for row in rows:
        info = parse_header(paths(downloads, row)["header"].read_bytes())
        s, e = slab_range(info, row)
        print(f"{row['date']} dfv@{info['dfv_address']} slab bytes {s}-{e} nsteps_from_cold={info['nsteps_from_cold']}")
    print(f"headers ok: {len(rows)}")


def cmd_plan(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    for row in rows:
        p = paths(downloads, row)
        if p["slab"].exists() and p["slab"].stat().st_size == SLAB_BYTES:
            continue
        info = parse_header(p["header"].read_bytes())
        s, e = slab_range(info, row)
        print("\t".join([row["date"], row["key"], row["etag"], str(s), str(e), str(p["slab"])]))


# -------------------------------------------------------------------------- values
def load_values(raw: bytes) -> array.array:
    if len(raw) % 8:
        fail("byte length is not a multiple of 8")
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def value_stats(raw: bytes) -> dict:
    """Value policy shared by build and download checks."""
    vals = load_values(raw)
    n = len(vals)
    lo, hi = min(vals), max(vals)
    if not (math.isfinite(lo) and math.isfinite(hi)) or any(v != v for v in vals):
        fail("non-finite value present")
    if lo < FLOOR or hi > CAP:
        fail(f"value outside SCHISM [diffmin, diffmax] = [{FLOOR}, {CAP}]: min={lo!r} max={hi!r}")
    counts = collections.Counter(vals)
    top, top_n = counts.most_common(1)[0]
    stats = {
        "value_count": n,
        "min": lo,
        "max": hi,
        "mean": math.fsum(vals) / n,
        "floor_count": counts.get(FLOOR, 0),
        "cap_count": counts.get(CAP, 0),
        "distinct_count": len(counts),
        "top_value": top,
        "top_share": top_n / n,
    }
    stats["floor_share"] = stats["floor_count"] / n
    check_policy(stats)
    return stats


def check_policy(stats: dict) -> None:
    if stats["max"] <= stats["min"]:
        fail("constant slab")
    if stats["floor_share"] > MAX_FLOOR_SHARE:
        fail(f"floor share {stats['floor_share']:.3f} > {MAX_FLOOR_SHARE}")
    if stats["top_share"] > MAX_TOP_SHARE:
        fail(f"single-value share {stats['top_share']:.3f} > {MAX_TOP_SHARE}")
    if stats["distinct_count"] < MIN_DISTINCT:
        fail(f"only {stats['distinct_count']} distinct values")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    for row in rows:
        p = paths(downloads, row)
        info = parse_header(p["header"].read_bytes())
        slab_range(info, row)
        raw = p["slab"].read_bytes()
        if len(raw) != SLAB_BYTES:
            fail(f"{p['slab'].name}: {len(raw)} bytes != {SLAB_BYTES}")
        st = value_stats(raw)
        print(
            f"{row['date']} slot={row['slot']:2d} n0={row['node_start']} floor={st['floor_share']:.4f} "
            f"top={st['top_value']:.6g}:{st['top_share']:.4f} distinct={st['distinct_count']} max={st['max']:.4g}"
        )
    print(f"downloads ok: {len(rows)} headers + slabs")


# --------------------------------------------------------------------------- build
def sample_rel(row: dict) -> str:
    return (
        f"samples/{DATASET_ID}/{SERIES_ID}/"
        f"stofs3d_atl_{ymd(row)}_t12z_dfv_n{row['node_start']:06d}_{row['node_count']}nodes.f64"
    )


def manifest_series(manifest: Path) -> dict:
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    if data.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in data.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one dfv series")
    return series[0]


def cmd_build(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    root = Path(args.data_root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index_rows = []
    agg = collections.Counter()
    for row in rows:
        p = paths(downloads, row)
        info = parse_header(p["header"].read_bytes(), index="name")
        start, end = slab_range(info, row)
        raw = p["slab"].read_bytes()
        if len(raw) != SLAB_BYTES:
            fail(f"{p['slab'].name}: {len(raw)} bytes != {SLAB_BYTES}")
        st = value_stats(raw)
        rel = sample_rel(row)
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(root / rel)
        agg["values"] += st["value_count"]
        agg["bytes"] += len(raw)
        agg["floor"] += st["floor_count"]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "sample_axes": ["node", "level"],
            "sample_shape": [row["node_count"], N_LEVEL],
            "date": row["date"],
            "source_key": row["key"],
            "source_etag": row["etag"],
            "slot": row["slot"],
            "node_start": row["node_start"],
            "node_count": row["node_count"],
            "dfv_address": info["dfv_address"],
            "source_byte_range": [start, end],
            "iths": info["iths"],
            "ifile": info["ifile"],
            "nsteps_from_cold": info["nsteps_from_cold"],
            "min": st["min"],
            "max": st["max"],
            "mean": st["mean"],
            "floor_count": st["floor_count"],
            "floor_share": round(st["floor_share"], 6),
            "cap_count": st["cap_count"],
            "distinct_count": st["distinct_count"],
            "top_value": st["top_value"],
            "top_share": round(st["top_share"], 6),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
        print(f"{rel} floor={st['floor_share']:.4f} distinct={st['distinct_count']} max={st['max']:.4g}")
    if len({r["sha256"] for r in index_rows}) != len(index_rows):
        fail("duplicate samples")
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    with (index_dir / "samples.jsonl.tmp").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (index_dir / "samples.jsonl.tmp").rename(index_dir / "samples.jsonl")
    filt = root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    summary = {
        "samples": len(index_rows),
        "values": agg["values"],
        "bytes": agg["bytes"],
        "floor_share_overall": agg["floor"] / agg["values"],
        "floor_share_max_sample": max(r["floor_share"] for r in index_rows),
        "top_share_max_sample": max(r["top_share"] for r in index_rows),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    series = manifest_series(Path(args.manifest))
    if series.get("sample_count") != len(index_rows) or series.get("total_size_bytes") != agg["bytes"]:
        fail(
            f"manifest counts ({series.get('sample_count')}, {series.get('total_size_bytes')}) "
            f"!= realized ({len(index_rows)}, {agg['bytes']})"
        )
    print(json.dumps(summary))


# -------------------------------------------------------------------------- verify
def independent_stats(raw: bytes) -> dict:
    """Second, separately written scan (struct-unpacked per node profile)."""
    n = len(raw) // 8
    floor_count = cap_count = 0
    lo, hi = math.inf, -math.inf
    distinct: set[int] = set()
    bits_count = collections.Counter()
    total = []
    for node in range(n // N_LEVEL):
        prof = struct.unpack_from(f"<{N_LEVEL}d", raw, node * PROFILE_BYTES)
        for v in prof:
            if not math.isfinite(v):
                fail(f"non-finite value at node {node}")
            if v < FLOOR or v > CAP:
                fail(f"value {v!r} outside [{FLOOR}, {CAP}] at node {node}")
            floor_count += v == FLOOR
            cap_count += v == CAP
            lo = min(lo, v)
            hi = max(hi, v)
        total.append(math.fsum(prof))
        bits_count.update(struct.unpack_from(f"<{N_LEVEL}Q", raw, node * PROFILE_BYTES))
    distinct = set(bits_count)
    top_bits, top_n = bits_count.most_common(1)[0]
    return {
        "value_count": n,
        "min": lo,
        "max": hi,
        "mean": math.fsum(total) / n,
        "floor_count": floor_count,
        "cap_count": cap_count,
        "distinct_count": len(distinct),
        "top_value": struct.unpack("<d", struct.pack("<Q", top_bits))[0],
        "top_share": top_n / n,
        "floor_share": floor_count / n,
    }


def cmd_verify(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    root = Path(args.data_root)
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != len(rows):
        fail(f"index has {len(index_rows)} rows, sources {len(rows)}")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r)).name for r in rows)
    if on_disk != expected_names:
        fail("sample directory contents differ from the pinned sample list")
    total_bytes = total_values = floor_total = 0
    hashes = set()
    for row, rec in zip(rows, index_rows):
        p = paths(downloads, row)
        info = parse_header(p["header"].read_bytes(), index="creation_order")
        start, end = slab_range(info, row)
        sample = (root / rec["sample_path"]).read_bytes()
        slab = p["slab"].read_bytes()
        if rec["sample_path"] != sample_rel(row):
            fail(f"index path mismatch for {row['date']}")
        if sample != slab or len(sample) != SLAB_BYTES:
            fail(f"{rec['sample_path']}: sample bytes differ from the downloaded dfv slab")
        if len(sample) != (end - start + 1):
            fail("sample length differs from the header-derived byte range")
        st = independent_stats(sample)
        check_policy(st)
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(sample),
            "value_count": SLAB_NODES * N_LEVEL, "date": row["date"], "source_key": row["key"],
            "source_etag": row["etag"], "slot": row["slot"], "node_start": row["node_start"],
            "node_count": row["node_count"], "dfv_address": info["dfv_address"],
            "source_byte_range": [start, end], "nsteps_from_cold": info["nsteps_from_cold"],
            "min": st["min"], "max": st["max"], "floor_count": st["floor_count"],
            "cap_count": st["cap_count"], "distinct_count": st["distinct_count"],
            "top_value": st["top_value"], "sha256": hashlib.sha256(sample).hexdigest(),
        }
        for key, val in expect.items():
            if rec.get(key) != val:
                fail(f"{rec['sample_path']}: index field {key}={rec.get(key)!r} != recomputed {val!r}")
        if abs(rec["mean"] - st["mean"]) > 1e-12 * max(1.0, abs(st["mean"])):
            fail(f"{rec['sample_path']}: mean mismatch")
        if abs(rec["floor_share"] - st["floor_share"]) > 1e-6 or abs(rec["top_share"] - st["top_share"]) > 1e-6:
            fail(f"{rec['sample_path']}: share mismatch")
        if rec["sha256"] in hashes:
            fail("duplicate sample content")
        hashes.add(rec["sha256"])
        total_bytes += len(sample)
        total_values += st["value_count"]
        floor_total += st["floor_count"]
        print(f"ok {row['date']} n0={row['node_start']} floor={st['floor_share']:.4f} distinct={st['distinct_count']}")
    series = manifest_series(Path(args.manifest))
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        fail("manifest sample_count/total_size_bytes do not match realized output")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(
        f"verify ok: {len(rows)} samples, {total_values} values, {total_bytes} bytes, "
        f"overall floor share {floor_total / total_values:.4f}"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check-listings", "check-headers", "plan", "check-downloads", "build", "verify"):
        sp = sub.add_parser(name)
        sp.add_argument("--sources", required=True)
        sp.add_argument("--downloads", required=True)
        if name in ("build", "verify"):
            sp.add_argument("--data-root", required=True)
            sp.add_argument("--manifest", required=True)
    args = ap.parse_args()
    handler = {
        "check-listings": cmd_check_listings,
        "check-headers": cmd_check_headers,
        "plan": cmd_plan,
        "check-downloads": cmd_check_downloads,
        "build": cmd_build,
        "verify": cmd_verify,
    }[args.cmd]
    try:
        handler(args)
    except RecipeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
