#!/usr/bin/env python3
"""Build (or check) FoMo Navtech CIR-304H polar power scans.

  fomo_build.py check <png> <s3-key> <size> <etag>   validate one download
  fomo_build.py build <data_root>                    emit samples + index
"""
import collections
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fomo_png  # noqa: E402
import fomo_pins  # noqa: E402

DATASET_ID = "fomo_navtech_cir304h_radar_polar_u8"
SERIES_ID = "navtech_polar_power_u8"
FAR_RANGE_BINS = fomo_png.BINS // 8  # last 856 range bins (outer eighth)
MIN_DISTINCT = 32
MAX_DOMINANT_SHARE = 0.5


def local_rel(key):
    # data/<deployment>/<trajectory>/navtech/<ts>.png -> <deployment>/<trajectory>/<ts>.png
    parts = key.split("/")
    if len(parts) != 5 or parts[0] != "data" or parts[3] != "navtech":
        raise SystemExit(f"unexpected key {key}")
    return f"{parts[1]}/{parts[2]}/{parts[4]}"


def file_ts(key):
    return int(key.rsplit("/", 1)[1][:-4])


def decode_scan(data, key):
    _, rows = fomo_png.decode_gray8(data)
    return fomo_png.split_scan(rows, file_ts(key))


def power_stats(power):
    counts = collections.Counter(power)
    n = len(power)
    dom_val, dom_cnt = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))  # ties -> smallest value
    far = bytearray()
    for r in range(fomo_png.HEIGHT):
        row_end = (r + 1) * fomo_png.BINS
        far += power[row_end - FAR_RANGE_BINS:row_end]
    far_sorted = sorted(far)
    floor = far_sorted[len(far_sorted) // 2]
    at_or_below = sum(c for v, c in counts.items() if v <= floor)
    return {
        "min": min(counts),
        "max": max(counts),
        "distinct_values": len(counts),
        "zero_fraction": round(counts.get(0, 0) / n, 6),
        "dominant_value": dom_val,
        "dominant_share": round(dom_cnt / n, 6),
        "mean": round(sum(v * c for v, c in counts.items()) / n, 4),
        "far_range_noise_floor": floor,
        "noise_floor_fraction": round(at_or_below / n, 6),
    }


def degenerate(stats):
    if stats["min"] == stats["max"]:
        return "constant scan"
    if stats["distinct_values"] < MIN_DISTINCT:
        return f"only {stats['distinct_values']} distinct values"
    if stats["dominant_share"] > MAX_DOMINANT_SHARE:
        return f"dominant value {stats['dominant_value']} covers {stats['dominant_share']:.1%}"
    return None


def cmd_check(png, key, size, etag):
    data = Path(png).read_bytes()
    if len(data) != int(size):
        raise SystemExit(f"{png}: size {len(data)} != pinned {size}")
    if hashlib.md5(data).hexdigest() != etag:
        raise SystemExit(f"{png}: md5 != pinned ETag {etag}")
    power, meta = decode_scan(data, key)
    stats = power_stats(power)
    bad = degenerate(stats)
    if bad:
        raise SystemExit(f"{png}: {bad}")
    print(f"check ok {local_rel(key)} encoder_steps={meta['encoder_steps']} "
          f"dt0={meta['row0_minus_filename_us']} distinct={stats['distinct_values']}")


def cmd_build(data_root):
    root = Path(data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    lic = dl / "LICENSE.txt"
    if not lic.is_file() or hashlib.sha256(lic.read_bytes()).hexdigest() != fomo_pins.LICENSE_SHA256:
        raise SystemExit("LICENSE.txt missing or changed; run download.sh")
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows = []
    stats_rows = []
    seen = {}
    for key, size, etag in fomo_pins.SCANS:
        src = dl / local_rel(key)
        if not src.is_file():
            raise SystemExit(f"missing {src}; run download.sh")
        data = src.read_bytes()
        if len(data) != size or hashlib.md5(data).hexdigest() != etag:
            raise SystemExit(f"{src}: size/md5 does not match pinned {size}/{etag}")
        power, meta = decode_scan(data, key)
        if len(power) != fomo_png.HEIGHT * fomo_png.BINS:
            raise SystemExit(f"{src}: power length {len(power)}")
        stats = power_stats(power)
        bad = degenerate(stats)
        if bad:
            raise SystemExit(f"{src}: {bad}")
        digest = hashlib.sha256(power).hexdigest()
        if digest in seen:
            raise SystemExit(f"{src}: duplicate payload of {seen[digest]}")
        seen[digest] = key
        dep, traj, _, name = key.split("/")[1:]
        name = name[:-4]
        out = out_dir / f"{dep}__{traj}__{name}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(power)
        os.replace(tmp, out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(power),
            "value_count": len(power),
            "sample_shape": [fomo_png.HEIGHT, fomo_png.BINS],
            "sample_axes": ["azimuth", "range_bin"],
            "deployment": dep,
            "trajectory": traj,
            "scan_timestamp_us": int(name),
            "source_key": key,
            "source_size_bytes": size,
            "source_etag_md5": etag,
            "sha256": digest,
        }
        row.update(stats)
        rows.append(row)
        stats_rows.append({"source_key": key, **meta})
        print(f"sample {out.name} distinct={stats['distinct_values']} zero={stats['zero_fraction']} "
              f"dominant={stats['dominant_value']}@{stats['dominant_share']} floor={stats['far_range_noise_floor']}"
              f" floor_frac={stats['noise_floor_fraction']}", flush=True)
    with open(index_dir / "samples.jsonl.tmp", "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    total = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "samples": len(rows),
        "total_bytes": total,
        "deployments": len({r["deployment"] for r in rows}),
        "trajectories": len({(r["deployment"], r["trajectory"]) for r in rows}),
        "mean_zero_fraction": round(sum(r["zero_fraction"] for r in rows) / len(rows), 6),
        "max_dominant_share": max(r["dominant_share"] for r in rows),
        "mean_noise_floor_fraction": round(sum(r["noise_floor_fraction"] for r in rows) / len(rows), 6),
        "scan_metadata": stats_rows,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build ok samples={len(rows)} total_bytes={total} deployments={summary['deployments']} "
          f"trajectories={summary['trajectories']} mean_zero_fraction={summary['mean_zero_fraction']} "
          f"max_dominant_share={summary['max_dominant_share']} "
          f"mean_noise_floor_fraction={summary['mean_noise_floor_fraction']}")


def main():
    if len(sys.argv) == 6 and sys.argv[1] == "check":
        cmd_check(*sys.argv[2:])
    elif len(sys.argv) == 3 and sys.argv[1] == "build":
        cmd_build(sys.argv[2])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
