#!/usr/bin/env bash
# Download the 23 pinned NESO "System Frequency" monthly files (January and
# July 2014-2026, minus the three 2.5 mHz-lattice months 2018-01, 2018-07 and
# 2019-01; 21 CSVs + 2 single-member ZIPs, 1,695,883,829 bytes) after
# re-validating the CKAN package_show licence and resource list.
# Each file is fetched resumably into a .part file, then checked for byte size,
# MD5 == the pinned Cloudflare R2 ETag, the 'dtm,f' header (and for ZIPs the
# pinned single member, size and CRC32), and a full line scan before it is
# renamed into place.  A complete .part that fails validation is moved to
# <file>.rejected (kept as evidence, re-fetched on the next run) and the script
# exits non-zero.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="neso_gb_system_frequency_1s_mhz_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PACKAGE_URL="https://api.neso.energy/api/3/action/package_show?id=system-frequency-data"
TOOL="$RECIPE_DIR/scripts/neso_frequency.py"
UA="openzl-public-datasets-neso-frequency/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Licence and resource list (small JSON; bounded probe).
pkg="$DOWNLOAD_DIR/package_show.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-connrefused \
  --max-time 180 --max-filesize 20000000 --user-agent "$UA" \
  --output "$pkg.part" "$PACKAGE_URL"
mv "$pkg.part" "$pkg"
python3 -I "$TOOL" check-package --json "$pkg"

# 2. Monthly files.
while IFS=$'\t' read -r -u 3 month resource_id filename url size_bytes etag_md5 last_modified container _zm _zs _zc _tsf; do
  [ -n "$month" ] || continue
  final="$DOWNLOAD_DIR/$filename"
  part="$final.part"
  echo "[$(date -Is)] file month=$month resource=$resource_id url=$url bytes=$size_bytes etag=$etag_md5 container=$container last_modified='$last_modified'"

  if [ -f "$final" ]; then
    if python3 -I "$TOOL" validate-download --quick --month "$month" --file "$final"; then
      echo "cache_hit month=$month path=$final"
      continue
    fi
    echo "cached file failed validation; re-downloading month=$month"
    rm -f "$final"
  fi

  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size_bytes" ]; then
    echo "partial file larger than the pinned size; restarting month=$month"
    rm -f "$part"
  fi

  have=0
  [ -f "$part" ] && have="$(stat -c %s "$part")"
  if [ "$have" -ne "$size_bytes" ]; then
    # Liveness: one-byte range GET (HEAD is refused after the 302 to R2).
    code="$(curl --silent --show-error --location --max-time 60 --user-agent "$UA" \
      --range 0-0 --output /dev/null --write-out '%{http_code}' "$url" || true)"
    if [ "$code" != "206" ] && [ "$code" != "200" ]; then
      echo "FATAL: liveness check for $url returned HTTP $code" >&2
      exit 1
    fi
  fi

  attempt=0
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" -eq "$size_bytes" ] && break
    if [ "$have" -gt "$size_bytes" ]; then
      echo "FATAL: $part grew beyond the pinned size ($have > $size_bytes)" >&2
      rm -f "$part"
      exit 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 8 ]; then
      echo "FATAL: $url still incomplete after $((attempt - 1)) attempts ($have/$size_bytes bytes)" >&2
      exit 1
    fi
    echo "curl attempt=$attempt resume_from=$have"
    curl --fail --location --show-error --silent \
      --continue-at - --retry 10 --retry-delay 5 --retry-connrefused \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url" || sleep 10
  done

  if ! python3 -I "$TOOL" validate-download --month "$month" --file "$part"; then
    mv -f "$part" "$final.rejected"
    echo "FATAL: $filename failed payload validation; moved it to $final.rejected for inspection" >&2
    exit 1
  fi
  mv "$part" "$final"
done 3< <(tail -n +2 "$RECIPE_DIR/sources.tsv")

# Checksums of the pinned files only.
pinned_files=()
while IFS=$'\t' read -r -u 3 _month _rid filename _rest; do
  [ -n "$filename" ] && pinned_files+=("$filename")
done 3< <(tail -n +2 "$RECIPE_DIR/sources.tsv")
( cd "$DOWNLOAD_DIR" && sha256sum "${pinned_files[@]}" > SHA256SUMS && cat SHA256SUMS )
du -cb "${pinned_files[@]/#/$DOWNLOAD_DIR/}" | tail -1
echo "[$(date -Is)] download done dataset=$DATASET_ID"
