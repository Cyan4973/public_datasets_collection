#!/usr/bin/env bash
# Fetch the H01 c3 segmentation multiscale info and the single 4096 nm shard
# from the public h01-release Google Cloud Storage bucket; pin identity.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_h01_c3_neuropil_segmentation_4um_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://storage.googleapis.com/h01-release/data/20210601/c3"
UA="openzl-public-datasets-h01-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- info (778 bytes stored gzip-encoded with Cache-Control no-transform; GCS
# serves the stored gzip bytes). Identity is pinned on the decompressed JSON so
# the check holds whether or not the client transparently decompresses.
INFO_JSON_SHA256="77d959684dbcd6ddf7c2a958d33bb189fb9fd889939d99c901886b93789db6a8"
info="$DOWNLOAD_DIR/info"
info_json_sha() {
  python3 -I -c 'import gzip,hashlib,sys
d=open(sys.argv[1],"rb").read()
d=gzip.decompress(d) if d[:2]==b"\x1f\x8b" else d
print(hashlib.sha256(d).hexdigest())' "$1"
}
if [[ -f "$info" && "$(info_json_sha "$info")" == "$INFO_JSON_SHA256" ]]; then
  echo "cache_hit file=info"
else
  echo "fetch file=info url=$BASE/info"
  curl --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$info.part" "$BASE/info"
  got="$(info_json_sha "$info.part")"
  if [[ "$got" != "$INFO_JSON_SHA256" ]]; then
    echo "info JSON sha256 mismatch expected=$INFO_JSON_SHA256 actual=$got" >&2
    rm -f "$info.part"
    exit 1
  fi
  mv "$info.part" "$info"
fi

# --- 4096 nm shard (stored identity-encoded, NEARLINE). md5 = GCS x-goog-hash
# md5 I/tHRb0mfoAvORBHUeCjSw== decoded to hex.
SHARD_SIZE=33149877
SHARD_MD5="23fb4745bd267e802f39104751e0a34b"
shard="$DOWNLOAD_DIR/0.shard"
url="$BASE/4096.0x4096.0x4224.0/0.shard"
if [[ -f "$shard" && "$(stat -c %s "$shard")" == "$SHARD_SIZE" ]] \
   && [[ "$(md5sum "$shard" | awk '{print $1}')" == "$SHARD_MD5" ]]; then
  echo "cache_hit file=0.shard bytes=$SHARD_SIZE"
else
  rm -f "$shard"
  echo "fetch file=0.shard expected_bytes=$SHARD_SIZE url=$url"
  if [[ -f "$shard.part" && "$(stat -c %s "$shard.part")" -ge "$SHARD_SIZE" ]]; then
    echo "partial file already complete-sized; validating without refetch"
  else
    curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$shard.part" "$url"
  fi
  actual="$(stat -c %s "$shard.part")"
  if [[ "$actual" != "$SHARD_SIZE" ]]; then
    echo "size mismatch file=0.shard expected=$SHARD_SIZE actual=$actual" >&2
    [[ "$actual" -gt "$SHARD_SIZE" ]] && rm -f "$shard.part"
    exit 1
  fi
  got_md5="$(md5sum "$shard.part" | awk '{print $1}')"
  if [[ "$got_md5" != "$SHARD_MD5" ]]; then
    echo "md5 mismatch file=0.shard expected=$SHARD_MD5 actual=$got_md5" >&2
    rm -f "$shard.part"
    exit 1
  fi
  mv "$shard.part" "$shard"
fi

# Semantic validation: info must describe the pinned uint64 compressed_segmentation
# scale with the expected sharding, and the shard index must point at a gzip
# minishard index ending at EOF that lists all 176 chunks of the 16x11x1 grid.
python3 -I - "$info" "$shard" <<'PY'
import gzip, json, struct, sys
raw = open(sys.argv[1], "rb").read()
raw = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
info = json.loads(raw)
assert info["data_type"] == "uint64" and info["type"] == "segmentation", "not a uint64 segmentation"
scale = [s for s in info["scales"] if s["key"] == "4096.0x4096.0x4224.0"]
assert len(scale) == 1 and scale[0]["size"] == [1008, 697, 42], "4096 nm scale missing or resized"
s = scale[0]
assert s["encoding"] == "compressed_segmentation", "unexpected encoding"
sh = s["sharding"]
assert sh["@type"] == "neuroglancer_uint64_sharded_v1" and sh["shard_bits"] == 0 \
    and sh["minishard_bits"] == 0 and sh["preshift_bits"] == 8, f"unexpected sharding {sh}"
data = open(sys.argv[2], "rb").read()
start, end = struct.unpack_from("<QQ", data, 0)
assert 16 + end == len(data) and start < end, f"shard index inconsistent: {start} {end} {len(data)}"
mini = gzip.decompress(data[16 + start:16 + end])
assert len(mini) % 24 == 0 and len(mini) // 24 == 176, f"unexpected minishard index ({len(mini)} bytes)"
first = data[16:18]
assert first == b"\x1f\x8b", "first chunk is not gzip data"
print(f"semantic_ok listed_chunks={len(mini) // 24} minishard_index_bytes={end - start}")
PY

total=$(( $(stat -c %s "$info") + $(stat -c %s "$shard") ))
echo "[$(date -Is)] download done dataset=$DATASET_ID files=2 bytes=$total"
