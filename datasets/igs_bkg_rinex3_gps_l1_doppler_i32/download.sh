#!/usr/bin/env bash
# Download the pinned IGS daily 30-s CRINEX 3 observation files
# (*_R_2025DDD0000_01D_30S_MO.crx.gz, 2025 doy 060/150/240/330, the 656
# station-days whose GPS obs types include D1C on a 0.001 Hz Doppler lattice;
# see sources.tsv / discover.sh) from the BKG IGS Global Data Center over
# anonymous HTTPS, resumably, and validate them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="igs_bkg_rinex3_gps_l1_doppler_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
OBS_DIR="$DOWNLOAD_DIR/obs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=656
EXPECTED_BYTES=3228542500
UA="openzl-public-datasets-igs-obs/1.0"

mkdir -p "$OBS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

first_url="$(awk -F'\t' 'NR>1 && $13=="keep"{print $14; exit}' "$SOURCES")"
live="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url" || true)"
if [ "$live" != "206" ] && [ "$live" != "200" ]; then
  echo "FATAL: liveness check failed for $first_url (HTTP $live)" >&2
  exit 1
fi
echo "liveness=ok http=$live url=$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'doy\tfilename\tsize_bytes\tlast_modified\tetag\tsha256\turl\n' > "$plan.part"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

count=0
bytes=0
# Tab is IFS whitespace (empty fields would collapse), so split on the unit separator.
while IFS=$'\037' read -r doy station filename size_bytes last_modified etag pinned_sha \
    receiver rinex d1c_index prefix_n prefix_frac selection url; do
  [ "$doy" != "doy" ] || continue
  [ "$selection" = "keep" ] || continue
  case "$filename" in
    "$station"_R_2025"$doy"0000_01D_30S_MO.crx.gz) ;;
    *) echo "FATAL: unexpected source file name $filename" >&2; exit 1 ;;
  esac
  case "$url" in
    https://igs.bkg.bund.de/root_ftp/IGS/obs/2025/"$doy"/"$filename") ;;
    *) echo "FATAL: unexpected source url $url" >&2; exit 1 ;;
  esac
  target="$OBS_DIR/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$target" "$target.part"
  fi
  if [ -s "$target" ] && [ "$(file_size "$target")" = "$size_bytes" ]; then
    echo "cache_hit $filename bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [ "$(file_size "$part")" -gt "$size_bytes" ]; then
      rm -f "$part"
    fi
    attempt=0
    while [ "$(file_size "$part")" -lt "$size_bytes" ]; do
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 12 ]; then
        echo "FATAL: could not complete $filename after 12 resumable attempts" >&2
        exit 1
      fi
      echo "fetch $filename bytes=$size_bytes have=$(file_size "$part") attempt=$attempt"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url" || sleep $((attempt * 30))
    done
    actual="$(file_size "$part")"
    if [ "$actual" != "$size_bytes" ]; then
      rm -f "$part"
      echo "FATAL: size mismatch $filename expected=$size_bytes actual=$actual (upstream regenerated? rerun discover.sh)" >&2
      exit 1
    fi
    if ! gzip -t "$part" 2>/dev/null; then
      rm -f "$part"
      echo "FATAL: gzip integrity (CRC32/ISIZE) check failed for $filename" >&2
      exit 1
    fi
    # Line 1 must be the Compact RINEX 3.0 version line, line 3 a RINEX 3/4 OBS header.
    head_lines="$(gzip -dc "$part" 2>/dev/null | head -n 3 || true)"
    line1="$(printf '%s\n' "$head_lines" | sed -n 1p)"
    line3="$(printf '%s\n' "$head_lines" | sed -n 3p)"
    case "$line1" in
      "3.0                 COMPACT RINEX FORMAT"*"CRINEX VERS   / TYPE"*) ;;
      *) rm -f "$part"; echo "FATAL: $filename is not CRINEX 3.0: $line1" >&2; exit 1 ;;
    esac
    # RINEX spec: F9.2 version in cols 1-9, file type 'O' in col 21; the
    # free text after it varies by writer (e.g. "Observation File" at USN9).
    case "$line3" in
      "     "[34]".0"?"           O"*"RINEX VERSION / TYPE"*) ;;
      *) rm -f "$part"; echo "FATAL: $filename is not a RINEX 3/4 observation file: $line3" >&2; exit 1 ;;
    esac
    mv "$part" "$target"
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  if [ -n "$pinned_sha" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: sha256 mismatch $filename expected=$pinned_sha actual=$sha" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$doy" "$filename" "$size_bytes" \
    "$last_modified" "$etag" "$sha" "$url" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(tr '\t' '\037' < "$SOURCES")

if [ "$count" != "$EXPECTED_FILES" ] || [ "$bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $count / $bytes" >&2
  exit 1
fi
mv "$plan.part" "$plan"

# Semantic validation: full CRINEX/RINEX header parse of every file, GPS D1C
# declared at the index and receiver recorded in sources.tsv.
python3 -I "$RECIPE_DIR/scripts/build_d1c.py" check-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
