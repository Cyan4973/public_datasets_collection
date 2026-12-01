#!/usr/bin/env bash
# Fetch the two BAM impact-echo datasets from Harvard Dataverse (CC0 1.0):
#   doi:10.7910/DVN/UNOH2U "Radarplatte" v1.0, doi:10.7910/DVN/EH4E9G "IE Platte" v1.0
# Only data.npy, X.npy, Y.npy, index.csv and the MIRADOR .mhdr header of each
# (sources.tsv: file id, size, MD5). The per-point CSVs, data_struct.mat and
# .mir files duplicate data.npy and are not fetched. About 89.9 MB in total.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_bam_impact_echo_concrete_waveforms_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/ie_npy.py"
API="https://dataverse.harvard.edu/api"
UA="openzl-public-datasets-bam-impact-echo/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# 1. Version 1.0 metadata of both datasets: release state, CC0 1.0 license,
#    pinned file ids / names / sizes / MD5s, unrestricted.
for pair in radarplatte:UNOH2U ie_platte:EH4E9G; do
  spec="${pair%%:*}"; doi="${pair#*:}"
  mkdir -p "$DOWNLOAD_DIR/$spec"
  meta="$DOWNLOAD_DIR/$spec/dataset_version_1.0.json"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$meta.part" \
    "$API/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/$doi"
  mv "$meta.part" "$meta"
  python3 -I "$TOOL" check-meta "$meta" "$SOURCES" "$spec"
done

md5_ok() { [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$2" ] && [ "$(md5sum "$1" | cut -d' ' -f1)" = "$3" ]; }

# Liveness: one-byte range GET through the 303 redirect (HEAD on the
# presigned S3 URL returns 403).
alive() {
  local code
  code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
    --output /dev/null --write-out '%{http_code}' "$API/access/datafile/$1" || true)"
  [ "$code" = "206" ] || [ "$code" = "200" ]
}

fetched=0; cached=0
while IFS=$'\t' read -r -u 3 spec doi kind file_id filename directory size md5; do
  case "$size" in ''|*[!0-9]*) echo "FATAL: bad size field '$size' for $spec/$filename in sources.tsv" >&2; exit 1 ;; esac
  [[ "$md5" =~ ^[0-9a-f]{32}$ ]] || { echo "FATAL: bad md5 field '$md5' for $spec/$filename in sources.tsv" >&2; exit 1; }
  [[ "$file_id" =~ ^[0-9]+$ ]] || { echo "FATAL: bad file id '$file_id' for $spec/$filename in sources.tsv" >&2; exit 1; }
  out="$DOWNLOAD_DIR/$spec/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && md5_ok "$out" "$size" "$md5"; then
    python3 -I "$TOOL" check-file "$out" "$kind" "$spec" > /dev/null
    echo "cached $spec/$filename"
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  alive "$file_id" || { echo "FATAL: datafile $file_id ($spec/$filename) not reachable" >&2; exit 1; }
  echo "fetch $spec/$filename datafile=$file_id size=$size md5=$md5"
  part="$out.part"
  for attempt in 1 2 3 4; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      # Each call re-resolves the access API redirect to a fresh presigned URL.
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 4096))" \
        --user-agent "$UA" --output "$part" "$API/access/datafile/$file_id" || true
    fi
    if md5_ok "$part" "$size" "$md5"; then
      break
    fi
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -ge "$size" ]; then
      echo "WARN: $spec/$filename size/MD5 mismatch on attempt $attempt; refetching" >&2
      rm -f "$part"
    fi
    sleep 5
  done
  md5_ok "$part" "$size" "$md5" || { echo "FATAL: $spec/$filename not fetched with size $size and MD5 $md5" >&2; exit 1; }
  python3 -I "$TOOL" check-file "$part" "$kind" "$spec"
  mv "$part" "$out"
  fetched=$((fetched + 1))
done 3< <(tail -n +2 "$SOURCES")

expected_rows="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$((fetched + cached))" != "$expected_rows" ]; then
  echo "FATAL: handled $((fetched + cached)) of $expected_rows pinned files" >&2; exit 1
fi
total="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "download_summary fetched=$fetched cached=$cached bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
