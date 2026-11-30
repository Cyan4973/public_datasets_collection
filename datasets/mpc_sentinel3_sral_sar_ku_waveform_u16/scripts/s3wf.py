#!/usr/bin/env python3
"""Sentinel-3 SR_2_WAT enhanced-measurement reader for waveform_20_ku.

Pure standard library.  Commands:

  s3wf.py validate <file.nc> <expected_product_prefix>   (download.sh)
  s3wf.py build --data-root DIR --recipe-dir DIR         (build.sh)
  s3wf.py selftest                                       (synthetic chunk test)

The HDF5 metadata walk uses scripts/h5lite.py.  This module adds the
chunked-dataset decoder: version-1 chunk B-tree leaves -> per-chunk filter
pipeline reversal (deflate via zlib, then HDF5 byte shuffle) -> placement of
each chunk into a C-order array with right/bottom edge-chunk cropping.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import struct
import sys
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "mpc_sentinel3_sral_sar_ku_waveform_u16"
SERIES_ID = "s3_sral_sar_ku_waveform_20hz_u16"
WAVE_VAR = "waveform_20_ku"
N_BINS = 256
FILL = 65535
PEAK = 65534
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
BASELINE_PREFIX = "SM__WAT.006."
LONG_NAME = "Waveform samples (I2+Q2) : 20 Hz Ku band, scaled 0-65534"
MAX_FILL_FRACTION = 0.5
MIN_PEAK_RECORD_FRACTION = 0.90
MIN_DISTINCT = 1000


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
    raw = path.read_bytes()
    f = H5File(raw)
    root = f.links(f.root_addr)
    gattrs = f.attributes(f.root_addr)
    return f, root, gattrs


def check_structure(f: H5File, root: dict, gattrs: dict) -> dict:
    """Semantic checks shared by download validation and build."""
    for name in (WAVE_VAR, "time_20_ku", "scale_waveform_20_ku", "instr_op_mode_20_ku", "surf_class_20_ku"):
        if name not in root:
            raise H5Error(f"variable {name} missing")
    baseline = gattrs.get("processing_baseline")
    if not isinstance(baseline, str) or not baseline.startswith(BASELINE_PREFIX):
        raise H5Error(f"processing_baseline {baseline!r} is not {BASELINE_PREFIX}*")
    wave = describe(f, root[WAVE_VAR])
    if wave["kind"] != "uint" or wave["size"] != 2:
        raise H5Error(f"{WAVE_VAR} is {wave['kind']}{wave['size'] * 8}, expected uint16")
    if len(wave["shape"]) != 2 or wave["shape"][1] != N_BINS or wave["shape"][0] < 1000:
        raise H5Error(f"{WAVE_VAR} shape {wave['shape']} is not [time_20_ku][{N_BINS}]")
    if [fid for fid, _fl, _v in wave["filters"]] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise H5Error(f"{WAVE_VAR} filter pipeline {wave['filters']} is not shuffle+deflate")
    attrs = f.attributes(root[WAVE_VAR])
    if attrs.get("_FillValue") != [FILL]:
        raise H5Error(f"{WAVE_VAR} _FillValue {attrs.get('_FillValue')!r} != {FILL}")
    if attrs.get("long_name") != LONG_NAME:
        raise H5Error(f"{WAVE_VAR} long_name {attrs.get('long_name')!r}")
    if attrs.get("scale_factor", [1.0]) != [1.0] or attrs.get("add_offset", [0.0]) != [0.0]:
        raise H5Error(f"{WAVE_VAR} has non-identity CF packing")
    if "_Unsigned" in attrs:
        raise H5Error(f"{WAVE_VAR} unexpectedly carries _Unsigned")
    n = wave["shape"][0]
    aux = {}
    for name, kind, size in (("time_20_ku", "float", 8), ("scale_waveform_20_ku", "float", 8),
                             ("instr_op_mode_20_ku", "int", 1), ("surf_class_20_ku", "int", 1)):
        info = describe(f, root[name])
        if info["shape"] != (n,) or info["kind"] != kind or info["size"] != size:
            raise H5Error(f"{name} is {info['kind']}{info['size'] * 8}{info['shape']}, expected {kind}{size * 8}({n},)")
        aux[name] = info
    return {"wave": wave, "aux": aux, "records": n, "processing_baseline": baseline,
            "product_name": gattrs.get("product_name"), "mission_name": gattrs.get("mission_name")}


# ------------------------------------------------------------------- stats
def waveform_stats(values: array, records: int) -> dict:
    fill = values.count(FILL)
    fill_records = 0
    peak_records = 0
    valid_records = 0
    for r in range(records):
        row = values[r * N_BINS:(r + 1) * N_BINS]
        nf = row.count(FILL)
        if nf == N_BINS:
            fill_records += 1
            continue
        if nf:
            continue
        valid_records += 1
        if max(row) == PEAK:
            peak_records += 1
    distinct = len(set(values))
    return {
        "fill_count": fill,
        "fill_fraction": fill / len(values),
        "all_fill_records": fill_records,
        "fill_free_records": valid_records,
        "peak_65534_records": peak_records,
        "peak_record_fraction": (peak_records / valid_records) if valid_records else 0.0,
        "distinct_values": distinct,
        "min_value": min(values),
        "max_value": max(values),
    }


def check_stats(stats: dict, label: str) -> None:
    if stats["fill_fraction"] > MAX_FILL_FRACTION:
        raise SystemExit(f"FATAL {label}: fill dominates ({stats['fill_fraction']:.3f})")
    if stats["distinct_values"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL {label}: only {stats['distinct_values']} distinct values")
    if stats["peak_record_fraction"] < MIN_PEAK_RECORD_FRACTION:
        raise SystemExit(f"FATAL {label}: only {stats['peak_record_fraction']:.3f} of fill-free records peak at {PEAK}")


# --------------------------------------------------------------- commands
def cmd_validate(path: str, prefix: str) -> None:
    f, root, gattrs = open_product(Path(path))
    s = check_structure(f, root, gattrs)
    product = s["product_name"] or ""
    if not product.startswith(prefix):
        raise SystemExit(f"FATAL: product_name {product!r} does not start with {prefix!r}")
    entries, _ = f.chunk_index(s["wave"]["chunk_btree"], 3)
    print(json.dumps({"product_name": product, "processing_baseline": s["processing_baseline"],
                      "records": s["records"], "bins": N_BINS, "chunk_dims": list(s["wave"]["chunk_dims"]),
                      "chunks": len(entries), "stored_bytes": sum(e[0] for e in entries)}, sort_keys=True))


def read_plan(downloads: Path) -> list[dict]:
    with open(downloads / "download_plan.tsv", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def nc_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / (row["item_id"] + ".nc")


def int8_counts(data: bytes) -> dict:
    counts: dict[int, int] = {}
    for v in array("b", data):
        counts[v] = counts.get(v, 0) + 1
    return counts


def cmd_build(data_root: Path) -> None:
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    plan = read_plan(downloads)
    if len(plan) != 24:
        raise SystemExit(f"FATAL: plan has {len(plan)} rows, expected 24")
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    baselines = set()
    for row in plan:
        path = nc_path(downloads, row)
        if not path.is_file() or path.stat().st_size != int(row["size_bytes"]):
            raise SystemExit(f"FATAL: missing or wrong-size download {path}")
        f, root, gattrs = open_product(path)
        s = check_structure(f, root, gattrs)
        expect_prefix = row["url"].split("/")[-2][:-len(".SEN3")]
        if s["product_name"] != expect_prefix + ".SEN3":
            raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {expect_prefix}.SEN3")
        baselines.add(s["processing_baseline"])
        raw = read_array(f, s["wave"])
        n = s["records"]
        if len(raw) != n * N_BINS * 2:
            raise SystemExit("FATAL: assembled size mismatch")
        values = array("H")
        values.frombytes(raw)
        if sys.byteorder != "little":
            values.byteswap()
        stats = waveform_stats(values, n)
        check_stats(stats, row["item_id"])
        mode = int8_counts(read_array(f, s["aux"]["instr_op_mode_20_ku"]))
        surf = int8_counts(read_array(f, s["aux"]["surf_class_20_ku"]))
        scale = array("d")
        scale.frombytes(read_array(f, s["aux"]["scale_waveform_20_ku"]))
        finite = [x for x in scale if x == x]
        out = out_dir / f"{row['item_id']}.bin"
        out.write_bytes(raw)
        rel = out.relative_to(data_root).as_posix()
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": n * N_BINS,
            "records": n,
            "bins": N_BINS,
            "shape": [n, N_BINS],
            "item_id": row["item_id"],
            "platform": row["platform"],
            "start_utc": row["start_utc"],
            "end_utc": row["end_utc"],
            "orbit_state": row["orbit_state"],
            "relative_orbit": int(row["relative_orbit"]),
            "stac_open_ocean_pct": float(row["open_ocean_pct"]),
            "product_name": s["product_name"],
            "processing_baseline": s["processing_baseline"],
            "source_file": path.relative_to(data_root).as_posix(),
            "source_md5": row["md5_hex"],
            "sar_mode_records": mode.get(1, 0),
            "instr_op_mode_counts": {str(k): v for k, v in sorted(mode.items())},
            "surf_class_counts": {str(k): v for k, v in sorted(surf.items())},
            "open_ocean_record_fraction": surf.get(0, 0) / n,
            "scale_waveform_min": min(finite) if finite else None,
            "scale_waveform_max": max(finite) if finite else None,
            "scale_waveform_nan_records": n - len(finite),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rec.update(stats)
        rows.append(rec)
        print(f"sample item={row['item_id']} records={n} bytes={len(raw)} fill={stats['fill_count']} "
              f"all_fill_records={stats['all_fill_records']} peak_frac={stats['peak_record_fraction']:.4f} "
              f"distinct={stats['distinct_values']} sar={mode.get(1, 0)}/{n} ocean={surf.get(0, 0) / n:.3f}", flush=True)
    if len(baselines) != 1:
        print(f"note: processing_baseline values {sorted(baselines)}")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "samples": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_fill": sum(r["fill_count"] for r in rows),
        "total_records": sum(r["records"] for r in rows),
        "processing_baselines": sorted(baselines),
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps(summary, sort_keys=True))


# ---------------------------------------------------------------- selftest
def _shuffle(data: bytes, es: int) -> bytes:
    n = len(data) // es
    return b"".join(data[lane::es] for lane in range(es))


def cmd_selftest() -> None:
    import random
    rng = random.Random(7)
    # rank-2 uint16 array 23 x 10, chunks 8 x 4 (edge chunks on both axes)
    rows, cols, cr, cc = 23, 10, 8, 4
    ref = [[rng.randrange(65536) for _ in range(cols)] for _ in range(rows)]
    filters = [(FILTER_SHUFFLE, 1, (2,)), (FILTER_DEFLATE, 1, (6,))]
    chunks = []
    for r0 in range(0, rows, cr):
        for c0 in range(0, cols, cc):
            buf = array("H", [ref[r0 + r][c0 + c] if r0 + r < rows and c0 + c < cols else 0xBEEF
                              for r in range(cr) for c in range(cc)])
            if sys.byteorder != "little":
                buf.byteswap()
            stored = zlib.compress(_shuffle(buf.tobytes(), 2), 6)
            chunks.append(((r0, c0), decode_chunk(stored, filters, 0, 2, cr * cc * 2)))
    rng.shuffle(chunks)
    got = assemble((rows, cols), (cr, cc), 2, chunks)
    want = struct.pack(f"<{rows * cols}H", *[v for row in ref for v in row])
    assert got == want, "rank-2 assembly mismatch"
    # filter mask: deflate skipped (bit 1)
    raw = struct.pack("<4H", 1, 2, 3, 4)
    assert decode_chunk(_shuffle(raw, 2), filters, 0b10, 2, 8) == raw
    # rank-1 float64 with edge chunk
    vals = [rng.random() for _ in range(13)]
    chunks1 = []
    for r0 in range(0, 13, 5):
        part = vals[r0:r0 + 5] + [0.0] * (5 - len(vals[r0:r0 + 5]))
        stored = zlib.compress(_shuffle(struct.pack("<5d", *part), 8))
        chunks1.append(((r0,), decode_chunk(stored, [(FILTER_SHUFFLE, 1, (8,)), (FILTER_DEFLATE, 1, (6,))], 0, 8, 40)))
    assert assemble((13,), (5,), 8, chunks1) == struct.pack("<13d", *vals)
    # missing chunk must fail
    try:
        assemble((rows, cols), (cr, cc), 2, chunks[1:])
    except H5Error:
        pass
    else:
        raise AssertionError("missing chunk not detected")
    # stats
    wf = array("H", [100] * N_BINS * 3)
    wf[5] = PEAK
    wf[N_BINS + 7] = PEAK
    for i in range(2 * N_BINS, 3 * N_BINS):
        wf[i] = FILL
    st = waveform_stats(wf, 3)
    assert st["all_fill_records"] == 1 and st["peak_65534_records"] == 2 and st["peak_record_fraction"] == 1.0
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("prefix")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "validate":
        cmd_validate(args.path, args.prefix)
    elif args.cmd == "build":
        cmd_build(Path(args.data_root))
    else:
        cmd_selftest()


if __name__ == "__main__":
    main()
