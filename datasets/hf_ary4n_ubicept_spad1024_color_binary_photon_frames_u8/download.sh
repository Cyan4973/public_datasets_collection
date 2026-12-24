#!/usr/bin/env bash
# Fetch 50 evenly spaced complete binary SPAD frames (1 MiB each) per scene from
# the six pinned aRy4n/real-color-SPAD-indoor6 data.ubi.h5 files with HTTP range
# requests (curl only), plus each scene's capture configuration. The 12-16 GB
# HDF5 files are never downloaded whole. Expected total: ~315 MB.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_ary4n_ubicept_spad1024_color_binary_photon_frames_u8"
REV="898c3d3d4fe831eb092a4ff9ae5b327d3e0a3e62"
BASE="https://huggingface.co/datasets/aRy4n/real-color-SPAD-indoor6/resolve/$REV"
PER_SCENE=50
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR/config" "$DOWNLOAD_DIR/frames" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV per_scene=$PER_SCENE"

# Parser self-test on a synthetic HDF5 file before touching the network.
python3 -I "$RECIPE_DIR/scripts/selftest.py" > "$LOG_DIR/selftest.latest.log" 2>&1 || {
  echo "FATAL: spad_h5 self-test failed (see $LOG_DIR/selftest.latest.log)" >&2; exit 1; }
echo "[$(date -Is)] parser self-test OK"

# scene  config_size  config_sha256
CONFIGS="christmasLights0003 4031 1b39cda6822c998135fedff7925d4b1418901912018d03d9205cb4129adb667a
compositeScene0001 4030 e7be8d18da604f31fe7f3340543d65197f65c80af254a2164b23aaa7de8bdbd8
dieDrop0001 4023 bb35329b23f9197e88eb3a8a1ddde94d0f5bca56587fdececbc4c8989fe561e9
dieDrop0002 4023 0f78b4b9aeebd54d7fe171c74545b3df7c21857e1ec9661ce947d3f0a089bea8
helmet0001 4022 6d2a474b5c9ab54a2ec554ee71b67c7e0ebd250827734ec20002e937eee26bf8
helmet0002 4022 ad39cd24425286c1c848dd4e64b827541d605bff95e126834d94a05a14ee85c8"

while read -r scene size sha; do
  out="$DOWNLOAD_DIR/config/$scene.report_graph_config.json"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    rm -f "$out.part"
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --max-time 120 --max-filesize 100000 --output "$out.part" "$BASE/$scene/report_graph_config.json"
    mv "$out.part" "$out"
  fi
  [ "$(stat -c %s "$out")" = "$size" ] || { echo "FATAL: size mismatch for $out" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $out" >&2; exit 1; }
done <<< "$CONFIGS"

python3 -I - "$DOWNLOAD_DIR/config" <<'PY'
import json, sys
from pathlib import Path
for p in sorted(Path(sys.argv[1]).glob("*.report_graph_config.json")):
    scene = p.name.split(".")[0]
    d = json.loads(p.read_text())
    cam = [n for n in d["nodes"] if n.get("type_id") == "PolycamHFR"]
    wr = [n for n in d["nodes"] if n.get("type_id") == "ChunkWriteHDF5"]
    if len(cam) != 1 or len(wr) != 1:
        raise SystemExit(f"{p}: unexpected node graph")
    s = cam[0]["schedule"]
    got = (s["binary_frame_rate_fps"], s["exposure_length_ns"], s["num_integrated_binary_frames"], s["roi"],
           wr[0]["compression_level"], wr[0]["base_dir"].rstrip("/").split("/")[-1])
    want = (4000.0, 1000, 1, [0, 1024, 0, 1024], 0, scene)
    if got != want:
        raise SystemExit(f"{p}: capture configuration {got} != {want}")
print("capture configurations OK (4000 fps, 1000 ns, 1 binary frame/chunk, 1024x1024, uncompressed)")
PY

python3 -I "$RECIPE_DIR/scripts/fetch_frames.py" --out "$DOWNLOAD_DIR/frames" --per-scene "$PER_SCENE"

# Final semantic check of what is on disk.
python3 -I - "$DOWNLOAD_DIR/frames" "$PER_SCENE" <<'PY'
import hashlib, json, sys
from pathlib import Path
root, per = Path(sys.argv[1]), int(sys.argv[2])
scenes = ["christmasLights0003", "compositeScene0001", "dieDrop0001", "dieDrop0002", "helmet0001", "helmet0002"]
total = 0
for sc in scenes:
    recs = {}
    for line in (root / sc / "frames.jsonl").read_text().splitlines():
        r = json.loads(line)
        recs[r["target_index"]] = r
    if sorted(recs) != list(range(per)):
        raise SystemExit(f"{sc}: target indices incomplete ({len(recs)})")
    for r in recs.values():
        b = (root / sc / f"{r['chunk']}.u8").read_bytes()
        if len(b) != 1048576 or hashlib.sha256(b).hexdigest() != r["sha256"]:
            raise SystemExit(f"{sc}/{r['chunk']}: size/sha mismatch")
        if b.translate(None, b"\x00\x01") or b.count(1) != r["ones"] or r["ones"] == 0:
            raise SystemExit(f"{sc}/{r['chunk']}: invalid binary frame")
        total += len(b)
    for stray in (root / sc).glob("*.part"):
        stray.unlink()
print(f"frames OK: {len(scenes) * per} frames, {total} bytes")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
