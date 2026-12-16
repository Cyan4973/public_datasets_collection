#!/usr/bin/env bash
# Fetch the hemibrain v1.2 segmentation scale metadata and the single
# 1024 nm shard from the public FlyEM Neuroglancer bucket; pin size + MD5.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="janelia_hemibrain_v12_connectome_segmentation_1um_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://storage.googleapis.com/neuroglancer-janelia-flyem-hemibrain/v1.2/segmentation"
UA="openzl-public-datasets-hemibrain-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# name|url|size|md5 (md5 = GCS x-goog-hash md5, base64 decoded to hex)
RESOURCES=(
  "info|$BASE/info|3472|e37f656ecca8276fdd56788ad4fc2880"
  "0.shard|$BASE/1024.0x1024.0x1024.0/0.shard|21758008|f48497b172c7bef9eca54a85ec46d414"
)

total=0
for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r name url size md5 <<<"$entry"
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] \
     && [[ "$(md5sum "$target" | awk '{print $1}')" == "$md5" ]]; then
    echo "cache_hit file=$name bytes=$size"
  else
    rm -f "$target"
    echo "fetch file=$name expected_bytes=$size url=$url"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      echo "partial file already complete-sized; validating without refetch"
    else
    curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$url"
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size" ]]; then
      echo "size mismatch file=$name expected=$size actual=$actual" >&2
      [[ "$actual" -gt "$size" ]] && rm -f "$target.part"
      exit 1
    fi
    got_md5="$(md5sum "$target.part" | awk '{print $1}')"
    if [[ "$got_md5" != "$md5" ]]; then
      echo "md5 mismatch file=$name expected=$md5 actual=$got_md5" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  total=$((total + size))
done

# Semantic validation: info must describe the pinned uint64 compressed_segmentation
# scale, and the shard index must point at a gzip minishard index ending at EOF.
python3 -I - "$DOWNLOAD_DIR/info" "$DOWNLOAD_DIR/0.shard" <<'PY'
import gzip, json, struct, sys
info = json.load(open(sys.argv[1]))
assert info["data_type"] == "uint64" and info["type"] == "segmentation", "not a uint64 segmentation"
scale = [s for s in info["scales"] if s["key"] == "1024.0x1024.0x1024.0"]
assert len(scale) == 1 and scale[0]["size"] == [269, 309, 324], "1024 nm scale missing or resized"
assert scale[0]["encoding"] == "compressed_segmentation", "unexpected encoding"
data = open(sys.argv[2], "rb").read()
start, end = struct.unpack_from("<QQ", data, 0)
assert 16 + end == len(data) and start < end, f"shard index inconsistent: {start} {end} {len(data)}"
raw = gzip.decompress(data[16 + start:16 + end])
assert len(raw) % 24 == 0 and len(raw) // 24 == 140, f"unexpected minishard index ({len(raw)} bytes)"
print(f"semantic_ok listed_chunks={len(raw) // 24} minishard_index_bytes={end - start}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID files=${#RESOURCES[@]} bytes=$total"
