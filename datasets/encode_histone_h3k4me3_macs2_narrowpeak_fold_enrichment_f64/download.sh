#!/usr/bin/env bash
# Download 522 pinned ENCODE4 H3K4me3 Histone ChIP-seq MACS2 pseudoreplicated
# narrowPeak files (GRCh38, preferred_default, one per experiment) from the
# public ENCODE S3 bucket.  75 KB - 2.0 MB each, 435,831,658 bytes in total.
# Every file must match its pinned ENCODE file_size and md5sum AND parse
# completely (10 tab-separated columns per row, valid interval, column 7 a
# non-negative decimal with exactly 5 fraction digits, >= 1,000 peaks and
# >= 100 distinct values) before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/narrowpeak.py"
EXPECTED_FILES=522
EXPECTED_BYTES=435831658
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# ---------------------------------------------------------------- license --
POLICY="$DOWNLOAD_DIR/citing-encode.json"
curl --globoff -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -A "$UA" -H 'Accept: application/json' -o "$POLICY.part" \
  'https://www.encodeproject.org/help/citing-encode/?format=json'
mv "$POLICY.part" "$POLICY"
grep -q 'External data users may freely download, analyze and publish results based on any ENCODE data without restrictions' "$POLICY" || {
  echo "FATAL: ENCODE data-use policy sentence not found in $POLICY" >&2
  exit 1
}
echo "license ok: ENCODE Data Use Policy for External Users sentence present"

# ------------------------------------------------------------------ files --
n_files=0
total_bytes=0
while IFS=$'\t' read -r acc exp term cls brep analysis size md5 url; do
  [[ "$acc" != "accession" ]] || continue
  [[ "$acc" =~ ^ENCFF[0-9A-Z]{6}$ ]] || { echo "FATAL: bad accession $acc" >&2; exit 1; }
  [[ "$exp" =~ ^ENCSR[0-9A-Z]{6}$ ]] || { echo "FATAL: bad experiment $exp" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$md5" =~ ^[0-9a-f]{32}$ ]] || { echo "FATAL: bad size/md5 for $acc" >&2; exit 1; }
  [[ "$url" == https://encode-public.s3.amazonaws.com/*/"$acc".bed.gz ]] || { echo "FATAL: bad url $url" >&2; exit 1; }
  out="$DOWNLOAD_DIR/files/$acc.bed.gz"
  if [[ -f "$out" ]]; then
    if python3 -I "$PARSER" check "$out" "$size" "$md5" >/dev/null; then
      echo "cache_hit $acc experiment=$exp bytes=$size"
      n_files=$((n_files + 1)); total_bytes=$((total_bytes + size))
      continue
    fi
    echo "cached $acc is invalid; re-downloading" >&2
    rm -f "$out"
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    have=0
    [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
    if (( have > size )); then rm -f "$out.part"; have=0; fi
    if (( have < size )); then
      curl --globoff -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        -A "$UA" -o "$out.part" "$url" || { echo "curl failed attempt=$attempt $acc" >&2; sleep $((attempt * 10)); continue; }
    fi
    have="$(stat -c %s "$out.part")"
    if [[ "$have" != "$size" ]]; then
      echo "size mismatch attempt=$attempt $acc have=$have want=$size" >&2
      (( have < size )) || rm -f "$out.part"
      sleep $((attempt * 5)); continue
    fi
    if python3 -I "$PARSER" check "$out.part" "$size" "$md5"; then
      mv "$out.part" "$out"; ok=1; break
    fi
    echo "invalid payload attempt=$attempt $acc; discarding" >&2
    rm -f "$out.part"
    sleep $((attempt * 5))
  done
  (( ok == 1 )) || { echo "FATAL: could not fetch a valid $acc from $url" >&2; exit 1; }
  echo "fetched $acc experiment=$exp biosample='$term' reps=$brep bytes=$size"
  n_files=$((n_files + 1)); total_bytes=$((total_bytes + size))
  sleep 0.15
done < "$RECIPE_DIR/sources.tsv"

[[ "$n_files" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $n_files" >&2; exit 1; }
[[ "$total_bytes" == "$EXPECTED_BYTES" ]] || { echo "FATAL: expected $EXPECTED_BYTES bytes, got $total_bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_files bytes=$total_bytes"
