#!/usr/bin/env python3
"""Decode, build and verify Cloudnet Juelich target_classification samples.

Pure standard library.  One sample per pinned daily Cloudnet "classification"
product file (Juelich / JOYCE, 2021-01-01..2021-11-16, MIRA-35 413-gate grid): the
complete ``target_classification`` (time x height) matrix, stored by CloudnetPy
as little-endian int32 with codes 0..10, emitted as uint8 in the native
row-major (time-major) order.  No remapping: every stored value must already
be one of the documented codes 0..10; a _FillValue or any other value is
fatal.

Subcommands
  selftest        synthetic HDF5 round trip (scripts/selftest_classif.py)
  check-listing   validate the files-API listing against sources.tsv
  check-file      validate one downloaded .nc (size, sha256, full decode)
  build           decode every pinned file, write samples + index
  verify          independently re-derive every sample and the index

Decode routes
  build   chunk list by recursive v1 B-tree descent (h5lite.chunk_index),
          zlib.decompress, unshuffle by strided slice assignment, int32 values
          range-checked and narrowed with array('B')
  verify  chunk list by walking the leaf level's right-sibling chain,
          streamed zlib.decompressobj, no unshuffle: the uint8 sample is taken
          directly from shuffle byte-lane 0 (the least significant byte) and
          lanes 1..3 must be all zero, which proves every int32 is in 0..255
"""
from __future__ import annotations

import argparse
import array
import hashlib
import itertools
import json
import os
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File, UNDEF  # noqa: E402

DATASET_ID = "cloudnet_juelich_target_classification_u8"
SERIES_ID = "juelich_mira35_target_classification_u8"
SOURCES_SHA256 = "d4a4032cf28e91763bfda04911ed88bb5740e0d5708cc083107d81a92475101d"
N_SOURCES = 318
SITE = "juelich"
PRODUCT = "classification"

# Datatype messages as written by HDF5 1.14 / netCDF 4.9
I32_LE = bytes.fromhex("100800000400000000002000")  # fixed-point, signed, LE, 4 bytes
F32_LE = bytes.fromhex("11201f000400000000002000170800177f000000")
NC_FILL_INT = -2147483647
N_CODES = 11  # codes 0..10

DEFINITION = (
    "\nValue 0: Clear sky."
    "\nValue 1: Cloud liquid droplets only."
    "\nValue 2: Drizzle or rain."
    "\nValue 3: Drizzle or rain coexisting with cloud liquid droplets."
    "\nValue 4: Ice particles."
    "\nValue 5: Ice coexisting with supercooled liquid droplets."
    "\nValue 6: Melting ice particles."
    "\nValue 7: Melting ice particles coexisting with cloud liquid droplets."
    "\nValue 8: Aerosol particles, no cloud or precipitation."
    "\nValue 9: Insects, no cloud or precipitation."
    "\nValue 10: Aerosol coexisting with insects, no cloud or precipitation."
)

INSTRUMENT_PIDS = "\n".join([
    "https://hdl.handle.net/21.12132/3.0366fa69504f4bd6",  # METEK MIRA-35 cloud radar
    "https://hdl.handle.net/21.12132/3.1668271e8d364263",  # RPG HATPRO microwave radiometer
    "https://hdl.handle.net/21.12132/3.2a1ca46ed70c4929",  # OTT Parsivel2 disdrometer
    "https://hdl.handle.net/21.12132/3.324507c6ce8e489c",  # Lufft CHM15k ceilometer
])

REAL_SPEC = {
    "n_height": 413,
    # sha256 of the 413 little-endian float32 heights (254.904 .. 15077.016 m
    # above mean sea level, ~35.98 m steps), identical in the probed files
    "height_sha256": "90e324a2460f2cbacddec2d25fd82ee216c08ec7c6db561ed012a2828a35f84a",
    "slots_per_day": 2880,  # 30 s grid
    "dt_s": 30.0,
    "dt_tol_s": 0.05,
    "min_dt_s": 29.5,
    "globals": {
        "cloudnet_file_type": "classification",
        "cloudnetpy_version": "1.96.5",
        "cloudnet_processing_version": "2.65.8",
        "location": "Jülich",
        "title": "Classification products from Jülich",
        "Conventions": "CF-1.8",
        "source": "ECMWF Integrated Forecast System (IFS)\nLufft CHM15k\nMETEK MIRA-35\n"
                  "OTT HydroMet Parsivel2\nRPG-Radiometer Physics HATPRO",
        "source_instrument_pids": INSTRUMENT_PIDS,
    },
    "target_attrs": {
        "units": "1",
        "long_name": "Target classification",
        "definition": DEFINITION,
    },
}

