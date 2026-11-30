#!/usr/bin/env bash
# Stream the local plot archives, keep only 'Image multi/*.TIF' members whose
# DJI XMP says BandName=NIR, validate the baseline TIFF layout, and copy the
# single uncompressed strip as raw little-endian uint16 (values as stored).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cirad_cocoa_p4m_nir_raw_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR/scripts" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import shutil
import sys
import tarfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import p4m_lib as L

data_root = Path(sys.argv[2])
download_dir = data_root / "downloads" / L.DATASET_ID
filter_dir = data_root / "filtered" / L.DATASET_ID
index_dir = data_root / "index" / L.DATASET_ID
samples_root = data_root / "samples" / L.DATASET_ID
out_dir = samples_root / L.SERIES_ID
MAX_PRIMARY_BYTES = 1_000_000_000
N = L.WIDTH * L.HEIGHT

for plot, fid, size, md5 in L.PLOTS:
    p = download_dir / f"{plot}.tar.gz"
    if not p.is_file() or p.stat().st_size != size:
        raise SystemExit(f"missing or incomplete {p}; run download.sh first")

shutil.rmtree(samples_root, ignore_errors=True)
out_dir.mkdir(parents=True)
filter_dir.mkdir(parents=True, exist_ok=True)
index_dir.mkdir(parents=True, exist_ok=True)

index, skipped = [], []
plot_stats = {}
total = 0
for plot, fid, size, md5 in L.PLOTS:
    band_counts = collections.Counter()
    other = collections.Counter()
    suffix_mismatch = []
    captures = set()
    emitted = 0
    with tarfile.open(download_dir / f"{plot}.tar.gz", "r|gz") as tf:
        for m in tf:
            if not m.name.startswith(plot + "/") and m.name != plot:
                raise SystemExit(f"{plot}: member outside plot directory: {m.name!r}")
            if not m.isfile():
                continue
            mm = L.MEMBER_RE.match(m.name)
            if not mm:
                parent = m.name.rsplit("/", 1)[0]
                ext = m.name.rsplit(".", 1)[-1].upper() if "." in m.name else ""
                other[f"{parent}/*.{ext}"] += 1
                continue
            stem, num = mm.group(2), mm.group(3)
            data = tf.extractfile(m).read()
            if len(data) != m.size:
                raise SystemExit(f"{m.name}: short read")
            hdr = L.frame_header(data)
            x = hdr["xmp"]
            band = x["band_name"]
            if not band or band != x["camera_band_name"]:
                raise SystemExit(f"{m.name}: inconsistent XMP band names {band!r}/{x['camera_band_name']!r}")
            band_counts[band] += 1
            if band != L.TARGET_BAND:
                if num.endswith("5"):
                    suffix_mismatch.append(m.name)
                continue
            if not num.endswith("5"):
                suffix_mismatch.append(m.name)
            if x["sensor_index"] != L.TARGET_SENSOR_INDEX:
                raise SystemExit(f"{m.name}: NIR band with SensorIndex {x['sensor_index']!r}")
            off, cnt = L.validate_nir_layout(data, hdr["tags"])
            strip = data[off:off + cnt]
            st = L.frame_stats(L.strip_values(strip))
            if st["low6_nonzero"]:
                raise SystemExit(f"{m.name}: {st['low6_nonzero']} pixels not a multiple of 64 (expected 10-bit MSB-aligned: value = code << 6)")
            black = L.tag_ints(hdr["tags"], 50714)[0] if 50714 in hdr["tags"] else None
            meta = {
                "plot": plot, "source_member": m.name, "band_name": band,
                "sensor_index": int(x["sensor_index"]), "capture_uuid": x["capture_uuid"],
                "drone_id": x["drone_id"], "relative_altitude_m": float(x["relative_altitude_m"]),
                "exposure_time_us": int(x["exposure_time_us"]), "sensor_gain": float(x["sensor_gain"]),
                "black_level": black, "tiff_datetime": L.tag_ascii(hdr["tags"], 306),
            }
            if x["capture_uuid"] in captures:
                raise SystemExit(f"{m.name}: duplicate NIR frame for capture {x['capture_uuid']}")
            captures.add(x["capture_uuid"])
            reason = L.degenerate_reason(st, N)
            if reason:
                skipped.append({**meta, "reason": reason, **st})
                print(f"skip {m.name} reason={reason}")
                continue
            name = L.sample_name(plot, stem)
            out = out_dir / name
            if out.exists():
                raise SystemExit(f"duplicate sample name {name}")
            out.write_bytes(strip)
            total += len(strip)
            if total > MAX_PRIMARY_BYTES:
                raise SystemExit(f"primary output exceeds cap: {total}")
            emitted += 1
            st.pop("low6_nonzero")
            index.append({
                "dataset_id": L.DATASET_ID, "series_id": L.SERIES_ID, "role": "primary",
                "sample_path": out.relative_to(data_root).as_posix(),
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(strip), "value_count": N,
                "sample_geometry": "2d_raster", "sample_rank": 2,
                "sample_shape": [L.HEIGHT, L.WIDTH], "sample_axes": ["y", "x"],
                "natural_record_kind": L.NATURAL_RECORD_KIND,
                "source_archive": f"{plot}.tar.gz",
                **meta,
                "sha256": hashlib.sha256(strip).hexdigest(),
                **st,
            })
    if emitted < L.MIN_FRAMES_PER_PLOT:
        raise SystemExit(f"{plot}: only {emitted} NIR frames emitted (< {L.MIN_FRAMES_PER_PLOT})")
    plot_stats[plot] = {
        "band_tiff_counts": dict(sorted(band_counts.items())),
        "other_members": dict(sorted(other.items())),
        "nir_emitted": emitted,
        "filename_suffix_band_mismatches": suffix_mismatch,
    }
    print(f"{plot}: bands={dict(band_counts)} nir_emitted={emitted} other={dict(other)} suffix_mismatch={len(suffix_mismatch)}")

if len(index) < L.MIN_FRAMES_TOTAL:
    raise SystemExit(f"only {len(index)} NIR frames (< {L.MIN_FRAMES_TOTAL})")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in index:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
alts = [r["relative_altitude_m"] for r in index]
stats = {
    "dataset_id": L.DATASET_ID,
    "frames": len(index),
    "primary_bytes": total,
    "plots": plot_stats,
    "skipped": skipped,
    "global_min": min(r["min"] for r in index),
    "global_max": max(r["max"] for r in index),
    "max_mode_fraction": max(r["mode_fraction"] for r in index),
    "max_near_full_scale_fraction": max(r["near_full_scale_count"] for r in index) / N,
    "frames_with_near_full_scale_pixels": sum(1 for r in index if r["near_full_scale_count"]),
    "frames_with_values_below_black_level": sum(1 for r in index if r["below_black_level_count"]),
    "black_levels": sorted({r["black_level"] for r in index}, key=str),
    "drone_ids": sorted({r["drone_id"] for r in index}),
    "relative_altitude_m_range": [min(alts), max(alts)],
    "exposure_time_us_range": [min(r["exposure_time_us"] for r in index), max(r["exposure_time_us"] for r in index)],
    "sensor_gains": sorted({r["sensor_gain"] for r in index}),
    "tiff_datetime_range": [min(r["tiff_datetime"] for r in index), max(r["tiff_datetime"] for r in index)],
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"built frames={len(index)} skipped={len(skipped)} primary_bytes={total} "
      f"range={stats['global_min']}..{stats['global_max']} altitude={stats['relative_altitude_m_range']} "
      f"black_levels={stats['black_levels']} drones={len(stats['drone_ids'])}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
