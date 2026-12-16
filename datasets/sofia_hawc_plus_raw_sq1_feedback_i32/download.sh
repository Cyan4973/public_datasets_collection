#!/usr/bin/env bash
# Download the pinned SOFIA HAWC+ Level-0 RAW FITS files listed in files.tsv from the
# anonymous NASA/IPAC Infrared Science Archive (IRSA) directory tree.
#
# Every file is fetched whole (a RAW file is one scan; the Timestream table interleaves
# all columns per row, so no byte range holds SQ1Feedback alone). Transfers are
# resumable (.part + curl -C -) and stall-bounded, never time-bounded.
# Each completed file must match its pinned size (and pinned sha256 when files.tsv
# carries one), pass the FITS structure / regime check in scripts/hawc_raw.py
# (HAWC_PLUS Level-0, OTFMAP TOTAL_INTENSITY, HAW_A, HAW_HWP_Open, no chopping,
# SMPLFREQ 203.25 Hz, Timestream.SQ1Feedback = 5248J, pinned NAXIS2), and carry no
# restrictive / proprietary notice in any primary or extension header card.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sofia_hawc_plus_raw_sq1_feedback_i32"
FILES_TSV="$RECIPE_DIR/files.tsv"
HELPER="$RECIPE_DIR/scripts/hawc_raw.py"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-sofia-hawc/1.0"
EXPECTED_FILES=10

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

n_files="$(tail -n +2 "$FILES_TSV" | grep -c .)"
if [ "$n_files" != "$EXPECTED_FILES" ]; then
  echo "FATAL: files.tsv lists $n_files files, expected $EXPECTED_FILES" >&2
  exit 1
fi

# Liveness: one-byte range GET on the first pinned URL.
first_url="$(tail -n +2 "$FILES_TSV" | head -n 1 | cut -f8)"
curl -fsSL --max-time 60 --range 0-0 --user-agent "$UA" -o /dev/null "$first_url" \
  || { echo "FATAL: IRSA liveness probe failed: $first_url" >&2; exit 1; }

SUMS="$DOWNLOAD_DIR/sha256.tsv"
CHECKS="$DOWNLOAD_DIR/header_checks.jsonl"
: > "$SUMS.new"
: > "$CHECKS.new"

while IFS=$'\t' read -r name cycle flight size frames object pinned_sha url; do
  [ -n "$name" ] || continue
  out="$DOWNLOAD_DIR/files/$name"
  case "$url" in
    https://irsa.ipac.caltech.edu/data/SOFIA/HAWC_PLUS/*/"$name") ;;
    *) echo "FATAL: unexpected URL for $name: $url" >&2; exit 1 ;;
  esac
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cached $name ($size bytes)"
  else
    rm -f "$out"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    ok=0
    for attempt in 1 2 3 4 5; do
      if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" -o "$out.part" "$url"; then
        ok=1; break
      fi
      echo "attempt $attempt failed for $name (resuming)" >&2
      sleep $((attempt * 15))
    done
    [ "$ok" = 1 ] || { echo "FATAL: could not fetch $url" >&2; exit 1; }
    got="$(stat -c %s "$out.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: $name has $got bytes, pinned $size" >&2
      rm -f "$out.part"
      exit 1
    fi
    mv "$out.part" "$out"
    echo "fetched $name ($size bytes) cycle=$cycle flight=$flight object=$object"
  fi
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$pinned_sha" != "-" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: sha256 mismatch for $name: $sha != pinned $pinned_sha" >&2
    rm -f "$out"
    exit 1
  fi
  # Structure, regime and restrictive-notice check (aborts on any failure).
  if ! python3 -I "$HELPER" check "$out" "$frames" >> "$CHECKS.new"; then
    echo "FATAL: $name failed the FITS/regime/notice check" >&2
    exit 1
  fi
  printf '%s\t%s\n' "$sha" "$name" >> "$SUMS.new"
done < <(tail -n +2 "$FILES_TSV")

mv "$SUMS.new" "$SUMS"
mv "$CHECKS.new" "$CHECKS"
echo "[$(date -Is)] files=$(wc -l < "$SUMS") bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
cat "$SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
