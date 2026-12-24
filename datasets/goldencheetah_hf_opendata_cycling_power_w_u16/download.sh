#!/usr/bin/env bash
# Range-fetch the pinned Parquet footers and column-chunk byte ranges of the
# Hugging Face dataset GoldenCheetah/opendata-test at revision
# 351f8bcbc501db27c3b9b81a91752d6da4d4a3fc (footers.tsv, sources.tsv), check
# sizes and SHA-256 (footers always; column chunks whenever sources.tsv pins
# one; '-' means not yet pinned), then decode every page of every fetched column chunk (gc_power.py
# check-download) so that truncated or corrupted payloads are rejected.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="goldencheetah_hf_opendata_cycling_power_w_u16"
REVISION="351f8bcbc501db27c3b9b81a91752d6da4d4a3fc"
BASE="https://huggingface.co/datasets/GoldenCheetah/opendata-test/resolve/$REVISION/data"
DL="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-goldencheetah-power-download/1.0"

mkdir -p "$DL/footers" "$DL/chunks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# fetch_range <url> <first byte> <length> <target> <sha256 or empty>
fetch_range() {
  local url="$1" first="$2" len="$3" target="$4" sha="$5"
  local last=$((first + len - 1))
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$len" ]]; then
    if [[ -z "$sha" || "$(sha256sum "$target" | awk '{print $1}')" == "$sha" ]]; then
      return 0
    fi
    echo "cached file fails SHA-256, refetching: $target"
  fi
  rm -f "$target" "$target.part"
  local attempt
  for attempt in 1 2 3 4 5 6; do
    if curl --fail --location --silent --show-error \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --range "$first-$last" \
        --output "$target.part" "$url"; then
      if [[ "$(stat -c %s "$target.part")" == "$len" ]]; then
        break
      fi
      echo "short or oversized range (attempt $attempt): $target got $(stat -c %s "$target.part") expected $len"
    fi
    rm -f "$target.part"
    sleep $((attempt * 10))
  done
  [[ -s "$target.part" && "$(stat -c %s "$target.part")" == "$len" ]] || { echo "failed to fetch $url [$first-$last]" >&2; exit 1; }
  if [[ -n "$sha" && "$(sha256sum "$target.part" | awk '{print $1}')" != "$sha" ]]; then
    echo "SHA-256 mismatch: $target" >&2
    mv "$target.part" "$target.bad"
    exit 1
  fi
  mv "$target.part" "$target"
}

# Footers of every part file referenced by sources.tsv.
needed="$(awk -F'\t' 'NR > 1 {print $1 "\t" $2}' "$RECIPE_DIR/sources.tsv" | sort -u)"
n_footers=0
footer_bytes=0
while IFS=$'\t' read -r subdir part file_size lfs_sha footer_len footer_sha n_rg; do
  [[ "$subdir" != "subdir" ]] || continue
  grep -qxF "$subdir"$'\t'"$part" <<<"$needed" || continue
  fetch_range "$BASE/$subdir/$part.parquet" $((file_size - footer_len)) "$footer_len" \
    "$DL/footers/${subdir}_$part.tail" "$footer_sha"
  n_footers=$((n_footers + 1))
  footer_bytes=$((footer_bytes + footer_len))
done < "$RECIPE_DIR/footers.tsv"
echo "footers ok count=$n_footers bytes=$footer_bytes"

# Column-chunk ranges.
n_chunks=0
chunk_bytes=0
while IFS=$'\t' read -r subdir part rg kind offset length num_rows sha; do
  [[ "$subdir" != "subdir" ]] || continue
  target="$DL/chunks/${subdir}_${part}_rg$(printf '%03d' "$rg")_$kind.bin"
  [[ "$sha" != "-" ]] || sha=""
  fetch_range "$BASE/$subdir/$part.parquet" "$offset" "$length" "$target" "$sha"
  n_chunks=$((n_chunks + 1))
  chunk_bytes=$((chunk_bytes + length))
  if (( n_chunks % 50 == 0 )); then echo "chunks fetched=$n_chunks bytes=$chunk_bytes"; fi
done < "$RECIPE_DIR/sources.tsv"
expected_chunks=$(( $(wc -l < "$RECIPE_DIR/sources.tsv") - 1 ))
[[ "$n_chunks" == "$expected_chunks" ]] || { echo "chunk count $n_chunks != $expected_chunks" >&2; exit 1; }
echo "chunks ok count=$n_chunks bytes=$chunk_bytes"

# Semantic check: footers parse and match pins; every page of every column
# chunk decodes (ZSTD, levels, values) to the footer's row count and sizes.
python3 -I "$RECIPE_DIR/scripts/gc_power.py" check-download "$DL" "$LOG_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID footers=$n_footers chunks=$n_chunks bytes=$((footer_bytes + chunk_bytes))"
