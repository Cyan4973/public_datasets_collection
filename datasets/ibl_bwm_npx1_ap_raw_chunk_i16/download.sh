#!/usr/bin/env bash
# Fetch, for each of the 22 pinned IBL Neuropixels 1.0 insertions in sources.tsv:
#   * the small SpikeGLX .meta and mtscomp .ch sidecars (size + SHA-256 pinned), and
#   * exactly one byte range of the AP-band .cbin: the zlib stream of mtscomp chunk
#     n_chunks//2, bytes [chunk_offsets[k], chunk_offsets[k+1]).
# Every payload is semantically validated (sidecar gates, exact compressed length,
# exact inflated length, per-channel cumsum inside the 10-bit ADC lattice) and a
# failing payload is deleted and the run aborted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ibl_bwm_npx1_ap_raw_chunk_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/ibl_ap.py"
BUCKET="https://ibl-brain-wide-map-public.s3.amazonaws.com"
UA="openzl-public-datasets-ibl-npx1-ap-download/1.0"
EXPECTED_INSERTIONS=22
EXPECTED_BYTES=197011239

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# Liveness: one-byte range GET on the first pinned cbin.
first_key="$(awk -F'\t' 'NR==2 {print $6}' "$SOURCES")"
curl --globoff --fail --silent --show-error --location --max-time 60 \
  --range 0-0 --user-agent "$UA" --output /dev/null "$BUCKET/$first_key"
echo "liveness ok key=$first_key"

fetch_small() {  # url target size sha256
  local url="$1" target="$2" size="$3" sha="$4"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]] \
    && [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]]; then
    echo "cache_hit bytes=$size file=${target#"$DATA_ROOT"/}"
    return 0
  fi
  curl --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
    --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  [[ "$(stat -c %s "$target.part")" = "$size" ]] || {
    echo "size mismatch $url expected=$size actual=$(stat -c %s "$target.part")" >&2
    rm -f "$target.part"; exit 1; }
  [[ "$(sha256sum "$target.part" | awk '{print $1}')" = "$sha" ]] || {
    echo "SHA-256 mismatch $url" >&2; rm -f "$target.part"; exit 1; }
  mv "$target.part" "$target"
  echo "fetched bytes=$size file=${target#"$DATA_ROOT"/}"
}

: > "$DOWNLOAD_DIR/chunk_sha256.tsv.part"
count=0
total=0
idx=0
while IFS=$'\t' read -r lab subject date number probe cbin_key cbin_size ch_key ch_size ch_sha256 \
    meta_key meta_size meta_sha256 sha1_compressed n_chunks chunk_index byte_start byte_end \
    sample_start sample_end probe_pn probe_sn; do
  [[ "$lab" != "lab" ]] || continue
  stem="${lab}__${subject}__${date}__${number}__${probe}"
  dir="$DOWNLOAD_DIR/$stem"
  mkdir -p "$dir"
  echo "insertion $idx $stem chunk=$chunk_index/$n_chunks range=[$byte_start,$byte_end)"
  fetch_small "$BUCKET/$meta_key" "$dir/ap.meta" "$meta_size" "$meta_sha256"
  fetch_small "$BUCKET/$ch_key" "$dir/ap.ch" "$ch_size" "$ch_sha256"

  chunk="$dir/$(printf 'ap.chunk%05d.zlib' "$chunk_index")"
  want=$((byte_end - byte_start))
  if [[ -s "$chunk" && "$(stat -c %s "$chunk")" = "$want" ]] \
    && python3 -I "$TOOL" validate-download --sources "$SOURCES" \
         --download-dir "$DOWNLOAD_DIR" --index "$idx" > "$dir/validate.txt" 2>&1; then
    echo "cache_hit bytes=$want file=${chunk#"$DATA_ROOT"/}"
  else
    rm -f "$chunk"
    ok=0
    for attempt in 1 2 3 4 5; do
      if curl --globoff --fail --silent --show-error --location \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 \
          --range "${byte_start}-$((byte_end - 1))" \
          --user-agent "$UA" --output "$chunk.part" "$BUCKET/$cbin_key" \
        && [[ "$(stat -c %s "$chunk.part")" = "$want" ]]; then
        ok=1; break
      fi
      echo "range attempt $attempt failed for $stem (size=$(stat -c %s "$chunk.part" 2>/dev/null || echo 0))"
      rm -f "$chunk.part"; sleep 5
    done
    [[ "$ok" = 1 ]] || { echo "could not fetch chunk range for $stem" >&2; exit 1; }
    mv "$chunk.part" "$chunk"
    if ! python3 -I "$TOOL" validate-download --sources "$SOURCES" \
        --download-dir "$DOWNLOAD_DIR" --index "$idx" > "$dir/validate.txt" 2>&1; then
      cat "$dir/validate.txt" >&2
      echo "semantic validation failed for $stem; deleting payload" >&2
      rm -f "$chunk"; exit 1
    fi
    echo "fetched bytes=$want file=${chunk#"$DATA_ROOT"/}"
  fi
  cat "$dir/validate.txt"
  printf '%s\t%s\t%s\n' "$stem" "$chunk_index" "$(sha256sum "$chunk" | awk '{print $1}')" \
    >> "$DOWNLOAD_DIR/chunk_sha256.tsv.part"
  count=$((count + 1))
  total=$((total + want + ch_size + meta_size))
  idx=$((idx + 1))
done < "$SOURCES"
mv "$DOWNLOAD_DIR/chunk_sha256.tsv.part" "$DOWNLOAD_DIR/chunk_sha256.tsv"

[[ "$count" = "$EXPECTED_INSERTIONS" ]] || { echo "unexpected insertion count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID insertions=$count bytes=$total"
