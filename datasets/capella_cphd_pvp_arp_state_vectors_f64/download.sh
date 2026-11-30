#!/usr/bin/env bash
# Fetch, for each of the 30 Capella spotlight CPHD 1.0.1 collects pinned in
# sources.tsv, ONLY (a) the head bytes 0..PVP_BLOCK_BYTE_OFFSET-1 (KVL file
# header + XML metadata, ~12 KB) and (b) the PVP block byte range
# (40-82 MB each, 2,070,464,760 bytes total) via HTTP range requests against
# the anonymous AWS Open Data bucket capella-open-data. The multi-GB signal
# block (CI4 phase history) is never requested.
#
# Rejects: head sha256 != pinned; KVL version != CPHD/1.0.1; XML regime
# (MONOSTATIC, SPOTLIGHT/SP, HH, 1 channel, NumBytesPVP 280, PVP layout
# TxPos@1 TxVel@4 RcvPos@8 RcvVel@11, software 2.49.0, CI4/FX);
# PVP_BLOCK_SIZE != NumVectors*NumBytesPVP or != pinned; non-206 responses;
# PVP length != pinned; PVP sha256 != pinned (when pinned); non-finite values;
# |pos| outside 6.6-7.2e6 m or |vel| outside 7.0-7.8 km/s; non-monotonic
# TxTime; bit-identical TxPos/RcvPos.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="capella_cphd_pvp_arp_state_vectors_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
RECIPE_PY="$RECIPE_DIR/scripts/recipe.py"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

header="$(head -n1 "$SOURCES")"
expected_header=$'ordinal\tname\tsatellite\tyear\tcollection_type\tsoftware_version\tnum_vectors\tpvp_offset\tpvp_size\txml_offset\txml_size\tobject_size\tetag\tlast_modified\thead_sha256\tpvp_sha256\turl'
[[ "$header" == "$expected_header" ]] || { echo "unexpected sources.tsv header" >&2; exit 1; }

# Liveness: one-byte range GET (with -L) of the first pinned object.
first_url="$(awk -F'\t' 'NR==2 {print $17}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --output /dev/null "$first_url"
echo "liveness_ok"

SHA_LOG="$DOWNLOAD_DIR/pvp_sha256.observed.tsv"
: > "$SHA_LOG.tmp"

# Fetch byte range [start, end] of $url into $target, resumably: each attempt
# requests only the bytes still missing and appends them, and only a 206
# response whose body cannot exceed the missing length is accepted.
fetch_range() {
  local url="$1" start="$2" length="$3" target="$4"
  local part="$target.part" chunk="$target.chunk" have code attempt=0
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$length" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "cache_hit $(basename "$target") bytes=$length"
    return 0
  fi
  rm -f "$target"
  [[ -f "$part" ]] || : > "$part"
  if (( $(stat -c %s "$part") > length )); then : > "$part"; fi
  while :; do
    have=$(stat -c %s "$part")
    (( have == length )) && break
    attempt=$((attempt + 1))
    if (( attempt > 30 )); then echo "giving up on $(basename "$target")" >&2; return 1; fi
    local remaining=$((length - have))
    local from=$((start + have)) to=$((start + length - 1))
    rm -f "$chunk"
    echo "fetch $(basename "$target") range=$from-$to have=$have/$length attempt=$attempt"
    code=$(curl --location --silent --show-error --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --max-filesize $((remaining + 1)) \
      --range "$from-$to" --write-out '%{http_code}' --output "$chunk" "$url") || true
    if [[ "$code" == "206" && -f "$chunk" ]]; then
      if (( $(stat -c %s "$chunk") > remaining )); then
        echo "oversized chunk for $(basename "$target")" >&2; rm -f "$chunk"; return 1
      fi
      cat "$chunk" >> "$part"
    else
      echo "non-206 response code=$code for $(basename "$target"); retrying" >&2
      sleep 5
    fi
    rm -f "$chunk"
  done
  mv "$part" "$target"
  echo "fetched $(basename "$target") bytes=$length"
}

while IFS=$'\t' read -r ordinal name pvp_offset pvp_size url; do
  [[ "$ordinal" == "ordinal" ]] && continue
  head_f="$DOWNLOAD_DIR/$name.head"
  pvp_f="$DOWNLOAD_DIR/$name.pvp"
  echo "== [$ordinal] $name"
  fetch_range "$url" 0 "$pvp_offset" "$head_f"
  if ! python3 -I "$RECIPE_PY" check-head --sources "$SOURCES" --name "$name" --head "$head_f"; then
    rm -f "$head_f"; echo "rejected head of $name" >&2; exit 1
  fi
  fetch_range "$url" "$pvp_offset" "$pvp_size" "$pvp_f"
  if ! python3 -I "$RECIPE_PY" check-pvp --sources "$SOURCES" --name "$name" --head "$head_f" \
      --pvp "$pvp_f" --sha-out "$SHA_LOG.tmp"; then
    rm -f "$pvp_f"; echo "rejected PVP block of $name" >&2; exit 1
  fi
done < <(cut -f1,2,8,9,17 "$SOURCES")

mv "$SHA_LOG.tmp" "$SHA_LOG"
echo "observed PVP sha256 values written to $SHA_LOG"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
