#!/usr/bin/env bash
# Fetch the pinned ExoMol resources for exomol_trans_einstein_a_f32:
#   1. the 46 selected datasets' .def.json files (size and SHA-256 pinned in
#      sources.tsv): transition count, dataset version, DOI
#   2. the single .trans.bz2 transition file of the 45 datasets whose ExoMol
#      page lists exactly one (exact Content-Length pinned; SHA-256 checked when
#      pinned). LaO BDL (page lists two files) is not downloaded.
# Big files use resumable curl (-C -, stall-based speed limit, no --max-time).
# Every .trans.bz2 is then decoded in full: it must be a complete bzip2 stream
# whose first record is an ExoMol transition record (two integer IDs, A,
# optional wavenumber). Realized SHA-256 and record counts are written to
# downloads/<id>/realized_sha256.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="exomol_trans_einstein_a_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/exomol_trans.py"
EXPECTED_TRANS_FILES=45
EXPECTED_TRANS_BYTES=467850926
UA="openzl-public-datasets-exomol-trans/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/defjson" "$DOWNLOAD_DIR/trans" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

sha_ok() {  # sha_ok <file> <expected-sha256>
  [ -s "$1" ] && [ -n "$2" ] && [ "$(sha256sum "$1" | awk '{print $1}')" = "$2" ]
}

fetch_small() {  # fetch_small <url> <output>
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 2 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

fetch_big() {  # fetch_big <url> <output> <expected-bytes>
  local url="$1" out="$2" size="$3" part="$2.part" attempt have
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit bytes=$size file=$(basename "$out")"
    return 0
  fi
  rm -f "$out"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  for attempt in 1 2 3 4 5; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" = "$size" ] && break
    echo "fetch attempt=$attempt resume_from=$have bytes=$size file=$(basename "$out")"
    if curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url"; then
      :
    else
      echo "curl exit=$? file=$(basename "$out"); retrying" >&2
      sleep 5
    fi
  done
  have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
  if [ "$have" != "$size" ]; then
    echo "FATAL: size mismatch file=$(basename "$out") expected=$size actual=$have" >&2
    exit 1
  fi
  mv "$part" "$out"
}

trans_count=0
trans_bytes=0
python3 -I "$HELPER" plan --recipe "$RECIPE_DIR" > "$DOWNLOAD_DIR/download_plan.tsv"
while IFS=$'\t' read -r kind url filename size_bytes sha256; do
  case "$kind" in
    defjson)
      target="$DOWNLOAD_DIR/defjson/$filename"
      if ! sha_ok "$target" "$sha256"; then
        fetch_small "$url" "$target"
        sha_ok "$target" "$sha256" || {
          echo "FATAL: $filename SHA-256 differs from the pinned value (upstream changed?)" >&2
          exit 1
        }
      fi
      ;;
    trans)
      fetch_big "$url" "$DOWNLOAD_DIR/trans/$filename" "$size_bytes"
      trans_count=$((trans_count + 1))
      trans_bytes=$((trans_bytes + size_bytes))
      ;;
    skip)
      echo "skip $filename: $sha256 (not downloaded)"
      ;;
    *)
      echo "FATAL: unknown plan kind $kind" >&2
      exit 1
      ;;
  esac
done < "$DOWNLOAD_DIR/download_plan.tsv"

if [ "$trans_count" != "$EXPECTED_TRANS_FILES" ] || [ "$trans_bytes" != "$EXPECTED_TRANS_BYTES" ]; then
  echo "FATAL: totals files=$trans_count bytes=$trans_bytes differ from pinned $EXPECTED_TRANS_FILES/$EXPECTED_TRANS_BYTES" >&2
  exit 1
fi

# Semantic validation: pinned sizes and SHA-256, .def.json identity, full
# bz2 decode, first record is a transition record.
python3 -I "$HELPER" validate --recipe "$RECIPE_DIR" --downloads "$DOWNLOAD_DIR" \
  --out "$DOWNLOAD_DIR/realized_sha256.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID trans_files=$trans_count trans_bytes=$trans_bytes"
