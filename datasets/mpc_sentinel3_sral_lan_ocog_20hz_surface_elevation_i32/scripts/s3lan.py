#!/usr/bin/env python3
"""Sentinel-3 SR_2_LAN standard-measurement reader for elevation_ocog_20_ku.

Pure standard library.  Commands:

  s3lan.py validate <file.nc> <expected_sen3_name>   (download.sh)
  s3lan.py build --data-root DIR --recipe-dir DIR    (build.sh)
  s3lan.py selftest                                  (synthetic chunk test)

The HDF5 metadata walk uses scripts/h5lite.py.  The chunked-dataset decoder
(describe / unshuffle / decode_chunk / assemble / read_array) is copied from
the accepted recipe datasets/mpc_sentinel3_sral_sar_ku_waveform_u16/scripts/
s3wf.py: version-1 chunk B-tree leaves -> per-chunk filter pipeline reversal
(deflate via zlib, then HDF5 byte shuffle) -> placement of each chunk into a
C-order array with edge-chunk cropping.

Output: the stored int32 values of elevation_ocog_20_ku (1e-4 m units, not
unpacked), _FillValue records removed, in along-track time order.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "mpc_sentinel3_sral_lan_ocog_20hz_surface_elevation_i32"
SERIES_ID = "s3_sral_lan_ocog_elevation_20hz_i32"
VAR = "elevation_ocog_20_ku"
FILL = 2147483647
SCALE = 0.0001
OFFSET = 0.0
LONG_NAME = "corrected altimeter elevation from OCOG (ice-1) retracker : 20 Hz Ku band"
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
EXPECTED_SAMPLES = 240
MIN_RECORDS = 1000
MAX_FILL_FRACTION = 0.5
MIN_DISTINCT = 1000
ICE_THRESHOLD = 10_000_000          # 1,000 m in 1e-4 m units
LOW_ICE_FLAG_FRACTION = 0.05        # flag (not fail) samples with < 5% of values above 1,000 m
AUX = (("time_20_ku", "float", 8), ("surf_type_20_ku", "int", 1), ("instr_op_mode_20_ku", "int", 1))


# --------------------------------------------------------------------- decode
def describe(f: H5File, addr: int) -> dict:
    info = f.dataset(addr)
    dt = info["datatype"]
    klass, version = dt[0] & 0x0F, dt[0] >> 4
    size = struct.unpack_from("<I", dt, 4)[0]
    if klass == 0:
        if dt[1] & 0x01:
            raise H5Error("big-endian integer dataset")
        kind = "int" if dt[1] & 0x08 else "uint"
    elif klass == 1:
        if dt[1] & 0x01:
            raise H5Error("big-endian float dataset")
        kind = "float"
    else:
        raise H5Error(f"datatype class {klass} out of scope")
    info.update(kind=kind, size=size, dt_version=version)
    return info


def unshuffle(data: bytes, element_size: int) -> bytes:
    if element_size == 1:
        return data
    if len(data) % element_size:
        raise H5Error("shuffled chunk length is not a multiple of the element size")
    n = len(data) // element_size
    out = bytearray(len(data))
    for lane in range(element_size):
        out[lane::element_size] = data[lane * n:(lane + 1) * n]
    return bytes(out)


def decode_chunk(stored: bytes, filters: list, mask: int, element_size: int, expected: int) -> bytes:
    data = stored
    for index in range(len(filters) - 1, -1, -1):
        if mask & (1 << index):
            continue
        filter_id, _flags, values = filters[index]
        if filter_id == FILTER_DEFLATE:
            data = zlib.decompress(data)
        elif filter_id == FILTER_SHUFFLE:
            if values and values[0] != element_size:
                raise H5Error("shuffle element size disagrees with datatype")
            data = unshuffle(data, element_size)
        else:
            raise H5Error(f"filter {filter_id} out of scope")
    if len(data) != expected:
        raise H5Error(f"decoded chunk has {len(data)} bytes, expected {expected}")
    return data


def assemble(shape: tuple, chunk_dims: tuple, element_size: int, chunks) -> bytes:
    """chunks: iterable of (offsets tuple (rank), decoded chunk bytes)."""
    rank = len(shape)
    if rank not in (1, 2) or len(chunk_dims) != rank:
        raise H5Error("only rank-1 and rank-2 chunked datasets are supported")
    es = element_size
    if rank == 1:
        shape2, cdims2 = (shape[0], 1), (chunk_dims[0], 1)
    else:
        shape2, cdims2 = tuple(shape), tuple(chunk_dims)
    rows, cols = shape2
    crows, ccols = cdims2
    out = bytearray(rows * cols * es)
    expected_chunks = {(r, c) for r in range(0, rows, crows) for c in range(0, cols, ccols)}
    seen = set()
    for offsets, data in chunks:
        r0, c0 = (offsets[0], 0) if rank == 1 else (offsets[0], offsets[1])
        if (r0, c0) not in expected_chunks or (r0, c0) in seen:
            raise H5Error(f"unexpected or duplicate chunk at {offsets}")
        seen.add((r0, c0))
        vr = min(crows, rows - r0)
        vc = min(ccols, cols - c0)
        row_bytes = ccols * es
        take = vc * es
        if vc == ccols and c0 == 0 and cols == ccols:
            out[r0 * cols * es:(r0 + vr) * cols * es] = data[:vr * row_bytes]
            continue
        for r in range(vr):
            dst = ((r0 + r) * cols + c0) * es
            src = r * row_bytes
            out[dst:dst + take] = data[src:src + take]
    if seen != expected_chunks:
        raise H5Error(f"{len(expected_chunks) - len(seen)} chunks missing (unwritten chunks are out of scope)")
    return bytes(out)


def read_array(f: H5File, info: dict) -> bytes:
    if info["layout_class"] != 2:
        raise H5Error("dataset is not chunked")
    shape = info["shape"]
    rank = len(shape)
    chunk_dims = tuple(info["chunk_dims"][:rank])
    if info["chunk_dims"][rank] != info["size"]:
        raise H5Error("chunk element-size dimension disagrees with datatype")
    entries, _final = f.chunk_index(info["chunk_btree"], rank + 1)
    expected = info["size"]
    for d in chunk_dims:
        expected *= d

    def gen():
        for stored_size, mask, offsets, addr in entries:
            if offsets[rank] != 0:
                raise H5Error("chunk key has nonzero element offset")
            if addr + stored_size > len(f.raw):
                raise H5Error("chunk exceeds file")
            yield offsets[:rank], decode_chunk(f.raw[addr:addr + stored_size], info["filters"], mask, info["size"], expected)

    return assemble(shape, chunk_dims, info["size"], gen())


def open_product(path: Path) -> tuple[H5File, dict, dict]:
    f = H5File(path.read_bytes())
    return f, f.links(f.root_addr), f.attributes(f.root_addr)


def check_structure(f: H5File, root: dict, gattrs: dict) -> dict:
    """Semantic checks shared by download validation and build."""
    for name in (VAR,) + tuple(a[0] for a in AUX):
        if name not in root:
            raise H5Error(f"variable {name} missing")
    product = gattrs.get("product_name")
    if not isinstance(product, str) or not product.endswith("_O_NT_004.SEN3") or "_SR_2_LAN____" not in product:
        raise H5Error(f"product_name {product!r} is not an SR_2_LAN NT baseline-004 product")
    source = gattrs.get("source")
    if not isinstance(source, str) or not source.startswith("IPF-SM-2 "):
        raise H5Error(f"source {source!r} is not IPF-SM-2")
    refs = gattrs.get("references")
    if not isinstance(refs, str) or "Level 2 Land" not in refs:
        raise H5Error(f"references {refs!r} is not the SRAL-MWR Level 2 Land format")
    elev = describe(f, root[VAR])
    if elev["kind"] != "int" or elev["size"] != 4:
        raise H5Error(f"{VAR} is {elev['kind']}{elev['size'] * 8}, expected little-endian int32")
    if len(elev["shape"]) != 1 or elev["shape"][0] < MIN_RECORDS:
        raise H5Error(f"{VAR} shape {elev['shape']} is not [time_20_ku] with >= {MIN_RECORDS} records")
    if [fid for fid, _fl, _v in elev["filters"]] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise H5Error(f"{VAR} filter pipeline {elev['filters']} is not shuffle+deflate")
    attrs = f.attributes(root[VAR])
    if attrs.get("_FillValue") != [FILL]:
        raise H5Error(f"{VAR} _FillValue {attrs.get('_FillValue')!r} != {FILL}")
    if attrs.get("scale_factor") != [SCALE]:
        raise H5Error(f"{VAR} scale_factor {attrs.get('scale_factor')!r} != {SCALE}")
    if attrs.get("add_offset") != [OFFSET]:
        raise H5Error(f"{VAR} add_offset {attrs.get('add_offset')!r} != {OFFSET}")
    if attrs.get("units") != "m":
        raise H5Error(f"{VAR} units {attrs.get('units')!r}")
    if attrs.get("long_name") != LONG_NAME:
        raise H5Error(f"{VAR} long_name {attrs.get('long_name')!r}")
    n = elev["shape"][0]
    aux = {}
    for name, kind, size in AUX:
        info = describe(f, root[name])
        if info["shape"] != (n,) or info["kind"] != kind or info["size"] != size:
            raise H5Error(f"{name} is {info['kind']}{info['size'] * 8}{info['shape']}, expected {kind}{size * 8}({n},)")
        aux[name] = info
    return {"elev": elev, "aux": aux, "records": n, "product_name": product, "ipf_source": source,
            "mission_name": gattrs.get("mission_name"), "institution": gattrs.get("institution"),
            "cycle_number": gattrs.get("cycle_number"), "pass_number": gattrs.get("pass_number")}


def to_int32(raw: bytes) -> array:
    a = array("i")
    if a.itemsize != 4:
        raise SystemExit("platform array('i') is not 32-bit")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


# ------------------------------------------------------------------- stats
def elevation_stats(values: array, records: int) -> dict:
    """values: fill-free stored int32 elevations."""
    n = len(values)
    fill = records - n
    above = sum(1 for v in values if v > ICE_THRESHOLD)
    return {
        "records": records,
        "fill_count": fill,
        "fill_fraction": fill / records if records else 1.0,
        "min_value": min(values) if n else None,
        "max_value": max(values) if n else None,
        "distinct_values": len(set(values)),
        "above_1000m_count": above,
        "above_1000m_fraction": above / n if n else 0.0,
        "low_ice_flag": (above / n if n else 0.0) < LOW_ICE_FLAG_FRACTION,
    }


def check_stats(stats: dict, value_count: int, label: str) -> None:
    if value_count < MIN_RECORDS:
        raise SystemExit(f"FATAL {label}: only {value_count} fill-free values")
    if stats["fill_fraction"] > MAX_FILL_FRACTION:
        raise SystemExit(f"FATAL {label}: fill dominates ({stats['fill_fraction']:.3f})")
    if stats["distinct_values"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL {label}: only {stats['distinct_values']} distinct values")
    if stats["min_value"] == stats["max_value"]:
        raise SystemExit(f"FATAL {label}: constant sample")


def int8_counts(data: bytes) -> dict:
    counts: dict[int, int] = {}
    for v in array("b", data):
        counts[v] = counts.get(v, 0) + 1
    return counts


# --------------------------------------------------------------- commands
def cmd_validate(path: str, sen3: str) -> None:
    f, root, gattrs = open_product(Path(path))
    s = check_structure(f, root, gattrs)
    if s["product_name"] != sen3:
        raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {sen3!r}")
    entries, _ = f.chunk_index(s["elev"]["chunk_btree"], 2)
    print(json.dumps({"product_name": s["product_name"], "ipf_source": s["ipf_source"], "records": s["records"],
                      "chunk_dims": list(s["elev"]["chunk_dims"]), "chunks": len(entries),
                      "stored_bytes": sum(e[0] for e in entries)}, sort_keys=True))


def read_plan(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def cmd_build(data_root: Path, recipe_dir: Path) -> None:
    downloads = data_root / "downloads" / DATASET_ID / "nc"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    plan = read_plan(recipe_dir)
    if len(plan) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: plan has {len(plan)} rows, expected {EXPECTED_SAMPLES}")
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    sources = {}
    flagged = []
    for row in plan:
        path = downloads / f"{row['item_id']}.nc"
        if not path.is_file() or path.stat().st_size != int(row["size_bytes"]):
            raise SystemExit(f"FATAL: missing or wrong-size download {path}")
        f, root, gattrs = open_product(path)
        s = check_structure(f, root, gattrs)
        sen3 = row["url"].split("/")[-2]
        if s["product_name"] != sen3:
            raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {sen3!r}")
        n = s["records"]
        stored = to_int32(read_array(f, s["elev"]))
        if len(stored) != n:
            raise SystemExit("FATAL: assembled size mismatch")
        values = array("i", (v for v in stored if v != FILL))
        stats = elevation_stats(values, n)
        check_stats(stats, len(values), row["item_id"])
        times = array("d")
        times.frombytes(read_array(f, s["aux"]["time_20_ku"]))
        if sys.byteorder != "little":
            times.byteswap()
        non_increasing = sum(1 for i in range(n - 1) if not (times[i] < times[i + 1]))
        surf = int8_counts(read_array(f, s["aux"]["surf_type_20_ku"]))
        mode = int8_counts(read_array(f, s["aux"]["instr_op_mode_20_ku"]))
        surf_fill = {}
        surf_all = array("b", read_array(f, s["aux"]["surf_type_20_ku"]))
        for i, v in enumerate(stored):
            if v == FILL:
                surf_fill[surf_all[i]] = surf_fill.get(surf_all[i], 0) + 1
        out_values = array("i", values)
        if sys.byteorder != "little":
            out_values.byteswap()
        data = out_values.tobytes()
        out = out_dir / f"{row['item_id']}.bin"
        out.write_bytes(data)
        sources[s["ipf_source"]] = sources.get(s["ipf_source"], 0) + 1
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(values),
            "item_id": row["item_id"],
            "platform": row["platform"],
            "start_utc": row["start_utc"],
            "end_utc": row["end_utc"],
            "orbit_state": row["orbit_state"],
            "absolute_orbit": int(row["absolute_orbit"]),
            "cycle": int(row["cycle"]),
            "relative_orbit": int(row["relative_orbit"]),
            "processing_baseline": row["baseline"],
            "processing_centre": sen3[-17:-14],
            "ipf_source": s["ipf_source"],
            "stac_continental_ice_pct": float(row["continental_ice_pct"]),
            "stac_open_ocean_pct": float(row["open_ocean_pct"]),
            "product_name": s["product_name"],
            "source_file": path.relative_to(data_root).as_posix(),
            "source_md5": row["md5_hex"],
            "first_time_20_ku": times[0],
            "last_time_20_ku": times[-1],
            "time_non_increasing_steps": non_increasing,
            "surf_type_counts": {str(k): v for k, v in sorted(surf.items())},
            "fill_by_surf_type": {str(k): v for k, v in sorted(surf_fill.items())},
            "continental_ice_record_fraction": surf.get(2, 0) / n,
            "instr_op_mode_counts": {str(k): v for k, v in sorted(mode.items())},
            "scale_factor": SCALE,
            "add_offset": OFFSET,
            "fill_value": FILL,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        rec.update(stats)
        rows.append(rec)
        if stats["low_ice_flag"]:
            flagged.append(row["item_id"])
        print(f"sample item={row['item_id']} records={n} kept={len(values)} dropped_fill={stats['fill_count']} "
              f"min={stats['min_value']} max={stats['max_value']} distinct={stats['distinct_values']} "
              f"above_1000m={stats['above_1000m_fraction']:.3f} ice_records={surf.get(2, 0) / n:.3f}"
              f"{' LOW_ICE_FLAG' if stats['low_ice_flag'] else ''}", flush=True)
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "samples": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_records": sum(r["records"] for r in rows),
        "total_dropped_fill": sum(r["fill_count"] for r in rows),
        "ipf_sources": dict(sorted(sources.items())),
        "low_ice_flagged": flagged,
        "min_value": min(r["min_value"] for r in rows),
        "max_value": max(r["max_value"] for r in rows),
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps(summary, sort_keys=True))


# ---------------------------------------------------------------- selftest
def _shuffle(data: bytes, es: int) -> bytes:
    return b"".join(data[lane::es] for lane in range(es))


def cmd_selftest() -> None:
    import random
    rng = random.Random(11)
    # rank-1 int32 array of 1,013 values in chunks of 20 (as in SR_2_LAN files),
    # including the fill value and negative values, edge chunk padded.
    n, c = 1013, 20
    ref = [rng.randrange(-500_000, 45_000_000) for _ in range(n)]
    for i in range(0, n, 37):
        ref[i] = FILL
    filters = [(FILTER_SHUFFLE, 1, (4,)), (FILTER_DEFLATE, 1, (4,))]
    chunks = []
    for r0 in range(0, n, c):
        part = ref[r0:r0 + c] + [FILL] * (c - len(ref[r0:r0 + c]))
        stored = zlib.compress(_shuffle(struct.pack(f"<{c}i", *part), 4), 4)
        chunks.append(((r0,), decode_chunk(stored, filters, 0, 4, c * 4)))
    rng.shuffle(chunks)
    got = to_int32(assemble((n,), (c,), 4, chunks))
    assert list(got) == ref, "rank-1 int32 assembly mismatch"
    # filter mask: deflate skipped (bit 1)
    raw = struct.pack("<4i", 1, -2, FILL, 40_000_000)
    assert decode_chunk(_shuffle(raw, 4), filters, 0b10, 4, 16) == raw
    # missing chunk must fail
    try:
        assemble((n,), (c,), 4, chunks[1:])
    except H5Error:
        pass
    else:
        raise AssertionError("missing chunk not detected")
    # wrong decoded length must fail
    try:
        decode_chunk(zlib.compress(_shuffle(raw, 4)), filters, 0, 4, 20)
    except H5Error:
        pass
    else:
        raise AssertionError("short chunk not detected")
    # stats and fill dropping
    kept = array("i", (v for v in got if v != FILL))
    st = elevation_stats(kept, n)
    assert st["fill_count"] == sum(1 for v in ref if v == FILL)
    assert st["above_1000m_count"] == sum(1 for v in ref if v != FILL and v > ICE_THRESHOLD)
    assert st["max_value"] < FILL and st["min_value"] >= -500_000
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("sen3")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--recipe-dir", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "validate":
        cmd_validate(args.path, args.sen3)
    elif args.cmd == "build":
        cmd_build(Path(args.data_root), Path(args.recipe_dir))
    else:
        cmd_selftest()


if __name__ == "__main__":
    main()
