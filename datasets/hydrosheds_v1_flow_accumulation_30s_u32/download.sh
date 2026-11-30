#!/usr/bin/env bash
# Download the six pinned HydroSHEDS v1 30 arc-second flow-accumulation (ACC)
# zips (af, as, au, eu, na, sa) from data.hydrosheds.org (Backblaze B2).
# Each zip is fetched with resumable curl into a .part file, then checked for
# exact size, the Backblaze SHA-1 (x-bz-content-sha1), and its contents
# (scripts/hydroacc.py check-zip: exactly the GeoTIFF + TechDoc PDF, both
# stored, pinned member sizes and CRC32s, pinned GeoTIFF layout, and a decode
# of the largest tile to plausible ACC values) before it is renamed into place.
# SHA-256 of every accepted zip is recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_v1_flow_accumulation_30s_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CHECKER="$RECIPE_DIR/scripts/hydroacc.py"
BASE_URL="https://data.hydrosheds.org/file/hydrosheds-v1-acc"
UA="openzl-public-datasets-hydrosheds-acc-download/1.0"
EXPECTED_BYTES=146276359

# region  size_bytes  backblaze_sha1
PINS="af 32036819 b37aab7b766352bc9ca739b7a066eb73af5ab0aa
as 26953393 44db2fb8a10a2961f7053d991fd9ec80ab511686
au 14876849 3fa7cb06a15f1f3c971421b0417c883d347c5d17
eu 29417889 71a2535bfd380e0f22a05023ffc45adbed7bfe00
na 23043980 b40060e3fc6a34d07947e14e64cf6a302c68094e
sa 19947429 e02a0ac759a5697e8cfaf52e9b32678e3317d2bb"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned object.
code="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' \
  "$BASE_URL/hyd_af_acc_30s.zip")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # path region size sha1 -> 0 if the local file matches the pin
  local path="$1" region="$2" size="$3" sha1="$4"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" = "$size" ]] || { echo "size mismatch region=$region got=$(stat -c %s "$path") want=$size" >&2; return 1; }
  [[ "$(sha1sum "$path" | awk '{print $1}')" = "$sha1" ]] || { echo "sha1 mismatch region=$region" >&2; return 1; }
  python3 -I "$CHECKER" check-zip "$path" "$region" || { echo "zip/GeoTIFF content check failed region=$region" >&2; return 1; }
  return 0
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'region\tfilename\tsize_bytes\tsha1\tsha256\turl\n' > "$plan.tmp"
total=0
while read -r region size sha1; do
  [[ -n "$region" ]] || continue
  fname="hyd_${region}_acc_30s.zip"
  url="$BASE_URL/$fname"
  target="$DOWNLOAD_DIR/$fname"
  if validate "$target" "$region" "$size" "$sha1" >/dev/null 2>&1; then
    echo "region=$region already present and valid"
  else
    rm -f "$target"
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size )); then
        curl --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 40000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed region=$region attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$part" "$region" "$size" "$sha1"; then
        mv "$part" "$target"
        ok=1
        break
      fi
      echo "invalid payload region=$region attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on region=$region" >&2; exit 1; }
    echo "region=$region fetched bytes=$size"
  fi
  sha256="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$region" "$fname" "$size" "$sha1" "$sha256" "$url" >> "$plan.tmp"
  total=$((total + size))
done <<< "$PINS"

[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -maxdepth 1 -type f ! -name 'hyd_*_acc_30s.zip' ! -name 'download_plan.tsv*' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
cat "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=6 bytes=$total"
