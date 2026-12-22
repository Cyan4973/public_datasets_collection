#!/usr/bin/env python3
"""Independent verification of the GDP hourly drifter lat/lon float32 samples.

usage: verify.py <data_root> <recipe_dir>

Re-implements the selection (GPS per location_type comments, rowsize >= 1000,
end_date < 2020-01-01) without importing build/selection code, re-decodes every
kept trajectory from the downloaded zarr chunks, and requires each sample file
to equal the exact float32 narrowing of the source <f8 values. Also checks the
index fields, stored-dtype min/max, ranges, NaN-free policy, degenerate or
duplicate samples, lat/lon pairing, floors, and manifest counts/sizes.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import statistics
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdp_zarr as gz  # noqa: E402

DATASET_ID = "noaa_gdp_hourly_drifter_trajectory_lat_f32"
CH = 385186
REQ = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    data_root, recipe_dir = Path(sys.argv[1]), Path(sys.argv[2])
    zdir = data_root / "downloads" / DATASET_ID / "zarr"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    meta = json.loads((zdir / ".zmetadata").read_text())["metadata"]
    if meta["location_type/.zattrs"].get("comments") != "0 (Argos), 1 (GPS)":
        fail("location_type encoding")

    def traj(var, dtype, size, fmt):
        n, _ = gz.check_zarray(meta[f"{var}/.zarray"], dtype)
        raw, _ = gz.decode_chunk((zdir / var / "0").read_bytes(), size, n)
        return struct.unpack(f"<{n}{fmt}", raw)

    rs = traj("rowsize", "<i4", 4, "i")
    lt = traj("location_type", "|i1", 1, "b")
    ids = traj("id", "<i8", 8, "q")
    ed = traj("end_date", "<f4", 4, "f")
    cutoff = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc).timestamp()
    if sum(rs) != 197214787:
        fail("rowsize sum")
    expected = {}
    off = 0
    for i, r in enumerate(rs):
        if lt[i] == 1 and r >= 1000 and math.isfinite(ed[i]) and ed[i] < cutoff:
            expected[f"gdp_{i:05d}_{ids[i]}.bin"] = (off, r)
        off += r

    rows = [json.loads(l) for l in open(data_root / "index" / DATASET_ID / "samples.jsonl")]
    by_series: dict[str, dict] = {}
    for r in rows:
        for k in REQ:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"],
                r["float_format"]) != (DATASET_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"index row fields {r['sample_path']}")
        by_series.setdefault(r["series_id"], {})[Path(r["sample_path"]).name] = r
    if set(by_series) != {"lat", "lon"}:
        fail(f"series set {sorted(by_series)}")
    if set(by_series["lat"]) != set(by_series["lon"]):
        fail("lat and lon sample sets differ")
    names = set(by_series["lat"])
    if not names <= set(expected):
        fail("sample not in re-derived selection")
    build_stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    n_dropped = sum(build_stats["dropped"].values())
    if len(expected) - len(names) != n_dropped:
        fail(f"{len(expected) - len(names)} selected drifters missing but build reports {n_dropped} drops")
    print(f"selected={len(expected)} written={len(names)} dropped={n_dropped} {build_stats['dropped']}")

    cache: dict[tuple, tuple] = {}

    def read(var: str, start: int, count: int) -> list:
        out = []
        pos, end = start, start + count
        while pos < end:
            c = pos // CH
            key = (var, c)
            if key not in cache:
                if len(cache) > 6:
                    cache.clear()
                raw, _ = gz.decode_chunk((zdir / var / str(c)).read_bytes(), 8, CH)
                cache[key] = struct.unpack(f"<{CH}d", raw)
            take = min(end, (c + 1) * CH) - pos
            out.extend(cache[key][pos - c * CH:pos - c * CH + take])
            pos += take
        return out

    totals = {}
    for sid, (lo, hi) in (("lat", (-90.0, 90.0)), ("lon", (-180.0, 180.0))):
        hashes = set()
        nvals = nbytes = 0
        counts = []
        for name in sorted(names):
            r = by_series[sid][name]
            start, count = expected[name]
            p = data_root / r["sample_path"]
            b = p.read_bytes()
            if r["sample_path"] != f"samples/{DATASET_ID}/{sid}/{name}":
                fail(f"sample path {r['sample_path']}")
            if len(b) != 4 * count or r["value_count"] != count or r["sample_size_bytes"] != len(b):
                fail(f"{sid}/{name}: size/count mismatch")
            src = read(sid, start, count)
            stored = struct.unpack(f"<{count}f", b)
            if list(stored) != src:  # exact narrowing: every stored f32 equals the source f8 value
                fail(f"{sid}/{name}: stored values differ from source (not an exact narrowing)")
            if any(not math.isfinite(v) or not (lo <= v <= hi) for v in stored):
                fail(f"{sid}/{name}: non-finite or out-of-range value")
            if r["min"] != min(stored) or r["max"] != max(stored):
                fail(f"{sid}/{name}: index min/max not from stored float32")
            distinct = len(set(stored))
            if distinct < 100:
                fail(f"{sid}/{name}: degenerate ({distinct} distinct values)")
            if max(stored.count(v) for v in (stored[0], statistics.median_low(stored))) >= 0.8 * count:
                fail(f"{sid}/{name}: fill-like constant run")
            h = hashlib.sha256(b).hexdigest()
            if h in hashes:
                fail(f"{sid}/{name}: duplicate sample")
            hashes.add(h)
            nvals += count
            nbytes += len(b)
            counts.append(count)
        if nvals < 10000 or statistics.median(counts) < 1000:
            fail(f"{sid}: below floor")
        totals[sid] = (len(counts), nbytes, nvals, statistics.median(counts))
        print(f"{sid}: samples={len(counts)} values={nvals} bytes={nbytes} median={statistics.median(counts)} "
              f"min={min(counts)} max={max(counts)}")

    ms = {s["id"]: s for s in manifest["series"]}
    for sid, (n, nbytes, _, _) in totals.items():
        s = ms.get(sid)
        if s is None or s.get("role") != "primary":
            fail(f"manifest series {sid} missing or not primary")
        if s["sample_count"] != n or s["total_size_bytes"] != nbytes:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {n}/{nbytes}")
        for k in ("representation_class", "natural_record_kind", "source_format", "source_field"):
            if not s.get(k):
                fail(f"manifest {sid}: missing {k}")
    if sum(t[1] for t in totals.values()) > 1_000_000_000:
        fail("primary output over 1 GB")
    print("verify ok")


if __name__ == "__main__":
    main()
