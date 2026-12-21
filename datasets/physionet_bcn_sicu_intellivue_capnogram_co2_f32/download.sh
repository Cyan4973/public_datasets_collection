#!/usr/bin/env bash
# Fetch the pinned PhysioNet barcelona-sicu-signals 1.0.0 provenance files and
# the 65 pinned CO2-bearing .vital recordings listed in sources.tsv.
# Resumable: complete files that match their pinned size and SHA256 are kept,
# partial .part files are resumed with curl -C -. Re-run after a failure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_bcn_sicu_intellivue_capnogram_co2_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
VITAL_DIR="$DOWNLOAD_DIR/vitals"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://physionet.org/files/barcelona-sicu-signals/1.0.0"
UA="openzl-public-datasets-bcn-sicu-co2-download/1.0"
PARALLEL="${BCN_SICU_PARALLEL:-3}"

SOURCES_SHA256="ed3412004ce139dbe528fa2bb37a74698dc1bd263db5c14273fba32ab554ef55"
SHA256SUMS_SIZE=396308
SHA256SUMS_SHA256="c1d517320128720779dcb6e4c1498896c5c22530c93f7dfe72a38f2ddc320af4"
EXPECTED_FILES=65
EXPECTED_BYTES=1192132246

mkdir -p "$VITAL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL files=$EXPECTED_FILES bytes=$EXPECTED_BYTES"

actual="$(sha256sum "$RECIPE_DIR/sources.tsv" | awk '{print $1}')"
[[ "$actual" = "$SOURCES_SHA256" ]] || { echo "sources.tsv changed: sha256=$actual" >&2; exit 1; }

# Liveness: one-byte range GET.
curl -fsSL --retry 5 --retry-delay 5 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE/vitals/vitals_00001.vital" \
  || { echo "PhysioNet not reachable" >&2; exit 1; }

small_get() {  # url target
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Checksum list (pinned) and provenance files (checked against it).
SUMS="$DOWNLOAD_DIR/SHA256SUMS.txt"
if ! [[ -s "$SUMS" && "$(sha256sum "$SUMS" | awk '{print $1}')" = "$SHA256SUMS_SHA256" ]]; then
  small_get "$BASE/SHA256SUMS.txt" "$SUMS"
fi
[[ "$(stat -c %s "$SUMS")" = "$SHA256SUMS_SIZE" ]] || { echo "SHA256SUMS.txt size mismatch" >&2; rm -f "$SUMS"; exit 1; }
actual="$(sha256sum "$SUMS" | awk '{print $1}')"
[[ "$actual" = "$SHA256SUMS_SHA256" ]] || { echo "SHA256SUMS.txt sha256 mismatch: $actual" >&2; rm -f "$SUMS"; exit 1; }
for f in LICENSE.txt README.md metadata.json; do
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

# The pinned per-file sha256 in sources.tsv must agree with the publisher's list.
tail -n +2 "$RECIPE_DIR/sources.tsv" | while IFS=$'\t' read -r fn size sha tid _rest; do
  want="$(awk -v f="vitals/$fn" '$2 == f {print $1}' "$SUMS")"
  [[ "$want" = "$sha" ]] || { echo "sources.tsv sha256 for $fn disagrees with SHA256SUMS.txt" >&2; exit 1; }
done

# 2. Recordings.
FAIL_LIST="$LOG_DIR/download.failures.$RUN_TS.txt"
: > "$FAIL_LIST"
export VITAL_DIR BASE UA FAIL_LIST RECIPE_DIR
fetch_one() {
  local fn="$1" size="$2" sha="$3" tid="$4"
  local target="$VITAL_DIR/$fn" part="$VITAL_DIR/$fn.part"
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
          --user-agent "$UA" --output "$part" "$BASE/vitals/$fn"; then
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
      echo "sha256 mismatch $fn attempt=$attempt head=$(head -c 40 "$part" | tr -c '[:print:]' '.')" >&2
      rm -f "$part"; continue
    fi
    # Semantic check: gzip VITA stream whose header lists the pinned CO2
    # waveform track (rectype 1, float32, 62.5 Hz) and AWAY_CO2_ET.
    if ! python3 -I "$RECIPE_DIR/scripts/vital_co2.py" head-check --file "$part" --tid "$tid"; then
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

tail -n +2 "$RECIPE_DIR/sources.tsv" | cut -f1-4 | tr '\t' ' ' \
  | xargs -P "$PARALLEL" -n 4 bash -c 'fetch_one "$@"' _

if [[ -s "$FAIL_LIST" ]]; then
  echo "failed files: $(wc -l < "$FAIL_LIST") of $EXPECTED_FILES (see $FAIL_LIST); re-run to resume" >&2
  exit 1
fi

# 3. Whole-set validation and per-file ledger.
python3 -I "$RECIPE_DIR/scripts/vital_co2.py" check-downloads \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$VITAL_DIR" \
  --ledger "$DOWNLOAD_DIR/download_ledger.tsv" \
  --expected-files "$EXPECTED_FILES" \
  --expected-bytes "$EXPECTED_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$EXPECTED_FILES bytes=$EXPECTED_BYTES"
