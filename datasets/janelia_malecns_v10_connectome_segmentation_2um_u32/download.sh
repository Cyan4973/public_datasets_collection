#!/usr/bin/env bash
# Fetch the Male CNS v1.0 segmentation scale metadata and the single 2048 nm
# shard from the public FlyEM release bucket (gs://flyem-male-cns); pin size + MD5.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="janelia_malecns_v10_connectome_segmentation_2um_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://storage.googleapis.com/flyem-male-cns/v1.0/segmentation"
UA="openzl-public-datasets-malecns-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# name|url|size|md5 (md5 = GCS md5Hash / x-goog-hash md5, base64 decoded to hex)
RESOURCES=(
  "info|$BASE/info|7606|fbb0954aa9cbc273ec1c46a210c3f3c6"
  "0.shard|$BASE/2048x2048x2048/0.shard|10628468|a9e872bcb9b2f8e5d225212879dcf1db"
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
# 2048 nm scale, and the shard index must point at two gzip minishard indices
# (109 + 4 chunk entries) ending exactly at EOF.
python3 -I - "$DOWNLOAD_DIR/info" "$DOWNLOAD_DIR/0.shard" <<'PY'
import gzip, json, struct, sys
info = json.load(open(sys.argv[1]))
assert info["data_type"] == "uint64" and info["type"] == "segmentation", "not a uint64 segmentation"
scale = [s for s in info["scales"] if s["key"] == "2048x2048x2048"]
assert len(scale) == 1 and scale[0]["size"] == [368, 306, 526], "2048 nm scale missing or resized"
assert scale[0]["encoding"] == "compressed_segmentation", "unexpected encoding"
sh = scale[0]["sharding"]
assert (sh["minishard_bits"], sh["preshift_bits"], sh["shard_bits"], sh["hash"]) == (1, 9, 0, "identity"), sh
data = open(sys.argv[2], "rb").read()
s0, e0, s1, e1 = struct.unpack_from("<4Q", data, 0)
assert s0 < e0 <= s1 < e1 and 32 + e1 == len(data), f"shard index inconsistent: {(s0, e0, s1, e1)} {len(data)}"
n = []
for s, e in ((s0, e0), (s1, e1)):
    raw = gzip.decompress(data[32 + s:32 + e])
    assert len(raw) % 24 == 0, "minishard index not 3n uint64"
    n.append(len(raw) // 24)
assert n == [109, 4], f"unexpected minishard chunk counts {n}"
print(f"semantic_ok minishard_chunks={n} listed={sum(n)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID files=${#RESOURCES[@]} bytes=$total"
