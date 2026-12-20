#!/usr/bin/env python3
"""Independent verification for nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8.

Independent of build.py's assembly path: for every sample, re-walk the HDF5
chunk index of its source member, inflate each chunk, and compare the
*shuffled* low-byte lane of the chunk (the first N bytes of a byte-shuffled
uint16 chunk are the low bytes, the last N the high bytes; no unshuffle is
performed) row by row against the sample file at the gathered offsets.  The
high-byte lane of every in-bounds element must be zero (lossless narrowing).
Statistics are recomputed from the sample files, and index fields, policy,
floors, cap and manifest scope are checked.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import tomllib
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edx_common as C  # noqa: E402
import edx_h5  # noqa: E402

MIN_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_BYTES = 1_000_000_000


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def gather_check(buf: bytes, sample: bytes, label: str, shape=C.SHAPE) -> tuple[int, int]:
    """Compare every chunk's low-byte lane with the sample; return (chunks, compared values)."""
    r = edx_h5.Reader(buf)
    addr = r.resolve(C.H5_PATH)
    ds = r.dataset(C.H5_PATH, addr)
    if ds.shape != tuple(shape) or ds.element_size != 2 or ds.signed:
        fail(f"{label}: dataset {ds.shape} size={ds.element_size} signed={ds.signed}")
    if [f[0] for f in ds.filters] != [edx_h5.FILTER_SHUFFLE, edx_h5.FILTER_DEFLATE]:
        fail(f"{label}: filters {ds.filters}")
    cy, cx, cc = ds.chunk_shape[:3]
    ny, nx, nc = shape
    if cc != nc:
        fail(f"{label}: chunk does not span the full energy axis ({cc} != {nc})")
    n = cy * cx * cc
    entries = r.chunk_entries(ds.btree_address, 4)
    origins = sorted(tuple(o[:3]) for _s, _m, o, _a in entries)
    want = sorted((y, x, 0) for y in range(0, ny, cy) for x in range(0, nx, cx))
    if origins != want:
        fail(f"{label}: chunk origins do not tile the dataspace")
    compared = 0
    for stored, mask, off, address in entries:
        if mask != 0:
            fail(f"{label}: chunk {off} has filter mask {mask}")
        data = zlib.decompress(buf[address:address + stored])
        if len(data) != 2 * n:
            fail(f"{label}: chunk {off} inflates to {len(data)} bytes, expected {2 * n}")
        low, high = data[:n], data[n:]
        y0, x0 = off[0], off[1]
        for i in range(min(cy, ny - y0)):
            for j in range(min(cx, nx - x0)):
                s = (i * cx + j) * cc
                if high[s:s + cc].count(0) != cc:
                    fail(f"{label}: non-zero high byte at pixel ({y0 + i}, {x0 + j})")
                d = ((y0 + i) * nx + (x0 + j)) * nc
                if sample[d:d + nc] != low[s:s + cc]:
                    fail(f"{label}: sample differs from source at pixel ({y0 + i}, {x0 + j})")
                compared += cc
    if compared != ny * nx * nc or len(sample) != compared:
        fail(f"{label}: compared {compared} values, expected {ny * nx * nc}")
    return len(entries), compared


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest["dataset_id"] != C.DATASET_ID:
        fail("manifest dataset_id mismatch")

    zpath = root / "downloads" / C.DATASET_ID / C.ZIP_NAME
    if not zpath.is_file() or zpath.stat().st_size != C.ZIP_SIZE:
        fail(f"{zpath} missing or wrong size")
    h = hashlib.sha256()
    with zpath.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    if h.hexdigest() != C.ZIP_SHA256:
        fail("zip sha256 mismatch")

    idx_path = root / "index" / C.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    expected_names = [C.sample_name(k) for k in C.SELECTED_TILT_INDICES]
    if [Path(r["sample_path"]).name for r in rows] != expected_names:
        fail(f"index sample order/names {[r['sample_path'] for r in rows]} != {expected_names}")
    sample_dir = root / "samples" / C.DATASET_ID / C.SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(expected_names):
        fail(f"sample directory holds {on_disk}, expected {sorted(expected_names)}")

    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != C.SERIES_ID:
        fail("manifest must declare exactly one primary series edx_counts_u8")
    ser = series[0]

    sizes = []
    with zipfile.ZipFile(zpath) as zf:
        for k, row in zip(C.SELECTED_TILT_INDICES, rows):
            label = C.member_name(k)
            fixed = {"dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "numeric_kind": "uint",
                     "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                     "sample_size_bytes": C.VALUES, "value_count": C.VALUES, "tilt_index": k,
                     "tilt_deg": C.tilt_deg(k), "source_member": label,
                     "sample_path": f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{C.sample_name(k)}"}
            for key, val in fixed.items():
                if row.get(key) != val:
                    fail(f"{label}: index {key}={row.get(key)!r} != {val!r}")
            path = root / row["sample_path"]
            sample = path.read_bytes()
            if len(sample) != C.VALUES:
                fail(f"{label}: sample has {len(sample)} bytes")
            buf = zf.read(label)
            C.check_tilt_label(buf, k)
            nchunks, compared = gather_check(buf, sample, label)
            st = C.stats(sample)
            C.check_stats(st, label)
            for key in ("min", "max", "count_sum", "distinct_values", "zero_fraction"):
                if row.get(key) != st[key]:
                    fail(f"{label}: index {key}={row.get(key)!r} != recomputed {st[key]!r}")
            digest = hashlib.sha256(sample).hexdigest()
            if row.get("sha256") != digest:
                fail(f"{label}: sha256 mismatch")
            sizes.append(len(sample))
            print(f"ok {path.name}: chunks={nchunks} compared={compared} max={st['max']} "
                  f"sum={st['count_sum']} zero_frac={st['zero_fraction']} "
                  f"CrKa={st['cr_ka_count_fraction']} NiKa={st['ni_ka_count_fraction']}", flush=True)

    total = sum(sizes)
    if total < MIN_VALUES or statistics.median(sizes) < MIN_MEDIAN_VALUES:
        fail("acceptance floors not met")
    if total > MAX_BYTES:
        fail(f"primary bytes {total} exceed cap")
    if ser["sample_count"] != len(sizes) or ser["total_size_bytes"] != total:
        fail(f"manifest scope {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(sizes)}/{total}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 8, "little"):
        fail("manifest numeric type mismatch")
    print(f"verify ok: samples={len(sizes)} total_bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
