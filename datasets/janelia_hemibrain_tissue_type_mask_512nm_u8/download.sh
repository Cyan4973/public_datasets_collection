#!/usr/bin/env bash
# Fetch the hemibrain tissue-type classification (mask_normalized_round6) scale
# metadata, its segment-properties dictionary, and the single 512 nm shard from
# the public FlyEM Neuroglancer bucket; pin size + checksum of each.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="janelia_hemibrain_tissue_type_mask_512nm_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://storage.googleapis.com/neuroglancer-janelia-flyem-hemibrain/mask_normalized_round6"
UA="openzl-public-datasets-hemibrain-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# name|url|decoded size|algo|digest
# The two JSON files are stored gzip-encoded in GCS (Content-Encoding: gzip);
# they are fetched with --compressed so the local copy is always the decoded
# JSON, pinned by SHA-256. The shard is stored raw and pinned by the GCS MD5
# (x-goog-hash md5=d4C/XPAy5eA+EsDAlSnz2w==).
RESOURCES=(
  "info|$BASE/info|6436|sha256|78207caddcdc42e4dc89539e23072b2cf96efea44d8684230140bcabb9f481d2"
  "segment_properties_info|$BASE/segment_properties/info|274|sha256|e29e18ce45637d7730fd1fb0cb73f4ce69d5b9d72378b3f7ac8a75fb13b993f7"
  "0.shard|$BASE/512.0x512.0x512.0/0.shard|15861560|md5|7780bf5cf032e5e03e12c0c09529f3db"
)

digest() { # algo file
  if [[ "$1" == md5 ]]; then md5sum "$2" | awk '{print $1}'; else sha256sum "$2" | awk '{print $1}'; fi
}

total=0
for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r name url size algo sum <<<"$entry"
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" && "$(digest "$algo" "$target")" == "$sum" ]]; then
    echo "cache_hit file=$name bytes=$size"
  else
    rm -f "$target"
    echo "fetch file=$name expected_bytes=$size url=$url"
    if [[ "$algo" == sha256 ]]; then
      # small gzip-stored JSON: no resume (decoded bytes differ from wire bytes)
      rm -f "$target.part"
      curl --globoff --fail --silent --show-error --location --compressed \
        --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
        --user-agent "$UA" --output "$target.part" "$url"
    elif [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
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
      [[ "$actual" -gt "$size" || "$algo" == sha256 ]] && rm -f "$target.part"
      exit 1
    fi
    got="$(digest "$algo" "$target.part")"
    if [[ "$got" != "$sum" ]]; then
      echo "$algo mismatch file=$name expected=$sum actual=$got" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  total=$((total + size))
done

# Semantic validation: info must describe the pinned uint64 compressed_segmentation
# 512 nm scale, the segment properties must be the 7-class tissue dictionary, and
# the 8-entry shard index must point at gzip minishard indices inside the file.
python3 -I - "$DOWNLOAD_DIR/info" "$DOWNLOAD_DIR/segment_properties_info" "$DOWNLOAD_DIR/0.shard" <<'PY'
import gzip, json, struct, sys
info = json.load(open(sys.argv[1]))
assert info["data_type"] == "uint64" and info["type"] == "segmentation", "not a uint64 segmentation"
scale = [s for s in info["scales"] if s["key"] == "512.0x512.0x512.0"]
assert len(scale) == 1 and scale[0]["size"] == [538, 621, 647], "512 nm scale missing or resized"
sh = scale[0]["sharding"]
assert scale[0]["encoding"] == "compressed_segmentation", "unexpected encoding"
assert (sh["minishard_bits"], sh["shard_bits"], sh["preshift_bits"], sh["hash"]) == (3, 0, 9, "identity"), sh
props = json.load(open(sys.argv[2]))["inline"]
assert props["ids"] == [str(i) for i in range(1, 8)], props["ids"]
names = props["properties"][0]["values"]
assert names[-1] == "out of bounds" and names[5] == "neuropil", names
data = open(sys.argv[3], "rb").read()
tab = struct.unpack_from("<16Q", data, 0)
listed = 0
for m in range(8):
    start, end = tab[2 * m], tab[2 * m + 1]
    assert start < end <= len(data) - 128, f"minishard {m} range {start}..{end}"
    raw = gzip.decompress(data[128 + start:128 + end])
    assert len(raw) % 24 == 0, f"minishard {m} index length {len(raw)}"
    listed += len(raw) // 24
assert listed == 990, f"expected 990 listed chunks (9x10x11 grid), got {listed}"
print(f"semantic_ok listed_chunks={listed} classes={names}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID files=${#RESOURCES[@]} bytes=$total"
