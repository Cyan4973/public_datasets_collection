#!/usr/bin/env python3
"""Independent verification of the CONUS404 hourly MLCAPE samples.

Re-derives every field band-by-band (one chunk row of 8 chunks at a time,
row-wise assembly instead of the build's chunk-wise scatter), decompressing
with the stdlib compression.zstd module when available (Python >= 3.14) and
the zstd CLI otherwise, and byte-compares against the emitted samples. Then
recomputes statistics, the missing-value policy, index rows and manifest
totals.
"""

import argparse
import array
import hashlib
import json
import math
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conus404_common as C  # noqa: E402

try:
    from compression import zstd as _zstd  # Python >= 3.14
except ImportError:  # pragma: no cover
    _zstd = None


def decompress(path: Path) -> bytes:
    if _zstd is not None:
        return _zstd.decompress(path.read_bytes())
    with open(path, "rb") as src:
        proc = subprocess.run(["zstd", "-q", "-d", "-c"], stdin=src,
                              stdout=subprocess.PIPE, check=True)
    return proc.stdout


def assemble_band(chunks, k: int, cy: int) -> bytes:
    """Row-wise assembly of chunk row cy at hour offset k from the 8 decompressed chunks."""
    band_rows = min(C.CY, C.NY - cy * C.CY)
    plane = k * C.CY * C.CX
    parts = []
    for r in range(band_rows):
        for cx in range(C.NCX):
            width = min(C.CX, C.NX - cx * C.CX)
            off = (plane + r * C.CX) * 4
            parts.append(chunks[cx][off:off + width * 4])
    return b"".join(parts)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_dir = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    dl = data_dir / "downloads" / C.DATASET_ID
    print(f"decoder: {'compression.zstd' if _zstd else 'zstd CLI'}")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest["dataset_id"] != C.DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != C.SERIES_ID:
        fail("expected exactly one primary series mlcape_f32")
    ms = series[0]

    index_path = data_dir / "index" / C.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    expected_hours = [b * C.CT + k for b in C.BLOCKS for k in C.HOUR_OFFSETS]
    if [r["time_index"] for r in rows] != expected_hours:
        fail("index time_index list does not match pinned blocks/stride")
    by_hour = {r["time_index"]: r for r in rows}

    out_dir = data_dir / "samples" / C.DATASET_ID / C.SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    expected_names = sorted(C.sample_name(h) for h in expected_hours)
    if on_disk != expected_names:
        fail(f"sample directory content mismatch ({len(on_disk)} files vs {len(expected_names)} expected)")

    # Time coordinate: the zarr time variable must equal the array index (hours since epoch).
    tcache = {}
    for h in expected_hours:
        k = h // C.TIME_CHUNK
        if k not in tcache:
            raw = decompress(dl / f"time/{k}")
            t = array.array("q")
            t.frombytes(raw)
            if sys.byteorder != "little":
                t.byteswap()
            tcache[k] = t
        if tcache[k][h - k * C.TIME_CHUNK] != h:
            fail(f"time coordinate mismatch at {h}")

    # Byte-level re-derivation, one chunk row (band) at a time.
    for block in C.BLOCKS:
        handles = {k: (out_dir / C.sample_name(block * C.CT + k)).open("rb") for k in C.HOUR_OFFSETS}
        try:
            for cy in range(C.NCY):
                chunks = []
                for cx in range(C.NCX):
                    raw = decompress(dl / f"MLCAPE/{block}.{cy}.{cx}")
                    if len(raw) != C.CHUNK_BYTES:
                        fail(f"chunk {block}.{cy}.{cx} decompressed to {len(raw)} bytes")
                    chunks.append(memoryview(raw))
                for k in C.HOUR_OFFSETS:
                    expected = assemble_band(chunks, k, cy)
                    fh = handles[k]
                    fh.seek(cy * C.CY * C.NX * 4)
                    got = fh.read(len(expected))
                    if got != expected:
                        fail(f"block {block} hour+{k} band {cy}: bytes differ from re-derivation")
        finally:
            for fh in handles.values():
                fh.close()
        print(f"block {block}: 24 fields byte-identical to re-derivation")

    total_bytes = 0
    total_zero = 0
    hashes = set()
    for h in expected_hours:
        r = by_hour[h]
        path = data_dir / r["sample_path"]
        raw = path.read_bytes()
        if len(raw) != C.FIELD_BYTES:
            fail(f"{path}: size {len(raw)}")
        want = {"dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "numeric_kind": "float",
                "bit_width": 32, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": C.FIELD_BYTES,
                "value_count": C.FIELD_VALUES, "shape": [C.NY, C.NX]}
        for key, val in want.items():
            if r.get(key) != val:
                fail(f"{path.name}: index {key}={r.get(key)!r} expected {val!r}")
        if r["sample_path"] != f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{C.sample_name(h)}":
            fail(f"{path.name}: sample_path")
        v = array.array("f")
        v.frombytes(raw)
        if sys.byteorder != "little":
            v.byteswap()
        nonfinite = 0
        negative = 0
        zeros = 0
        lo = math.inf
        hi = -math.inf
        for x in v:
            if x != x or x in (math.inf, -math.inf):
                nonfinite += 1
                continue
            if x == 0.0:
                zeros += 1
            elif x < 0.0:
                negative += 1
            if x < lo:
                lo = x
            if x > hi:
                hi = x
        if nonfinite:
            fail(f"{path.name}: {nonfinite} non-finite values (NaN fill is fatal)")
        if negative:
            fail(f"{path.name}: {negative} negative values")
        if lo == hi:
            fail(f"{path.name}: constant field")
        if lo != r["min"] or hi != r["max"]:
            fail(f"{path.name}: min/max {lo},{hi} vs index {r['min']},{r['max']}")
        zf = zeros / C.FIELD_VALUES
        if abs(zf - r["zero_fraction"]) > 1e-6 or zf > C.MAX_FIELD_ZERO_FRACTION:
            fail(f"{path.name}: zero fraction {zf}")
        distinct = len(set(v))
        if distinct != r["distinct_values"] or distinct < C.MIN_FIELD_DISTINCT:
            fail(f"{path.name}: distinct {distinct}")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != r["sha256"]:
            fail(f"{path.name}: sha256")
        hashes.add(digest)
        total_bytes += len(raw)
        total_zero += zeros
    if len(hashes) != len(expected_hours):
        fail("duplicate sample payloads")
    szf = total_zero / (C.FIELD_VALUES * len(expected_hours))
    if szf >= C.MAX_SERIES_ZERO_FRACTION:
        fail(f"series zero fraction {szf:.4f}")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} vs realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: samples={len(rows)} bytes={total_bytes} series_zero_fraction={szf:.4f}")


if __name__ == "__main__":
    main()