DECODE_ERRORS = (H5Error, ValueError, KeyError, IndexError, struct.error, zlib.error, TypeError)


class RecipeError(ValueError):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# ---------------------------------------------------------------- sources
SOURCE_HEADER = ["date", "uuid", "filename", "size", "sha256", "coverage", "categorize_uuid", "radar_uuid"]


def load_sources(path: Path, check_pin: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_pin:
        actual = hashlib.sha256(raw).hexdigest()
        if actual != SOURCES_SHA256:
            fail(f"sources.tsv sha256 {actual} != pinned {SOURCES_SHA256}")
    lines = raw.decode("utf-8").splitlines()
    if lines[0].split("\t") != SOURCE_HEADER:
        fail(f"unexpected sources.tsv header {lines[0]!r}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split("\t")
        row = dict(zip(SOURCE_HEADER, f))
        if row["filename"] != f"{row['date'].replace('-', '')}_juelich_classification.nc":
            fail(f"unexpected filename {row['filename']} for {row['date']}")
        row["size"] = int(row["size"])
        row["coverage_str"] = row["coverage"]
        row["coverage"] = float(row["coverage"])
        rows.append(row)
    dates = [r["date"] for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        fail("sources.tsv dates must be unique and sorted")
    if len(rows) != N_SOURCES:
        fail(f"expected {N_SOURCES} pinned files, found {len(rows)}")
    return rows


def nc_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / row["filename"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------ chunk lists
def chunks_descent(f: H5File, btree: int, rank: int) -> list[tuple[int, int, tuple[int, ...], int]]:
    entries, _final = f.chunk_index(btree, rank)
    return entries


def chunks_siblings(f: H5File, btree: int, rank: int) -> list[tuple[int, int, tuple[int, ...], int]]:
    """Leftmost descent to level 0, then follow right-sibling pointers."""
    raw = f.raw
    key_size = 8 + 8 * rank
    node = btree
    while True:
        if raw[node:node + 4] != b"TREE" or raw[node + 4] != 1:
            raise H5Error(f"not a raw-data chunk B-tree node at {node}")
        if raw[node + 5] == 0:
            break
        if struct.unpack_from("<H", raw, node + 6)[0] == 0:
            raise H5Error("empty internal B-tree node")
        node = struct.unpack_from("<Q", raw, node + 24 + key_size)[0]
    out = []
    left_expected = UNDEF
    seen = set()
    while node != UNDEF:
        if node in seen:
            raise H5Error("B-tree sibling loop")
        seen.add(node)
        if raw[node:node + 4] != b"TREE" or raw[node + 4] != 1 or raw[node + 5] != 0:
            raise H5Error(f"sibling at {node} is not a level-0 chunk node")
        used, left, right = struct.unpack_from("<HQQ", raw, node + 6)
        if left != left_expected:
            raise H5Error("B-tree left-sibling pointer mismatch")
        pos = node + 24
        for _ in range(used):
            size, mask = struct.unpack_from("<II", raw, pos)
            offsets = struct.unpack_from(f"<{rank}Q", raw, pos + 8)
            child = struct.unpack_from("<Q", raw, pos + key_size)[0]
            out.append((size, mask, offsets, child))
            pos += key_size + 8
        left_expected = node
        node = right
    return out


# ------------------------------------------------------- filters/unshuffle
def inflate_whole(buf: bytes) -> bytes:
    return zlib.decompress(buf)


def inflate_streamed(buf: bytes) -> bytes:
    d = zlib.decompressobj()
    parts = []
    for i in range(0, len(buf), 1 << 16):
        parts.append(d.decompress(buf[i:i + (1 << 16)]))
    parts.append(d.flush())
    if not d.eof or d.unused_data:
        raise zlib.error("deflate stream not cleanly terminated")
    return b"".join(parts)


def unshuffle_slices(buf: bytes, size: int = 4) -> bytes:
    n = len(buf) // size
    out = bytearray(buf)
    for j in range(size):
        out[j:n * size:size] = buf[j * n:(j + 1) * n]
    return bytes(out)


def unshuffle_lanes(buf: bytes, size: int = 4) -> bytes:
    n = len(buf) // size
    lanes = [bytes(buf[j * n:(j + 1) * n]) for j in range(size)]
    return bytes(itertools.chain.from_iterable(zip(*lanes))) + bytes(buf[n * size:])


# ----------------------------------------------------------------- decode
def _layout(ds: dict) -> tuple[tuple[int, ...], tuple[int, ...]]:
    shape = tuple(ds["shape"])
    rank = len(shape)
    if ds.get("layout_class") != 2:
        fail("dataset is not chunked")
    cdims = tuple(ds["chunk_dims"])
    if len(cdims) != rank + 1 or cdims[-1] != 4:
        fail(f"unexpected chunk dims {cdims}")
    filters = ds["filters"]
    if [fid for fid, _fl, _cd in filters] != [2, 1] or tuple(filters[0][2]) != (4,):
        fail(f"filter pipeline {filters} is not [shuffle(4), deflate]")
    if rank not in (1, 2):
        fail("rank must be 1 or 2")
    return shape, cdims[:rank]


def _check_entries(entries, shape, cdims, raw_len) -> None:
    rank = len(shape)
    expected = 1
    for s, c in zip(shape, cdims):
        expected *= -(-s // c)
    if len(entries) != expected:
        fail(f"{len(entries)} chunks, expected {expected}")
    seen = set()
    for size, mask, offsets, addr in entries:
        offs = tuple(offsets[:rank])
        if offsets[rank] != 0 or mask != 0:
            fail(f"chunk {offsets} has element offset or filter mask set")
        if offs in seen:
            fail(f"duplicate chunk {offs}")
        seen.add(offs)
        for o, s, c in zip(offs, shape, cdims):
            if o % c or o >= s:
                fail(f"misaligned/out-of-range chunk {offs}")
        if addr + size > raw_len:
            fail("chunk exceeds file")


def _place(out: bytearray, data: bytes, offs, shape, cdims, esize: int) -> None:
    """Copy the in-bounds part of one decoded chunk into the row-major array."""
    if len(shape) == 1:
        m = min(cdims[0], shape[0] - offs[0])
        out[offs[0] * esize:(offs[0] + m) * esize] = data[:m * esize]
        return
    r0, c0 = offs
    m = min(cdims[1], shape[1] - c0)
    for r in range(min(cdims[0], shape[0] - r0)):
        src = r * cdims[1] * esize
        dst = ((r0 + r) * shape[1] + c0) * esize
        out[dst:dst + m * esize] = data[src:src + m * esize]


def assemble4(f: H5File, ds: dict, route: str) -> bytes:
    """Full 4-byte-element array (row-major, little-endian element bytes)."""
    shape, cdims = _layout(ds)
    rank = len(shape)
    if route == "descent":
        entries = chunks_descent(f, ds["chunk_btree"], rank + 1)
        inflate, unshuffle = inflate_whole, unshuffle_slices
    else:
        entries = chunks_siblings(f, ds["chunk_btree"], rank + 1)
        inflate, unshuffle = inflate_streamed, unshuffle_lanes
    _check_entries(entries, shape, cdims, len(f.raw))
    total = 1
    for s in shape:
        total *= s
    chunk_values = 1
    for c in cdims:
        chunk_values *= c
    out = bytearray(total * 4)
    for size, _mask, offsets, addr in entries:
        data = unshuffle(inflate(f.raw[addr:addr + size]))
        if len(data) != chunk_values * 4:
            fail(f"chunk {offsets} inflated to {len(data)} bytes, expected {chunk_values * 4}")
        _place(out, data, offsets[:rank], shape, cdims, 4)
    return bytes(out)


def assemble_lane0(f: H5File, ds: dict) -> bytes:
    """Verify route for the int32 code matrix: uint8 values read from shuffle
    byte-lane 0; lanes 1..3 (bytes 1..3 of every little-endian int32) must be
    zero.  Sibling-chain chunk walk and streamed inflate."""
    shape, cdims = _layout(ds)
    rank = len(shape)
    entries = chunks_siblings(f, ds["chunk_btree"], rank + 1)
    _check_entries(entries, shape, cdims, len(f.raw))
    total = 1
    for s in shape:
        total *= s
    n = 1
    for c in cdims:
        n *= c
    out = bytearray(total)
    zero = bytes(n)
    for size, _mask, offsets, addr in entries:
        data = inflate_streamed(f.raw[addr:addr + size])
        if len(data) != n * 4:
            fail(f"chunk {offsets} inflated to {len(data)} bytes, expected {n * 4}")
        lane0 = data[:n]
        offs = tuple(offsets[:rank])
        padded = any(o + c > s for o, c, s in zip(offs, cdims, shape))
        if not padded:
            if data[n:] != zero * 3:
                fail(f"value outside 0..255 in chunk {offsets}")
        else:
            # padded edge chunk: only the in-bounds elements must be small
            rows = min(cdims[0], shape[0] - offs[0]) if rank == 2 else 1
            width = min(cdims[-1], shape[-1] - offs[-1])
            stride = cdims[-1] if rank == 2 else 0
            for j in (1, 2, 3):
                lane = data[j * n:(j + 1) * n]
                for r in range(rows):
                    if any(lane[r * stride:r * stride + width]):
                        fail(f"value outside 0..255 in chunk {offsets}")
        _place(out, lane0, offsets[:rank], shape, cdims, 1)
    return bytes(out)


def _f32(b: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def narrow_codes(b: bytes) -> bytes:
    """Build route: int32 -> uint8; every value must be a code 0..10."""
    a = array.array("i")
    if a.itemsize != 4:
        fail("platform int is not 32-bit")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    lo, hi = min(a), max(a)
    if lo < 0 or hi >= N_CODES:
        bad = sum(1 for v in a if not 0 <= v < N_CODES)
        fills = a.count(NC_FILL_INT)
        fail(f"{bad} values outside codes 0..10 (of which {fills} are _FillValue); range [{lo}, {hi}]")
    return array.array("B", a).tobytes()


def decode_file(raw: bytes, row: dict, spec: dict, route: str) -> dict:
    """Decode and validate one daily file; returns the uint8 matrix and metadata."""
    f = H5File(raw)
    links = f.links(f.root_addr)
    for name in ("target_classification", "time", "height"):
        if name not in links:
            fail(f"root group lacks {name}")
    g = f.attributes(f.root_addr)
    for key, value in spec["globals"].items():
        if g.get(key) != value:
            fail(f"global {key}={g.get(key)!r}, expected {value!r}")
    if g.get("file_uuid") != row["uuid"]:
        fail(f"file_uuid {g.get('file_uuid')!r} != pinned {row['uuid']}")
    if g.get("source_file_uuids") != row["categorize_uuid"]:
        fail(f"source_file_uuids {g.get('source_file_uuids')!r} != pinned categorize {row['categorize_uuid']}")
    y, m, d = row["date"].split("-")
    if (g.get("year"), g.get("month"), g.get("day")) != (y, m, d):
        fail(f"file date {g.get('year')}-{g.get('month')}-{g.get('day')} != {row['date']}")

    tds = f.dataset(links["target_classification"])
    if tds["datatype"] != I32_LE:
        fail(f"target_classification datatype {tds['datatype'].hex()} is not int32 LE")
    if len(tds["shape"]) != 2:
        fail("target_classification is not rank 2")
    n_time, n_height = tds["shape"]
    expected_rows = round(row["coverage"] * spec["slots_per_day"])
    if n_height != spec["n_height"] or n_time != expected_rows or n_time < 1:
        fail(f"shape {(n_time, n_height)} != ({expected_rows}, {spec['n_height']}) from pinned coverage")
    attrs = f.attributes(links["target_classification"])
    for key, value in spec["target_attrs"].items():
        if attrs.get(key) != value:
            fail(f"target_classification {key}={attrs.get(key)!r}, expected {value!r}")
    if attrs.get("_FillValue") != [NC_FILL_INT]:
        fail(f"target_classification _FillValue {attrs.get('_FillValue')!r}")

    axes = {}
    for name, n in (("time", n_time), ("height", n_height)):
        ds = f.dataset(links[name])
        if ds["datatype"] != F32_LE or tuple(ds["shape"]) != (n,):
            fail(f"{name} axis is not float32 of length {n}")
        axes[name] = _f32(assemble4(f, ds, route))
    if f.attributes(links["time"]).get("units") != f"hours since {row['date']} 00:00:00 +00:00":
        fail("unexpected time units")
    if f.attributes(links["height"]).get("units") != "m":
        fail("unexpected height units")
    t, h = axes["time"], axes["height"]
    height_sha = hashlib.sha256(h.tobytes() if sys.byteorder == "little" else struct.pack(f"<{len(h)}f", *h)).hexdigest()
    if height_sha != spec["height_sha256"]:
        fail(f"height grid sha256 {height_sha} != pinned {spec['height_sha256']}")
    if not all(0.0 <= v < 24.0 for v in t):
        fail("time outside [0, 24) h")
    dts = [(t[i + 1] - t[i]) * 3600.0 for i in range(len(t) - 1)]
    max_gap = 0.0
    if dts:
        if min(dts) < spec["min_dt_s"]:
            fail(f"profile interval {min(dts):.3f} s < {spec['min_dt_s']} s")
        med = sorted(dts)[len(dts) // 2]
        if abs(med - spec["dt_s"]) > spec["dt_tol_s"]:
            fail(f"median profile interval {med:.3f} s != {spec['dt_s']} s")
        max_gap = max(dts)

    if route == "descent":
        codes = narrow_codes(assemble4(f, tds, "descent"))
    else:
        codes = assemble_lane0(f, tds)
        if max(codes) >= N_CODES:
            fail(f"code {max(codes)} outside 0..10")
    if len(codes) != n_time * n_height:
        fail("code matrix size mismatch")
    return {
        "codes": codes,
        "n_time": n_time,
        "n_height": n_height,
        "time_first_h": round(t[0], 6),
        "time_last_h": round(t[-1], 6),
        "max_gap_s": round(max_gap, 2),
        "chunk_dims": list(tds["chunk_dims"][:2]),
        "deflate_level": tds["filters"][1][2][0] if tds["filters"][1][2] else None,
    }


# ------------------------------------------------------------------ stats
def sample_stats(codes: bytes) -> dict:
    counts = [codes.count(bytes([k])) for k in range(N_CODES)]
    n = len(codes)
    if sum(counts) != n:
        fail("values outside codes 0..10")
    present = [k for k in range(N_CODES) if counts[k]]
    if len(present) < 2:
        fail(f"degenerate (constant) sample: codes present {present}")
    dominant = max(range(N_CODES), key=lambda k: counts[k])
    return {
        "value_count": n,
        "class_counts": counts,
        "min": present[0],
        "max": present[-1],
        "distinct_codes": len(present),
        "dominant_code": dominant,
        "dominant_fraction": round(counts[dominant] / n, 6),
    }


# ------------------------------------------------------------- commands
def cmd_check_listing(args) -> None:
    rows = load_sources(Path(args.sources))
    listing = json.loads(Path(args.listing).read_text(encoding="utf-8"))
    if not isinstance(listing, list):
        fail("files API listing is not a JSON array")
    by_uuid = {r.get("uuid"): r for r in listing}
    for row in rows:
        rec = by_uuid.get(row["uuid"])
        if rec is None:
            fail(f"{row['date']}: pinned uuid {row['uuid']} absent from the files API listing")
        expected_url = f"https://cloudnet.fmi.fi/api/download/product/{row['uuid']}/{row['filename']}"
        checks = {
            "filename": (rec.get("filename"), row["filename"]),
            "measurementDate": (rec.get("measurementDate"), row["date"]),
            "checksum": (rec.get("checksum"), row["sha256"]),
            "size": (int(rec.get("size", -1)), row["size"]),
            "site.id": ((rec.get("site") or {}).get("id"), SITE),
            "product.id": ((rec.get("product") or {}).get("id"), PRODUCT),
            "volatile": (rec.get("volatile"), False),
            "legacy": (rec.get("legacy"), False),
            "tombstoneReason": (rec.get("tombstoneReason"), None),
            "format": (rec.get("format"), "HDF5 (NetCDF4)"),
            "downloadUrl": (rec.get("downloadUrl"), expected_url),
        }
        for key, (got, want) in checks.items():
            if got != want:
                fail(f"{row['date']}: API {key}={got!r}, pinned {want!r}")
        if abs(float(rec.get("coverage", -1)) - row["coverage"]) > 1e-6:
            fail(f"{row['date']}: API coverage {rec.get('coverage')} != pinned {row['coverage']}")
    print(f"listing ok: {len(rows)} pinned files present and unchanged ({len(listing)} listed)")


def cmd_check_file(args) -> None:
    rows = {r["date"]: r for r in load_sources(Path(args.sources))}
    row = rows[args.date]
    path = Path(args.file)
    if path.stat().st_size != row["size"]:
        fail(f"{row['date']}: size {path.stat().st_size} != pinned {row['size']}")
    digest = sha256_file(path)
    if digest != row["sha256"]:
        fail(f"{row['date']}: sha256 {digest} != pinned {row['sha256']}")
    info = decode_file(path.read_bytes(), row, REAL_SPEC, "descent")
    stats = sample_stats(info["codes"])
    print(f"file ok {row['date']} shape=({info['n_time']},{info['n_height']}) "
          f"codes={stats['distinct_codes']} dominant={stats['dominant_code']}@{stats['dominant_fraction']:.3f}")


def run_selftest() -> None:
    import selftest_classif
    selftest_classif.main(quiet=True)
    print("selftest ok")


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'].replace('-', '')}_juelich_target_classification.u8.bin"


def index_row(row: dict, info: dict, stats: dict, sample_sha: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(row),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": stats["value_count"],
        "value_count": stats["value_count"],
        "shape": [info["n_time"], info["n_height"]],
        "axes": ["time", "height"],
        "measurement_date": row["date"],
        "source_uuid": row["uuid"],
        "source_filename": row["filename"],
        "source_sha256": row["sha256"],
        "categorize_uuid": row["categorize_uuid"],
        "radar_uuid": row["radar_uuid"],
        "coverage": row["coverage"],
        "cloudnetpy_version": REAL_SPEC["globals"]["cloudnetpy_version"],
        "chunk_dims": info["chunk_dims"],
        "deflate_level": info["deflate_level"],
        "time_first_h": info["time_first_h"],
        "time_last_h": info["time_last_h"],
        "max_gap_s": info["max_gap_s"],
        "height_sha256": REAL_SPEC["height_sha256"],
        "fill_count": 0,
        "class_counts": stats["class_counts"],
        "min": stats["min"],
        "max": stats["max"],
        "distinct_codes": stats["distinct_codes"],
        "dominant_code": stats["dominant_code"],
        "dominant_fraction": stats["dominant_fraction"],
        "sample_sha256": sample_sha,
    }


def family_summary(index_rows: list[dict]) -> dict:
    counts = [0] * N_CODES
    for r in index_rows:
        for k in range(N_CODES):
            counts[k] += r["class_counts"][k]
    total = sum(counts)
    values = sorted(r["value_count"] for r in index_rows)
    return {
        "dataset_id": DATASET_ID,
        "samples": len(index_rows),
        "total_values": total,
        "total_bytes": total,
        "median_values": values[len(values) // 2],
        "min_values": values[0],
        "max_values": values[-1],
        "class_counts": counts,
        "class_fractions": [round(c / total, 6) for c in counts],
        "fill_values": 0,
        "time_lengths_min_max": [min(r["shape"][0] for r in index_rows), max(r["shape"][0] for r in index_rows)],
        "chunk_dims": sorted({tuple(r["chunk_dims"]) for r in index_rows}),
    }


def cmd_build(args) -> None:
    run_selftest()
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    index_rows = []
    sample_hashes = set()
    for row in rows:
        path = nc_path(downloads, row)
        if not path.is_file() or path.stat().st_size != row["size"] or sha256_file(path) != row["sha256"]:
            fail(f"{row['date']}: missing or unverified local file {path}; run download.sh")
        info = decode_file(path.read_bytes(), row, REAL_SPEC, "descent")
        stats = sample_stats(info["codes"])
        sha = hashlib.sha256(info["codes"]).hexdigest()
        if sha in sample_hashes:
            fail(f"{row['date']}: duplicate sample content")
        sample_hashes.add(sha)
        target = data_root / sample_rel(row)
        tmp = target.with_suffix(".part")
        tmp.write_bytes(info["codes"])
        os.replace(tmp, target)
        index_rows.append(index_row(row, info, stats, sha))
        print(f"{row['date']} shape=({info['n_time']},{info['n_height']}) chunks={info['chunk_dims']} "
              f"codes={stats['distinct_codes']} dominant={stats['dominant_code']}@{stats['dominant_fraction']:.3f} "
              f"gap={info['max_gap_s']}s", flush=True)
    index_dir = data_root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    with open(index_dir / "samples.jsonl.part", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.part", index_dir / "samples.jsonl")
    summary = family_summary(index_rows)
    filtered = data_root / "filtered" / DATASET_ID
    filtered.mkdir(parents=True, exist_ok=True)
    (filtered / "ingest_stats.json").write_text(json.dumps(summary, indent=1, default=list) + "\n", encoding="utf-8")
    print(json.dumps(summary, default=list))


def cmd_verify(args) -> None:
    run_selftest()
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r["measurement_date"] for r in index] != [r["date"] for r in rows]:
        fail("index dates do not match sources.tsv")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    expected_files = {Path(sample_rel(r)).name for r in rows}
    actual_files = {p.name for p in out_dir.iterdir()}
    if actual_files != expected_files:
        fail(f"sample directory mismatch: extra={sorted(actual_files - expected_files)[:5]} "
             f"missing={sorted(expected_files - actual_files)[:5]}")
    hashes = set()
    for row, irow in zip(rows, index):
        path = nc_path(downloads, row)
        if path.stat().st_size != row["size"] or sha256_file(path) != row["sha256"]:
            fail(f"{row['date']}: source file changed")
        info = decode_file(path.read_bytes(), row, REAL_SPEC, "siblings")
        if irow["sample_path"] != sample_rel(row):
            fail(f"{row['date']}: unexpected sample_path")
        sample = (data_root / irow["sample_path"]).read_bytes()
        if sample != info["codes"]:
            fail(f"{row['date']}: sample bytes differ from independent re-decode")
        stats = sample_stats(sample)
        sha = hashlib.sha256(sample).hexdigest()
        expect = index_row(row, info, stats, sha)
        for key, value in expect.items():
            if irow.get(key) != value:
                fail(f"{row['date']}: index {key}={irow.get(key)!r} != recomputed {value!r}")
        if sha in hashes:
            fail(f"{row['date']}: duplicate sample")
        hashes.add(sha)
    summary = family_summary(index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    total = sum(r["sample_size_bytes"] for r in index)
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total}")
    if summary["median_values"] < 1000 or total > 1_000_000_000 or total < 100_000:
        fail("floor or cap violated")
    present = [k for k in range(N_CODES) if summary["class_counts"][k]]
    if len(present) < 6:
        fail(f"family uses only codes {present}; expected a full classification climatology")
    if max(summary["class_fractions"]) >= 0.999:
        fail("family is degenerate (one code >= 99.9%)")
    print(json.dumps({k: summary[k] for k in ("samples", "total_values", "median_values", "class_fractions")}))
    print(f"verify ok samples={len(index)} values={summary['total_values']} bytes={total}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-listing")
    p.add_argument("--sources", required=True)
    p.add_argument("--listing", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--sources", required=True)
    p.add_argument("--date", required=True)
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            run_selftest()
        elif args.cmd == "check-listing":
            cmd_check_listing(args)
        elif args.cmd == "check-file":
            cmd_check_file(args)
        elif args.cmd == "build":
            cmd_build(args)
        elif args.cmd == "verify":
            cmd_verify(args)
    except (RecipeError,) + DECODE_ERRORS as exc:
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
