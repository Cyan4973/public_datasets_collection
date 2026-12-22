#!/usr/bin/env bash
# Download the 90 pinned SOFIA FIFI-LS raw red-channel (_lw) FITS files listed in files.tsv
# from the anonymous NASA/IPAC Infrared Science Archive (IRSA) directory tree.
#
# Every file is fetched whole (one raw file = one grating-position / chop-nod data chunk;
# the BINTABLE interleaves HEADER and DATA per readout row, so no byte range holds the
# science pixels alone). Transfers are resumable (.part + curl -C -) and stall-bounded,
# never time-bounded. Each completed file must match its pinned size (and pinned sha256
# when files.tsv carries one) and pass scripts/fifils_raw.py check: FITS structure,
# instrument regime (FIFI-LS RAW, RED, OBJECT, SYMMETRIC_CHOP, 2POINT, RAMPLN_R 32,
# C_CHOPLN 64, CAP_R 1330, ZBIAS_R 60), BINTABLE layout (HEADER 8I + DATA 468I,
# TDIM (26,18), no TZERO on DATA, pinned NAXIS2), the 32-readout ramp structure of the
# HEADER words, and no restrictive / proprietary notice in any header card.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_sofia_fifils_raw_red_ramp_readouts_i16"
FILES_TSV="$RECIPE_DIR/files.tsv"
HELPER="$RECIPE_DIR/scripts/fifils_raw.py"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-sofia-fifils/1.0"
EXPECTED_FILES=90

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
first_url="$(tail -n +2 "$FILES_TSV" | head -n 1 | cut -f10)"
curl -fsSL --max-time 60 --range 0-0 --user-agent "$UA" -o /dev/null "$first_url" \
  || { echo "FATAL: IRSA liveness probe failed: $first_url" >&2; exit 1; }

SUMS="$DOWNLOAD_DIR/sha256.tsv"
CHECKS="$DOWNLOAD_DIR/header_checks.jsonl"
: > "$SUMS.new"
: > "$CHECKS.new"

while IFS=$'\t' read -r local_name cycle flight_dir size n_readouts object date_obs dichroic pinned_sha url; do
  [ -n "$local_name" ] || continue
  out="$DOWNLOAD_DIR/files/$local_name"
  case "$url" in
    https://irsa.ipac.caltech.edu/data/SOFIA/FIFI-LS/"$cycle"/"$flight_dir"/raw/*_lw.fits) ;;
    *) echo "FATAL: unexpected URL for $local_name: $url" >&2; exit 1 ;;
  esac
  [ "$local_name" = "${flight_dir}__$(basename "$url")" ] \
    || { echo "FATAL: local name does not match URL: $local_name" >&2; exit 1; }
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cached $local_name ($size bytes)"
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
      echo "attempt $attempt failed for $local_name (resuming)" >&2
      sleep $((attempt * 15))
    done
    [ "$ok" = 1 ] || { echo "FATAL: could not fetch $url" >&2; exit 1; }
    got="$(stat -c %s "$out.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: $local_name has $got bytes, pinned $size" >&2
      rm -f "$out.part"
      exit 1
    fi
    mv "$out.part" "$out"
    echo "fetched $local_name ($size bytes) cycle=$cycle object=$object"
  fi
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$pinned_sha" != "-" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: sha256 mismatch for $local_name: $sha != pinned $pinned_sha" >&2
    rm -f "$out"
    exit 1
  fi
  if ! python3 -I "$HELPER" check "$out" "$n_readouts" >> "$CHECKS.new"; then
    echo "FATAL: $local_name failed the FITS/regime/ramp/notice check" >&2
    exit 1
  fi
  printf '%s\t%s\n' "$sha" "$local_name" >> "$SUMS.new"
done < <(tail -n +2 "$FILES_TSV")

mv "$SUMS.new" "$SUMS"
mv "$CHECKS.new" "$CHECKS"
echo "[$(date -Is)] files=$(wc -l < "$SUMS") bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
