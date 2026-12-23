#!/usr/bin/env python3
"""Independent verification of the OpenOrganelle COSEM er_pred s4 uint8 samples.

Re-decodes every listed N5 block with a separate code path (zlib wbits=31
instead of the gzip module, its own header parse and grid walk), compares
each block's in-bounds region byte for byte with the sample file, checks that
full-size edge padding is zero, checks that the region of every block absent
from the pinned listing is all zero in the sample (N5 fill value), recomputes
the per-volume statistics and degeneracy rules, and checks the index, the
sample directory and the manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "openorganelle_cosem_er_cnn_prediction_volume_s4_u8"
SERIES_ID = "cosem_er_pred_s4_u8"
MIN_NONZERO_SHARE = 0.02
MIN_DISTINCT = 100
MIN_MAX = 128
MIN_ABOVE_127_VOXELS = 1000
INDEX_FIELDS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"}


def die(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def gunzip(blob: bytes) -> bytes:
    d = zlib.decompressobj(wbits=31)
    out = d.decompress(blob) + d.flush()
    if not d.eof or d.unused_data:
        die("gzip stream incomplete or followed by trailing data")
    return out


def check_volume(ds: str, dims: list[int], block: list[int], ngrid: int, nobj: int, ddir: Path,
                 sample: bytes) -> tuple[int, int]:
    X, Y, Z = dims
    present = absent = 0
    gx, gy, gz = -(-X // block[0]), -(-Y // block[1]), -(-Z // block[2])
    if gx * gy * gz != ngrid:
        die(f"{ds}: grid {gx}x{gy}x{gz} != pinned {ngrid} blocks")
    for iz in range(gz):
        for iy in range(gy):
            for ix in range(gx):
                vx, vy, vz = (min(block[0], X - ix * block[0]), min(block[1], Y - iy * block[1]),
                              min(block[2], Z - iz * block[2]))
                p = ddir / str(ix) / str(iy) / str(iz)
                if not p.is_file():
                    absent += 1
                    for z in range(vz):
                        for y in range(vy):
                            off = ((iz * block[2] + z) * Y + iy * block[1] + y) * X + ix * block[0]
                            if any(sample[off:off + vx]):
                                die(f"{ds}: absent block {ix}/{iy}/{iz} region is not fill 0 in the sample")
                    continue
                blob = p.read_bytes()
                if len(blob) < 16:
                    die(f"{ds}: block {ix}/{iy}/{iz} too short")
                mode, ndim, sx, sy, sz = struct.unpack_from(">HHIII", blob, 0)
                if mode != 0 or ndim != 3 or [sx, sy, sz] not in ([vx, vy, vz], block):
                    die(f"{ds}: block {ix}/{iy}/{iz} header mode={mode} ndim={ndim} dims={[sx, sy, sz]}")
                raw = gunzip(blob[16:])
                if len(raw) != sx * sy * sz:
                    die(f"{ds}: block {ix}/{iy}/{iz} payload {len(raw)} bytes")
                for z in range(sz):
                    for y in range(sy):
                        base = (z * sy + y) * sx
                        if z < vz and y < vy:
                            off = ((iz * block[2] + z) * Y + iy * block[1] + y) * X + ix * block[0]
                            if sample[off:off + vx] != raw[base:base + vx]:
                                die(f"{ds}: block {ix}/{iy}/{iz} row z={z} y={y} differs from sample")
                            tail = raw[base + vx:base + sx]
                        else:
                            tail = raw[base:base + sx]
                        if any(tail):
                            die(f"{ds}: block {ix}/{iy}/{iz} has nonzero voxels beyond the dataset bounds")
                present += 1
    if present != nobj or absent != ngrid - nobj:
        die(f"{ds}: {present} blocks decoded and {absent} absent, pinned {nobj} listed of {ngrid}")
    return present, absent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--volumes", type=Path, required=True)
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--samples-dir", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()

    vols = []
    for line in args.volumes.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            ds, dims, block, ngrid, nobj, _b, _s = line.split("\t")
            vols.append((ds, [int(v) for v in dims.split("x")], [int(v) for v in block.split("x")],
                         int(ngrid), int(nobj)))

    rows = [json.loads(l) for l in args.index.read_text().splitlines() if l.strip()]
    if len(rows) != len(vols):
        die(f"index has {len(rows)} rows, expected {len(vols)} volumes")
    by_ds = {r.get("source_dataset"): r for r in rows}
    if set(by_ds) != {v[0] for v in vols}:
        die(f"index volumes {sorted(by_ds)} != pinned {[v[0] for v in vols]}")

    sample_dir = args.samples_dir / SERIES_ID
    on_disk = {p.name for p in sample_dir.iterdir()}
    listed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != listed:
        die(f"sample directory {sorted(on_disk)} != index {sorted(listed)}")

    shas = set()
    total_bytes = total_values = 0
    for ds, dims, block, ngrid, nobj in vols:
        r = by_ds[ds]
        missing = INDEX_FIELDS - set(r)
        if missing:
            die(f"{ds}: index row lacks {sorted(missing)}")
        X, Y, Z = dims
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "value_count": X * Y * Z,
                "sample_size_bytes": X * Y * Z, "shape": [Z, Y, X], "listed_blocks": nobj,
                "absent_blocks": ngrid - nobj}
        for k, v in want.items():
            if r.get(k) != v:
                die(f"{ds}: index {k}={r.get(k)!r}, expected {v!r}")
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            die(f"{ds}: sample_path {r['sample_path']} outside the series directory")
        sample = (args.data_root / r["sample_path"]).read_bytes()
        if len(sample) != X * Y * Z:
            die(f"{ds}: sample is {len(sample)} bytes, expected {X * Y * Z}")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != r.get("sha256"):
            die(f"{ds}: sha256 mismatch")
        if sha in shas:
            die(f"{ds}: duplicate sample payload")
        shas.add(sha)

        present, absent = check_volume(ds, dims, block, ngrid, nobj, args.download_dir / ds / "s4", sample)

        hist = collections.Counter(sample)
        count = X * Y * Z
        zeros = hist.get(0, 0)
        acc, med = 0, None
        for k in sorted(hist):
            acc += hist[k]
            if acc > (count - 1) // 2:
                med = k
                break
        mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
        above = sum(c for v, c in hist.items() if v > 127)
        stats = {"min": min(hist), "max": max(hist), "median": med, "distinct_values": len(hist),
                 "zero_share": round(zeros / count, 6), "mode_value": mode_value,
                 "mode_share": round(mode_count / count, 6), "above_127_voxels": above}
        for k, v in stats.items():
            if r.get(k) != v:
                die(f"{ds}: index {k}={r.get(k)!r}, recomputed {v!r}")
        if len(hist) < 2:
            die(f"{ds}: constant volume")
        if 1 - zeros / count < MIN_NONZERO_SHARE:
            die(f"{ds}: nonzero share {1 - zeros / count:.4f} < {MIN_NONZERO_SHARE}")
        if len(hist) < MIN_DISTINCT:
            die(f"{ds}: only {len(hist)} distinct values")
        if stats["max"] < MIN_MAX or above < MIN_ABOVE_127_VOXELS:
            die(f"{ds}: no ER plateau (max {stats['max']}, {above} voxels > 127)")
        total_bytes += len(sample)
        total_values += count
        print(f"verify_volume_ok {ds} listed={present} absent={absent} shape_zyx={[Z, Y, X]} max={stats['max']} "
              f"zero_share={stats['zero_share']} mode={mode_value}@{stats['mode_share']} distinct={len(hist)} "
              f"gt127={above}")

    man = tomllib.loads(args.manifest.read_text())
    if man.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    series = [s for s in man.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        die("manifest must declare exactly one series with id " + SERIES_ID)
    s = series[0]
    for k, v in {"sample_count": len(rows), "total_size_bytes": total_bytes, "numeric_kind": "uint",
                 "bit_width": 8, "endianness": "little", "role": "primary",
                 "representation_class": "derived_operational_numeric"}.items():
        if s.get(k) != v:
            die(f"manifest series {k}={s.get(k)!r}, realized {v!r}")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
