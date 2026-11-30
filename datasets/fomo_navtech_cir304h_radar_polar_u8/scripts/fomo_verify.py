#!/usr/bin/env python3
"""Independently re-derive and check every FoMo Navtech sample.

Usage: fomo_verify.py <data_root> <manifest.toml>

Uses fomo_verify_decode (separate chunk walker and flat-buffer unfilter), its
own metadata checks and its own statistics code; never imports fomo_png or
fomo_build.
"""
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fomo_pins  # noqa: E402
import fomo_verify_decode as vdec  # noqa: E402

DATASET_ID = "fomo_navtech_cir304h_radar_polar_u8"
SERIES_ID = "navtech_polar_power_u8"
AZ, BINS, META = 400, 6848, 11
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def stats_of(power):
    hist = [0] * 256
    for v in power:
        hist[v] += 1
    n = len(power)
    present = [v for v in range(256) if hist[v]]
    dom = max(range(256), key=lambda v: (hist[v], -v))
    far_hist = [0] * 256
    for az in range(AZ):
        for v in power[az * BINS + BINS - BINS // 8:(az + 1) * BINS]:
            far_hist[v] += 1
    half = (AZ * (BINS // 8)) // 2
    acc = 0
    floor = None
    for v in range(256):
        acc += far_hist[v]
        if acc > half:
            floor = v
            break
    return {
        "min": present[0],
        "max": present[-1],
        "distinct_values": len(present),
        "zero_fraction": round(hist[0] / n, 6),
        "dominant_value": dom,
        "dominant_share": round(hist[dom] / n, 6),
        "mean": round(sum(v * hist[v] for v in range(256)) / n, 4),
        "far_range_noise_floor": floor,
        "noise_floor_fraction": round(sum(hist[: floor + 1]) / n, 6),
    }


def main():
    root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text())
    dl = root / "downloads" / DATASET_ID
    lic = dl / "LICENSE.txt"
    lic_bytes = lic.read_bytes() if lic.is_file() else b""
    if hashlib.sha256(lic_bytes).hexdigest() != fomo_pins.LICENSE_SHA256 or \
            b"Creative Commons Attribution 4.0" not in lic_bytes:
        fail("LICENSE.txt missing, changed, or not CC BY 4.0")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(fomo_pins.SCANS):
        fail(f"{len(rows)} index rows for {len(fomo_pins.SCANS)} pinned scans")
    by_key = {r.get("source_key"): r for r in rows}
    if set(by_key) != {k for k, _, _ in fomo_pins.SCANS}:
        fail("index source keys differ from pinned scans")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.iterdir()}
    listed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != listed:
        fail(f"sample dir mismatch: extra={sorted(on_disk - listed)[:3]} missing={sorted(listed - on_disk)[:3]}")
    digests = set()
    total = 0
    sizes = []
    for key, size, etag in fomo_pins.SCANS:
        _, dep, traj, sensor, fname = key.split("/")
        if sensor != "navtech" or not fname.endswith(".png") or len(fname) != 20:
            fail(f"bad pinned key {key}")
        ts_name = int(fname[:16])
        src = dl / dep / traj / fname
        buf = src.read_bytes()
        if len(buf) != size or hashlib.md5(buf).hexdigest() != etag:
            fail(f"{src}: size/md5 mismatch")
        (w, h), power, meta, _ = vdec.decode(buf)
        if (w, h) != (BINS + META, AZ) or len(power) != AZ * BINS:
            fail(f"{src}: geometry {w}x{h}")
        times = [m[0] for m in meta]
        encs = [m[1] for m in meta]
        if any(m[2] for m in meta):
            fail(f"{src}: metadata pad column not zero")
        if abs(times[0] - ts_name) > 1_000_000 or not all(a < b for a, b in zip(times, times[1:])):
            fail(f"{src}: azimuth timestamps inconsistent with filename")
        if max(encs) >= 5600 or any((b - a) % 5600 in (0,) or (b - a) % 5600 > 28 for a, b in zip(encs, encs[1:])):
            fail(f"{src}: encoder sequence not monotone mod 5600")
        row = by_key[key]
        sample = root / row["sample_path"]
        if sample.read_bytes() != power:
            fail(f"{sample}: bytes differ from independent decode")
        digest = hashlib.sha256(power).hexdigest()
        if digest in digests:
            fail(f"{sample}: duplicate payload")
        digests.add(digest)
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": AZ * BINS,
            "value_count": AZ * BINS, "sample_shape": [AZ, BINS], "deployment": dep, "trajectory": traj,
            "scan_timestamp_us": ts_name, "source_size_bytes": size, "source_etag_md5": etag,
            "sha256": digest,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{dep}__{traj}__{fname[:16]}.bin",
        }
        st = stats_of(power)
        expect.update(st)
        for k in REQUIRED:
            if k not in row:
                fail(f"{sample}: index missing {k}")
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{sample}: index {k}={row.get(k)!r}, recomputed {v!r}")
        if st["min"] == st["max"] or st["distinct_values"] < 32 or st["dominant_share"] > 0.5:
            fail(f"{sample}: degenerate scan {st}")
        total += len(power)
        sizes.append(len(power))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    deps = {r["deployment"] for r in rows}
    trajs = {(r["deployment"], r["trajectory"]) for r in rows}
    print(f"verify ok samples={len(rows)} total_bytes={total} deployments={len(deps)} "
          f"trajectories={len(trajs)} median_values={sorted(sizes)[len(sizes) // 2]}")


if __name__ == "__main__":
    main()
