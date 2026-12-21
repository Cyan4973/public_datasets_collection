#!/usr/bin/env python3
"""Independent verification of the OpenOrganelle COSEM s4 uint16 samples.

Re-decodes every N5 block with a separate code path (zlib wbits=31 instead of
the gzip module, struct big-endian unpack and little-endian repack instead of
array.byteswap), compares each block's in-bounds region byte for byte with
the sample file, checks that full-size edge padding is zero, recomputes the
per-volume statistics and regime rules, and checks the index, the sample
directory and the manifest totals.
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

DATASET_ID = "openorganelle_cosem_fibsem_raw_volume_s4_u16"
SERIES_ID = "cosem_fibsem_raw_intensity_s4_u16"
MAX_ZERO_SHARE = 0.70
MAX_MODE_SHARE = 0.80
NONZERO_MEDIAN_RANGE = (15000, 32000)
MIN_DISTINCT = 4000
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


def check_volume(ds: str, dims: list[int], block: list[int], nobj: int, ddir: Path, sample: bytes) -> int:
    X, Y, Z = dims
    nblocks = 0
    for iz in range(-(-Z // block[2])):
        for iy in range(-(-Y // block[1])):
            for ix in range(-(-X // block[0])):
                p = ddir / str(ix) / str(iy) / str(iz)
                if not p.is_file():
                    die(f"{ds}: block {ix}/{iy}/{iz} missing (pinned listing has every block)")
                blob = p.read_bytes()
                mode, ndim, sx, sy, sz = struct.unpack_from(">HHIII", blob, 0)
                vx, vy, vz = (min(block[0], X - ix * block[0]), min(block[1], Y - iy * block[1]),
                              min(block[2], Z - iz * block[2]))
                if mode != 0 or ndim != 3 or [sx, sy, sz] not in ([vx, vy, vz], block):
                    die(f"{ds}: block {ix}/{iy}/{iz} header mode={mode} ndim={ndim} dims={[sx, sy, sz]}")
                raw = gunzip(blob[16:])
                if len(raw) != 2 * sx * sy * sz:
                    die(f"{ds}: block {ix}/{iy}/{iz} payload {len(raw)} bytes")
                vals = struct.unpack(f">{sx * sy * sz}H", raw)
                for z in range(sz):
                    for y in range(sy):
                        base = (z * sy + y) * sx
                        if z < vz and y < vy:
                            row = struct.pack(f"<{vx}H", *vals[base:base + vx])
                            off = (((iz * block[2] + z) * Y + iy * block[1] + y) * X + ix * block[0]) * 2
                            if sample[off:off + 2 * vx] != row:
                                die(f"{ds}: block {ix}/{iy}/{iz} row z={z} y={y} differs from sample")
                            tail = vals[base + vx:base + sx]
                        else:
                            tail = vals[base:base + sx]
                        if any(tail):
                            die(f"{ds}: block {ix}/{iy}/{iz} has nonzero voxels beyond the dataset bounds")
                nblocks += 1
    if nblocks != nobj:
        die(f"{ds}: {nblocks} blocks decoded, pinned {nobj}")
    return nblocks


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
            ds, dims, block, nobj, _b, _s = line.split("\t")
            vols.append((ds, [int(v) for v in dims.split("x")], [int(v) for v in block.split("x")], int(nobj)))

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
    for ds, dims, block, nobj in vols:
        r = by_ds[ds]
        missing = INDEX_FIELDS - set(r)
        if missing:
            die(f"{ds}: index row lacks {sorted(missing)}")
        X, Y, Z = dims
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "value_count": X * Y * Z,
                "sample_size_bytes": 2 * X * Y * Z, "shape": [Z, Y, X]}
        for k, v in want.items():
            if r.get(k) != v:
                die(f"{ds}: index {k}={r.get(k)!r}, expected {v!r}")
        path = args.data_root / r["sample_path"]
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            die(f"{ds}: sample_path {r['sample_path']} outside the series directory")
        sample = path.read_bytes()
        if len(sample) != 2 * X * Y * Z:
            die(f"{ds}: sample is {len(sample)} bytes, expected {2 * X * Y * Z}")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != r.get("sha256"):
            die(f"{ds}: sha256 mismatch")
        if sha in shas:
            die(f"{ds}: duplicate sample payload")
        shas.add(sha)

        n = check_volume(ds, dims, block, nobj, args.download_dir / ds / "s4", sample)

        hist = collections.Counter(memoryview(sample).cast("H")) if sys.byteorder == "little" else \
            collections.Counter(struct.unpack(f"<{X * Y * Z}H", sample))
        count = X * Y * Z
        zeros = hist.get(0, 0)
        nz_sorted = sorted(k for k in hist if k)
        target, acc, med = (count - zeros - 1) // 2, 0, None
        for k in nz_sorted:
            acc += hist[k]
            if acc > target:
                med = k
                break
        mode_share = max(hist.values()) / count
        stats = {"min": min(hist), "max": max(hist), "nonzero_median": med, "distinct_values": len(hist),
                 "zero_share": round(zeros / count, 6)}
        for k, v in stats.items():
            if r.get(k) != v:
                die(f"{ds}: index {k}={r.get(k)!r}, recomputed {v!r}")
        lo, hi = NONZERO_MEDIAN_RANGE
        if len(hist) < 2:
            die(f"{ds}: constant volume")
        if zeros / count > MAX_ZERO_SHARE:
            die(f"{ds}: zero share {zeros / count:.3f} > {MAX_ZERO_SHARE}")
        if mode_share >= MAX_MODE_SHARE:
            die(f"{ds}: modal value share {mode_share:.3f}")
        if med is None or not lo <= med <= hi:
            die(f"{ds}: nonzero median {med} outside [{lo}, {hi}]")
        if len(hist) < MIN_DISTINCT:
            die(f"{ds}: only {len(hist)} distinct values")
        total_bytes += len(sample)
        total_values += count
        print(f"verify_volume_ok {ds} blocks={n} shape_zyx={[Z, Y, X]} min={stats['min']} max={stats['max']} "
              f"zero_share={stats['zero_share']} nonzero_median={med} distinct={len(hist)} mode_share={mode_share:.4f}")

    man = tomllib.loads(args.manifest.read_text())
    if man.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    series = [s for s in man.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        die("manifest must declare exactly one series with id " + SERIES_ID)
    s = series[0]
    for k, v in {"sample_count": len(rows), "total_size_bytes": total_bytes, "numeric_kind": "uint",
                 "bit_width": 16, "endianness": "little", "role": "primary"}.items():
        if s.get(k) != v:
            die(f"manifest series {k}={s.get(k)!r}, realized {v!r}")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
