#!/usr/bin/env bash
# Download the pinned EPN weekly combined troposphere files
# (EUR0OPSFIN_<YYYYDDD>0000_07D_01H_TRO.TRO.gz, SINEX_TRO 2.00, one per GPS
# week, listed in sources.tsv by discover.sh) from the BKG EPN data centre over
# anonymous HTTPS, resumably, and validate them (size pin, gzip CRC, TRO 2.00
# header, full semantic parse of the TROTOT column).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="epn_euref_weekly_combined_tropo_zenith_total_delay_decimm_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TRO_DIR="$DOWNLOAD_DIR/tro"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=401
EXPECTED_BYTES=352404922
# Upstream files that are truncated (valid gzip, but no -TROP/SOLUTION and no
# %=ENDTRO): weeks 2138 and 2337. They are excluded from sources.tsv (see
# discover.sh); any copy left from an earlier run is removed so the download
# directory holds only declared resources.
EXCLUDED_FILES="EUR0OPSFIN_20203620000_07D_01H_TRO.TRO.gz EUR0OPSFIN_20242940000_07D_01H_TRO.TRO.gz"
UA="openzl-public-datasets-epn-tro/1.0"

mkdir -p "$TRO_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

first_url="$(awk -F'\t' 'NR==2{print $6}' "$SOURCES")"
live="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url" || true)"
if [ "$live" != "206" ] && [ "$live" != "200" ]; then
  echo "FATAL: liveness check failed for $first_url (HTTP $live)" >&2
  exit 1
fi
echo "liveness=ok http=$live url=$first_url"

for f in $EXCLUDED_FILES; do
  if [ -e "$TRO_DIR/$f" ] || [ -e "$TRO_DIR/$f.part" ]; then
    rm -f "$TRO_DIR/$f" "$TRO_DIR/$f.part"
    echo "removed excluded truncated upstream file $f"
  fi
done

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'gps_week\tfilename\tsize_bytes\tsha256\turl\n' > "$plan.part"
count=0
bytes=0
while IFS=$'\t' read -r week filename size_bytes last_modified etag url; do
  [ "$week" != "gps_week" ] || continue
  case "$filename" in
    EUR0OPSFIN_[0-9][0-9][0-9][0-9][0-9][0-9][0-9]0000_07D_01H_TRO.TRO.gz) ;;
    *) echo "FATAL: unexpected source file name $filename" >&2; exit 1 ;;
  esac
  case "$url" in
    "https://igs.bkg.bund.de/root_ftp/EUREF/products/$week/$filename") ;;
    *) echo "FATAL: unexpected source url $url" >&2; exit 1 ;;
  esac
  target="$TRO_DIR/$filename"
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
      echo "fetch week=$week $filename bytes=$size_bytes have=$(file_size "$part") attempt=$attempt"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url" || sleep $((attempt * 20))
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
    line1="$(gzip -dc "$part" 2>/dev/null | head -n 1 || true)"
    case "$line1" in
      "%=TRO 2.00 "*" EUR "*|" %=TRO 2.00 "*" EUR "*) ;;
      *) rm -f "$part"; echo "FATAL: $filename is not a EUR SINEX_TRO 2.00 file: ${line1:0:80}" >&2; exit 1 ;;
    esac
    n_end="$(gzip -dc "$part" 2>/dev/null | grep -c -E -- '^ ?-TROP/SOLUTION|^ ?%=ENDTRO' || true)"
    if [ "$n_end" != "2" ]; then
      rm -f "$part"
      echo "FATAL: $filename is truncated upstream (expected one -TROP/SOLUTION and one %=ENDTRO line, found $n_end markers); rerun discover.sh and exclude the week" >&2
      exit 1
    fi
    mv "$part" "$target"
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$week" "$filename" "$size_bytes" "$sha" "$url" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$SOURCES"

if [ "$count" != "$EXPECTED_FILES" ] || [ "$bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $count / $bytes" >&2
  exit 1
fi
mv "$plan.part" "$plan"

# Semantic validation: full TRO 2.00 parse of every file (TROTOT first with
# unit 1.0e+3, one-decimal tokens, 10000..30000 deci-mm, week/half-hour epochs).
python3 -I "$RECIPE_DIR/scripts/tro_build.py" check-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
