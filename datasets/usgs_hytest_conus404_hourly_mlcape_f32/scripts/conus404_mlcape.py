#!/usr/bin/env python3
"""CONUS404 hourly MLCAPE: download validation and sample build (stdlib + zstd CLI).

Subcommands:
  validate-downloads  semantic checks on the pinned zarr objects
  build               stitch one 1015x1367 float32 field per kept hour
"""

import argparse
import array
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conus404_common as C  # noqa: E402


def zstd_decompress_file(path: Path) -> bytes:
    with open(path, "rb") as src:
        proc = subprocess.run(["zstd", "-q", "-d", "-c"], stdin=src,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"zstd failed on {path}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def read_sources(path: Path):
    rows = []
    with path.open() as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def check_zmetadata(path: Path) -> None:
    meta = json.loads(path.read_text())
    if meta.get("zarr_consolidated_format") != 1:
        raise SystemExit("zmetadata: not a consolidated zarr v2 store")
    md = meta["metadata"]
    za = md.get("MLCAPE/.zarray")
    if za != C.EXPECTED_MLCAPE_ZARRAY:
        raise SystemExit(f"zmetadata: MLCAPE/.zarray mismatch: {za}")
    at = md.get("MLCAPE/.zattrs", {})
    if at.get("_ARRAY_DIMENSIONS") != ["time", "y", "x"] or at.get("units") != "J kg-1" \
            or "CAPE" not in at.get("long_name", ""):
        raise SystemExit(f"zmetadata: MLCAPE/.zattrs mismatch: {at}")
    tz = md.get("time/.zarray")
    if tz != C.EXPECTED_TIME_ZARRAY:
        raise SystemExit(f"zmetadata: time/.zarray mismatch: {tz}")
    ta = md.get("time/.zattrs", {})
    if ta.get("units") != C.TIME_UNITS or ta.get("calendar") != "proleptic_gregorian":
        raise SystemExit(f"zmetadata: time/.zattrs mismatch: {ta}")
    root = md.get(".zattrs", {})
    if root.get("WEST-EAST_PATCH_END_UNSTAG") != C.NX or root.get("SOUTH-NORTH_PATCH_END_UNSTAG") != C.NY \
            or root.get("DX") != 4000.0 or root.get("MAP_PROJ_CHAR") != "Lambert Conformal":
        raise SystemExit("zmetadata: root WRF grid attributes mismatch")


def time_values(path: Path, chunk_index: int):
    raw = zstd_decompress_file(path)
    n = min(C.TIME_CHUNK, C.NT_TOTAL - chunk_index * C.TIME_CHUNK)
    if len(raw) != n * 8:
        raise SystemExit(f"time chunk {chunk_index}: {len(raw)} bytes, expected {n * 8}")
    vals = array.array("q")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def check_time_chunk(path: Path, chunk_index: int) -> None:
    vals = time_values(path, chunk_index)
    start = chunk_index * C.TIME_CHUNK
    for i, v in enumerate(vals):
        if v != start + i:
            raise SystemExit(f"time chunk {chunk_index}: index {start + i} holds {v} (not hourly-contiguous)")


def validate_downloads(args) -> None:
    dl = Path(args.download_dir)
    check_zmetadata(dl / "zmetadata.json")
    rows = read_sources(Path(args.sources))
    n_chunk = 0
    for row in rows:
        path = dl / row["key"]
        if row["kind"] == "time":
            check_time_chunk(path, int(row["key"].split("/")[1]))
        elif row["kind"] == "chunk":
            with path.open("rb") as fh:
                if fh.read(4) != b"\x28\xb5\x2f\xfd":
                    raise SystemExit(f"{path}: not a zstd frame")
            raw = zstd_decompress_file(path)
            if len(raw) != C.CHUNK_BYTES:
                raise SystemExit(f"{path}: decompressed {len(raw)} bytes, expected {C.CHUNK_BYTES}")
            n_chunk += 1
        else:
            raise SystemExit(f"unknown kind {row['kind']}")
    expected = len(C.BLOCKS) * C.NCY * C.NCX
    if n_chunk != expected:
        raise SystemExit(f"chunk count {n_chunk} != {expected}")
    for b in C.BLOCKS:
        for tchunk in {(b * C.CT) // C.TIME_CHUNK, (b * C.CT + C.CT - 1) // C.TIME_CHUNK}:
            if not (dl / f"time/{tchunk}").is_file():
                raise SystemExit(f"time chunk {tchunk} for block {b} not pinned/downloaded")
    print(f"validate-downloads ok: zmetadata layout, {n_chunk} MLCAPE chunks decompress to {C.CHUNK_BYTES} bytes, time chunks hourly-contiguous")


def field_stats(raw: bytes):
    vals = array.array("f")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    if any(map(math.isnan, vals)):
        return None, "NaN present"
    mn, mx = min(vals), max(vals)
    if math.isinf(mn) or math.isinf(mx):
        return None, "infinite value present"
    if mn < 0.0:
        return None, f"negative CAPE {mn}"
    zeros = vals.count(0.0)
    distinct = len(set(vals))
    return {"min": mn, "max": mx, "zero_count": zeros, "distinct_values": distinct}, None


def stitch_block(read_chunk):
    """Scatter the kept hour planes of all chunks of one time block into fields.

    read_chunk(cy, cx) returns the decompressed full-size (padded) chunk bytes,
    C order (time, y, x). Padding rows/columns of edge chunks are dropped.
    """
    fields = [bytearray(C.FIELD_BYTES) for _ in C.HOUR_OFFSETS]
    for cy in range(C.NCY):
        nrows = C.rows_in_chunk_row(cy)
        for cx in range(C.NCX):
            ncols = C.cols_in_chunk_col(cx)
            raw = read_chunk(cy, cx)
            if len(raw) != C.CHUNK_BYTES:
                raise SystemExit(f"chunk {cy}.{cx}: {len(raw)} bytes, expected {C.CHUNK_BYTES}")
            seg = ncols * 4
            for j, k in enumerate(C.HOUR_OFFSETS):
                base = k * C.CY * C.CX * 4
                fld = fields[j]
                for r in range(nrows):
                    src = base + r * C.CX * 4
                    dst = ((cy * C.CY + r) * C.NX + cx * C.CX) * 4
                    fld[dst:dst + seg] = raw[src:src + seg]
    return fields


def build(args) -> None:
    data_dir = Path(args.data_dir)
    dl = data_dir / "downloads" / C.DATASET_ID
    out_rel = Path("samples") / C.DATASET_ID / C.SERIES_ID
    out_dir = data_dir / out_rel
    index_dir = data_dir / "index" / C.DATASET_ID
    if shutil.which("zstd") is None:
        raise SystemExit("zstd CLI not found")
    check_zmetadata(dl / "zmetadata.json")
    # Valid-time coordinate from the downloaded time chunks.
    tcache = {}

    def hour_value(idx):
        k = idx // C.TIME_CHUNK
        if k not in tcache:
            tcache[k] = time_values(dl / f"time/{k}", k)
        return tcache[k][idx - k * C.TIME_CHUNK]

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    total_zero = 0
    total_values = 0
    for block in C.BLOCKS:
        fields = stitch_block(lambda cy, cx: zstd_decompress_file(dl / C.chunk_key(block, cy, cx)))
        block_zero = 0
        for j, k in enumerate(C.HOUR_OFFSETS):
            hour = block * C.CT + k
            hv = hour_value(hour)
            if hv != hour:
                raise SystemExit(f"time coordinate at index {hour} is {hv}")
            raw = bytes(fields[j])
            stats, err = field_stats(raw)
            if err:
                raise SystemExit(f"hour {hour}: {err}")
            zf = stats["zero_count"] / C.FIELD_VALUES
            if zf > C.MAX_FIELD_ZERO_FRACTION:
                raise SystemExit(f"hour {hour}: zero fraction {zf:.4f} > {C.MAX_FIELD_ZERO_FRACTION}")
            if stats["distinct_values"] < C.MIN_FIELD_DISTINCT:
                raise SystemExit(f"hour {hour}: only {stats['distinct_values']} distinct values")
            name = C.sample_name(hour)
            tmp = out_dir / (name + ".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, out_dir / name)
            block_zero += stats["zero_count"]
            rows.append({
                "dataset_id": C.DATASET_ID,
                "series_id": C.SERIES_ID,
                "sample_path": str(out_rel / name),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": C.FIELD_VALUES,
                "shape": [C.NY, C.NX],
                "axes": ["south_north", "west_east"],
                "time_index": hour,
                "valid_time": C.valid_time(hour).strftime("%Y-%m-%dT%H:00:00Z"),
                "block": block,
                "hour_in_block": k,
                "min": stats["min"],
                "max": stats["max"],
                "zero_fraction": round(zf, 6),
                "distinct_values": stats["distinct_values"],
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            print(f"block={block} hour={hour} valid={rows[-1]['valid_time']} zero_frac={zf:.4f} "
                  f"max={stats['max']:.1f} distinct={stats['distinct_values']}")
        total_zero += block_zero
        total_values += C.FIELD_VALUES * len(C.HOUR_OFFSETS)
        print(f"block {block} ({C.valid_time(block * C.CT):%Y-%m-%d}) zero_fraction={block_zero / (C.FIELD_VALUES * len(C.HOUR_OFFSETS)):.4f}")
    szf = total_zero / total_values
    if szf >= C.MAX_SERIES_ZERO_FRACTION:
        raise SystemExit(f"series zero fraction {szf:.4f} >= {C.MAX_SERIES_ZERO_FRACTION}")
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("duplicate sample payloads")
    tmp = index_dir / "samples.jsonl.tmp"
    with tmp.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    print(f"build ok: samples={len(rows)} bytes={sum(r['sample_size_bytes'] for r in rows)} series_zero_fraction={szf:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-downloads")
    v.add_argument("--download-dir", required=True)
    v.add_argument("--sources", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "validate-downloads":
        validate_downloads(args)
    else:
        build(args)


if __name__ == "__main__":
    main()
