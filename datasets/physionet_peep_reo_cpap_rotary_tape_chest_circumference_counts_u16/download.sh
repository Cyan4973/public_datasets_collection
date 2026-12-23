#!/usr/bin/env bash
# Fetch the pinned PhysioNet respiratory-dataset 1.0.0 provenance files
# (SHA256SUMS.txt, LICENSE.txt, README.txt) and the 80 raw-count files
# PQ_rawData/Subject{1..80}_raw.csv pinned in sources.tsv. The unit-converted
# PQ_rawData/SubjectN.csv files, Processed_Dataset and EIT_rawData are NOT
# downloaded.
# Resumable: complete files matching their pinned size and SHA256 are kept,
# partial .part files are resumed with curl -C -. Re-run after a failure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_peep_reo_cpap_rotary_tape_chest_circumference_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RAW_DIR="$DOWNLOAD_DIR/PQ_rawData"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# Official PhysioNet open-data bucket; https://physionet.org/files/respiratory-dataset/1.0.0/
# 302-redirects to the same objects.
BASE="https://physionet-open.s3.amazonaws.com/respiratory-dataset/1.0.0"
UA="openzl-public-datasets-peep-chest-download/1.0"
PARALLEL="${PEEP_CHEST_PARALLEL:-4}"

SOURCES_SHA256="97fc5fc5626a24c395a3cebe5a2f24d7e99bb5c44fb5a70e1d4659859e3ff2e9"
SHA256SUMS_SIZE=31949
SHA256SUMS_SHA256="6f31eb21dad19e24d6f036aa3fe685ed7dde31f11593862abed9b935c7660319"
EXPECTED_FILES=80
EXPECTED_BYTES=371669843

mkdir -p "$RAW_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL files=$EXPECTED_FILES bytes=$EXPECTED_BYTES"

actual="$(sha256sum "$RECIPE_DIR/sources.tsv" | awk '{print $1}')"
[[ "$actual" = "$SOURCES_SHA256" ]] || { echo "sources.tsv changed: sha256=$actual" >&2; exit 1; }

# Liveness: one-byte range GET.
curl -fsSL --retry 5 --retry-delay 5 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE/LICENSE.txt" \
  || { echo "PhysioNet open bucket not reachable" >&2; exit 1; }

