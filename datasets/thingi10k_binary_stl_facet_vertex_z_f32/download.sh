#!/usr/bin/env bash
# Fetch the pinned Thingi10K metadata CSVs and the selected binary STL files
# (sources.tsv) from the Hugging Face dataset repo at a fixed commit.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="thingi10k_binary_stl_facet_vertex_z_f32"
COMMIT="2d5d3b2f3cd3711028ad75b12788c13b25559ec6"
BASE="https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/$COMMIT"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MESH_DIR="$DOWNLOAD_DIR/raw_meshes"
META_DIR="$DOWNLOAD_DIR/metadata"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=535
EXPECTED_BYTES=353607890

mkdir -p "$MESH_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() { # url target expected_size
  local url="$1" target="$2" size="$3"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    return 0
  fi
  if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
    rm -f "$target.part"
  fi
  if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" != "$size" ]]; then
    curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --output "$target.part" "$url"
  fi
  mv "$target.part" "$target"
}

check_sha() { # file expected_sha
  local got
  got="$(sha256sum "$1" | awk '{print $1}')"
  if [[ "$got" != "$2" ]]; then
    echo "sha256 mismatch $1 expected=$2 got=$got" >&2
    rm -f "$1"
    exit 1
  fi
}

# Metadata CSVs (plain git blobs; sizes and sha256 pinned at the commit).
while read -r name size sha; do
  fetch "$BASE/metadata/$name" "$META_DIR/$name" "$size"
  [[ "$(stat -c %s "$META_DIR/$name")" == "$size" ]] || { echo "size mismatch $name" >&2; exit 1; }
  check_sha "$META_DIR/$name" "$sha"
  head -c 200 "$META_DIR/$name" | grep -q '^\(ID,Thing ID,License\|Thing ID,Date,Category\)' \
    || { echo "unexpected CSV header in $name" >&2; exit 1; }
  echo "metadata ok $name bytes=$size"
done <<'EOF'
input_summary.csv 1847537 191e0f8c1b423f0d243a8aee5e4d7bae43b710c1b42ec715adc69aa31a8154cf
contextual_data.csv 240499 0f1dd2c6aee9d17b4074468899f6e4dffff4d73aee29830802c642b8c8d7b470
EOF

count=0
bytes=0
# Tabs are mapped to \x1f before reading: tab is IFS whitespace, so bash
# would collapse an empty field (e.g. a blank author) and shift columns.
while IFS=$'\x1f' read -r file_id thing_id license author size n_facets sha; do
  [[ "$file_id" == "file_id" ]] && continue
  target="$MESH_DIR/$file_id.stl"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" && -f "$target.sha256ok" ]]; then
    :
  else
    fetch "$BASE/raw_meshes/$file_id.stl" "$target" "$size"
    actual="$(stat -c %s "$target")"
    [[ "$actual" == "$size" ]] || { echo "size mismatch $file_id expected=$size got=$actual" >&2; rm -f "$target"; exit 1; }
    check_sha "$target" "$sha"
    # Semantic check: binary STL facet count at offset 80 must match the size.
    hdr_n="$(od -An -t u4 -j 80 -N 4 --endian=little "$target" | tr -d ' ')"
    if [[ "$hdr_n" != "$n_facets" || $((84 + 50 * hdr_n)) != "$size" ]]; then
      echo "not a binary STL: $file_id header_facets=$hdr_n expected=$n_facets size=$size" >&2
      exit 1
    fi
    : > "$target.sha256ok"
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 50 == 0 )); then echo "progress files=$count bytes=$bytes"; fi
done < <(tr '\t' '\037' < "$SOURCES")

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $count != $EXPECTED_FILES" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
