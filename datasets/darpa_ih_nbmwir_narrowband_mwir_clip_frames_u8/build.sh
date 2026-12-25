#!/usr/bin/env bash
# Build one sample per distinct NBMWIR step clip from local files only: parse
# the ENVI header, check it against the pinned selection, and copy the
# headerless uint8 BSQ cube unchanged (frame-major, row-major within a frame:
# axes [frame, y, x] = [bands, 240, 320]).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import shutil
import sys
from pathlib import Path

recipe = Path(sys.argv[1])
data_root = Path(sys.argv[2])
DATASET_ID = "darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8"
SERIES_ID = "nbmwir_counts_u8"
W, H = 320, 240
FRAME = W * H
MAX_PRIMARY_BYTES = 1_000_000_000

dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filter_dir = data_root / "filtered" / DATASET_ID
if out_dir.exists():
    shutil.rmtree(out_dir)
for d in (out_dir, index_dir, filter_dir):
    d.mkdir(parents=True, exist_ok=True)


def parse_envi(text: str) -> dict[str, str]:
    if not text.startswith("ENVI"):
        raise SystemExit("not an ENVI header")
    kv: dict[str, str] = {}
    lines = text.replace("\r", "").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if "=" in line:
            k, v = line.split("=", 1)
            v = v.strip()
            if v.startswith("{"):
                while "}" not in v and i + 1 < len(lines):
                    i += 1
                    v += " " + lines[i].strip()
                v = v.strip("{} ").strip()
            kv[k.strip().lower()] = v
        i += 1
    return kv


rows = []
tsv = (recipe / "scripts" / "selection.tsv").read_text(encoding="utf-8").splitlines()
head = tsv[0].split("\t")
for ln in tsv[1:]:
    if ln.strip():
        rows.append(dict(zip(head, ln.split("\t"))))
kept_rows = [r for r in rows if r["keep"] == "1"]
dups = [r for r in rows if r["keep"] != "1"]

index = []
total = 0
frame_owner: dict[str, str] = {}
for r in kept_rows:
    stem = r["stem"]
    hdr = parse_envi((dl / "hdr" / f"{stem}.hdr").read_text(encoding="ascii"))
    bands = int(r["bands"])
    want = {"samples": "320", "lines": "240", "bands": str(bands), "header offset": "0",
            "data type": "1", "interleave": "bsq", "byte order": "0", "file type": "envi standard"}
    for k, v in want.items():
        if hdr.get(k, "").lower() != v:
            raise SystemExit(f"{stem}: header {k}={hdr.get(k)!r}, want {v!r}")
    raw = (dl / "raw" / f"{stem}.raw").read_bytes()
    if len(raw) != FRAME * bands or len(raw) != int(r["raw_size"]):
        raise SystemExit(f"{stem}: size {len(raw)} != 76800*{bands}")
    if hashlib.md5(raw).hexdigest() != r["raw_md5_etag"]:
        raise SystemExit(f"{stem}: MD5 differs from pinned ETag")
    counts = collections.Counter(raw)
    mode_value, mode_n = counts.most_common(1)[0]
    lo, hi = min(counts), max(counts)
    const_frames = 0
    repeated_frames = 0
    frame_means = []
    for f in range(bands):
        fr = raw[f * FRAME:(f + 1) * FRAME]
        if fr.count(fr[0]) == FRAME:
            const_frames += 1
        frame_means.append(sum(fr) / FRAME)
        fh = hashlib.sha256(fr).hexdigest()
        if fh in frame_owner:
            if frame_owner[fh] != stem:
                raise SystemExit(f"{stem} frame {f} duplicates a frame of {frame_owner[fh]}")
            repeated_frames += 1
        frame_owner.setdefault(fh, stem)
    if repeated_frames > bands // 2:
        raise SystemExit(f"{stem}: {repeated_frames} repeated (frozen) frames")
    # Degenerate-clip rejection (saturated 0/255 pixels are kept as stored).
    if lo == hi:
        raise SystemExit(f"{stem}: constant clip")
    if const_frames:
        raise SystemExit(f"{stem}: {const_frames} constant frames")
    if len(counts) < 32 or mode_n / len(raw) > 0.5:
        raise SystemExit(f"{stem}: degenerate clip distinct={len(counts)} mode_fraction={mode_n/len(raw):.3f}")
    srt_cum = 0
    p = {}
    for v in range(256):
        srt_cum += counts.get(v, 0)
        for q in (1, 50, 99):
            if q not in p and srt_cum >= len(raw) * q / 100:
                p[q] = v
    name = f"{stem.replace('_DistStA', '')}.u8"
    out = out_dir / name
    out.write_bytes(raw)
    total += len(raw)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output exceeds 1 GB cap")
    index.append({
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
        "sample_path": out.relative_to(data_root).as_posix(),
        "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
        "element_size_bytes": 1, "sample_size_bytes": len(raw), "value_count": len(raw),
        "sample_geometry": "3d_video_clip", "sample_rank": 3,
        "sample_shape": [bands, H, W], "sample_axes": ["frame", "y", "x"],
        "natural_record_kind": "nbmwir_step_clip_envi_cube",
        "source_key": r["raw_key"], "source_md5_etag": r["raw_md5_etag"],
        "path": int(r["path"]), "step": int(r["step"]), "pointing": r["pointing"],
        "frames": bands, "repeated_frames": repeated_frames,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": lo, "max": hi, "distinct_values": len(counts),
        "mode_value": mode_value, "mode_fraction": round(mode_n / len(raw), 6),
        "zero_count": counts.get(0, 0), "saturated_count": counts.get(255, 0),
        "p1": p[1], "median": p[50], "p99": p[99],
        "frame_mean_range": [round(min(frame_means), 3), round(max(frame_means), 3)],
    })
    print(f"{name} frames={bands} range={lo}..{hi} p1={p[1]} med={p[50]} p99={p[99]} "
          f"mode={mode_value}@{mode_n/len(raw):.3f} zeros={counts.get(0,0)} sat={counts.get(255,0)}")

if len({r["sha256"] for r in index}) != len(index):
    raise SystemExit("duplicate clip payloads")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for rec in index:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
stats = {
    "dataset_id": DATASET_ID,
    "listed_nbmwir_files": len(rows),
    "clips": len(index),
    "excluded_upstream_duplicates": {r["stem"]: r["duplicate_of"] for r in dups},
    "primary_bytes": total,
    "primary_values": total,
    "frames_total": sum(r["frames"] for r in index),
    "repeated_frames_total": sum(r["repeated_frames"] for r in index),
    "clips_per_path": {str(k): v for k, v in sorted(collections.Counter(r["path"] for r in index).items())},
    "global_min": min(r["min"] for r in index),
    "global_max": max(r["max"] for r in index),
    "median_range": [min(r["median"] for r in index), max(r["median"] for r in index)],
    "max_mode_fraction": max(r["mode_fraction"] for r in index),
    "max_saturated_fraction": max(r["saturated_count"] / r["value_count"] for r in index),
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"built clips={len(index)} frames={stats['frames_total']} primary_bytes={total} "
      f"range={stats['global_min']}..{stats['global_max']} medians={stats['median_range']}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