small_get() {  # url target
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Checksum list (pinned), then LICENSE.txt and README.txt checked against it.
SUMS="$DOWNLOAD_DIR/SHA256SUMS.txt"
if ! [[ -s "$SUMS" && "$(sha256sum "$SUMS" | awk '{print $1}')" = "$SHA256SUMS_SHA256" ]]; then
  small_get "$BASE/SHA256SUMS.txt" "$SUMS"
fi
[[ "$(stat -c %s "$SUMS")" = "$SHA256SUMS_SIZE" ]] || { echo "SHA256SUMS.txt size mismatch" >&2; rm -f "$SUMS"; exit 1; }
actual="$(sha256sum "$SUMS" | awk '{print $1}')"
[[ "$actual" = "$SHA256SUMS_SHA256" ]] || { echo "SHA256SUMS.txt sha256 mismatch: $actual" >&2; rm -f "$SUMS"; exit 1; }
for f in LICENSE.txt README.txt; do
  want="$(awk -v f="$f" '$2 == f {print $1}' "$SUMS")"
  [[ -n "$want" ]] || { echo "$f not listed in SHA256SUMS.txt" >&2; exit 1; }
  if ! [[ -s "$DOWNLOAD_DIR/$f" && "$(sha256sum "$DOWNLOAD_DIR/$f" | awk '{print $1}')" = "$want" ]]; then
    small_get "$BASE/$f" "$DOWNLOAD_DIR/$f"
  fi
  [[ "$(sha256sum "$DOWNLOAD_DIR/$f" | awk '{print $1}')" = "$want" ]] || { echo "$f sha256 mismatch" >&2; rm -f "$DOWNLOAD_DIR/$f"; exit 1; }
  echo "ok $f"
done
grep -q "Creative Commons Attribution 4.0 International Public License" "$DOWNLOAD_DIR/LICENSE.txt" \
  || { echo "LICENSE.txt is not CC BY 4.0" >&2; exit 1; }
grep -q "Chest_counts" "$DOWNLOAD_DIR/README.txt" \
  || { echo "README.txt does not document the raw Chest_counts column" >&2; exit 1; }

# Every pinned sha256 in sources.tsv must equal the publisher's SHA256SUMS.txt entry.
while IFS=$'\t' read -r subj fn size sha; do
  [[ "$subj" = "subject" ]] && continue
  want="$(awk -v f="PQ_rawData/$fn" '$2 == f {print $1}' "$SUMS")"
  [[ "$want" = "$sha" ]] || { echo "sources.tsv sha256 for $fn differs from SHA256SUMS.txt" >&2; exit 1; }
done < "$RECIPE_DIR/sources.tsv"
echo "ok sources.tsv agrees with SHA256SUMS.txt"

# 2. Raw-count CSV files.
FAIL_LIST="$LOG_DIR/download.failures.$RUN_TS.txt"
: > "$FAIL_LIST"
export RAW_DIR BASE UA FAIL_LIST RECIPE_DIR
fetch_one() {
  local fn="$1" size="$2" sha="$3"
  local target="$RAW_DIR/$fn" part="$RAW_DIR/$fn.part"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" && "$(sha256sum "$target" | cut -c1-64)" = "$sha" ]]; then
    echo "cache_hit $fn"
    return 0
  fi
  rm -f "$target"
  local attempt have
  for attempt in 1 2 3 4 5; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > size )); then rm -f "$part"; have=0; fi
    if (( have < size )); then
      if ! curl --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" --output "$part" "$BASE/PQ_rawData/$fn"; then
        echo "curl failed $fn attempt=$attempt bytes=$( [[ -f "$part" ]] && stat -c %s "$part" || echo 0)" >&2
        sleep $((attempt * 10))
        continue
      fi
    fi
    if [[ "$(stat -c %s "$part")" != "$size" ]]; then
      echo "size mismatch $fn attempt=$attempt got=$(stat -c %s "$part") want=$size" >&2
      rm -f "$part"; continue
    fi
    if [[ "$(sha256sum "$part" | cut -c1-64)" != "$sha" ]]; then
      echo "sha256 mismatch $fn attempt=$attempt head=$(head -c 60 "$part" | tr -c '[:print:]' '.')" >&2
      rm -f "$part"; continue
    fi
    # Semantic check: exact raw-count header and an integer chest count in range.
    if ! python3 -I "$RECIPE_DIR/scripts/peep_chest.py" header-check --file "$part" --name "$fn"; then
      rm -f "$part"; echo "$fn semantic" >> "$FAIL_LIST"; return 0
    fi
    mv "$part" "$target"
    echo "fetched $fn bytes=$size"
    return 0
  done
  echo "$fn" >> "$FAIL_LIST"
  return 0
}
export -f fetch_one

tail -n +2 "$RECIPE_DIR/sources.tsv" | cut -f2-4 | tr '\t' ' ' \
  | xargs -P "$PARALLEL" -n 3 bash -c 'fetch_one "$@"' _

if [[ -s "$FAIL_LIST" ]]; then
  echo "failed files: $(wc -l < "$FAIL_LIST") of $EXPECTED_FILES (see $FAIL_LIST); re-run to resume" >&2
  exit 1
fi

# 3. Whole-set validation and per-file ledger.
python3 -I "$RECIPE_DIR/scripts/peep_chest.py" check-downloads \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$RAW_DIR" \
  --ledger "$DOWNLOAD_DIR/download_ledger.tsv" \
  --expected-files "$EXPECTED_FILES" \
  --expected-bytes "$EXPECTED_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$EXPECTED_FILES bytes=$EXPECTED_BYTES"
