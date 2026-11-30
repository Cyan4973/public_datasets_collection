#!/usr/bin/env bash
# Download the pinned BKG/IGS merged Galileo navigation files
# BRDC00WRD_R_2024DDD0000_01D_EN.rnx.gz (363 of 366 days of 2024; BKG did not
# publish doy 083, 089, 090) over anonymous HTTPS, resumably, and validate them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bkg_igs_galileo_broadcast_ephemeris_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
NAV_DIR="$DOWNLOAD_DIR/nav"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=363
EXPECTED_BYTES=153445219
UA="openzl-public-datasets-igs-brdc/1.0"

mkdir -p "$NAV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

first_url="$(awk -F'\t' 'NR==2{print $7}' "$SOURCES")"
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
while IFS=$'\037' read -r doy filename size_bytes last_modified etag pinned_sha url; do
  [ "$doy" != "doy" ] || continue
  case "$filename" in
    BRDC00WRD_R_2024"$doy"0000_01D_EN.rnx.gz) ;;
    *) echo "FATAL: unexpected source file name $filename" >&2; exit 1 ;;
  esac
  case "$url" in
    https://igs.bkg.bund.de/root_ftp/IGS/BRDC/2024/"$doy"/"$filename") ;;
    *) echo "FATAL: unexpected source url $url" >&2; exit 1 ;;
  esac
  target="$NAV_DIR/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$target" "$target.part"
  fi
  if [ -s "$target" ] && [ "$(file_size "$target")" = "$size_bytes" ]; then
    echo "cache_hit doy=$doy bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [ "$(file_size "$part")" -gt "$size_bytes" ]; then
      rm -f "$part"
    fi
    attempt=0
    while [ "$(file_size "$part")" -lt "$size_bytes" ]; do
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 5 ]; then
        echo "FATAL: could not complete $filename after 5 resumable attempts" >&2
        exit 1
      fi
      echo "fetch doy=$doy bytes=$size_bytes have=$(file_size "$part") attempt=$attempt"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url" || sleep 10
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
    # First header line must declare a RINEX 3 navigation file for Galileo (E).
    head_line="$(gzip -dc "$part" 2>/dev/null | head -n 1 || true)"
    case "$head_line" in
      "     3.0"?"           N: GNSS NAV DATA    E: Galileo"*"RINEX VERSION / TYPE") ;;
      *) rm -f "$part"; echo "FATAL: $filename is not a RINEX 3 Galileo NAV file: $head_line" >&2; exit 1 ;;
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

# Semantic validation: full RINEX parse of every file (header, 8-line records,
# D19.12 fields, data-sources word, at least one I/NAV record per day).
python3 "$RECIPE_DIR/scripts/galnav.py" check-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
