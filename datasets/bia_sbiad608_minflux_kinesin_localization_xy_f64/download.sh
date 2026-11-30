#!/usr/bin/env bash
# Download the four BioImage Archive S-BIAD608 "2D tracking in living cells"
# set zips (06, 07, 08, 09) plus the study JSON (license evidence) and the 2-D
# live file list, then validate each zip's central directory, CRC-32 pins and
# npy headers against scripts/members.tsv. Big transfers are resumable.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad608_minflux_kinesin_localization_xy_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
VALIDATE="$RECIPE_DIR/scripts/validate_download.py"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/608/S-BIAD608"
UA="openzl-public-datasets-bia-minflux/1.0"

mkdir -p "$DL/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {
  local url="$1" out="$2"
  local attempt
  for attempt in 1 2 3 4 5 6; do
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 6 --retry-delay 5 --retry-all-errors --max-time 300 \
        --max-filesize 5000000 --output "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry small_get attempt=$attempt url=$url"
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

small_get "$BASE/S-BIAD608.json" "$DL/meta/S-BIAD608.json"
python3 -I "$VALIDATE" study "$DL/meta/S-BIAD608.json"
small_get "$BASE/Files/BioImages_Minflux_kinesin_file_list_2Dlive.tsv" "$DL/meta/BioImages_Minflux_kinesin_file_list_2Dlive.tsv"
python3 -I "$VALIDATE" filelist "$DL/meta/BioImages_Minflux_kinesin_file_list_2Dlive.tsv"

# name:pinned_size:pinned_sha256 (HTTP Content-Length on 2026-11-30; Last-Modified 2023-02-22;
# SHA-256 pinned from the first validated download on 2026-11-30)
ZIPS=(
  "06_FullLength.zip:125764435:863ab41a30a7416de3faf47fe5103877948ca4f9bde4c1a4611a9802c7f67ed9"
  "07_K560N_U2OS.zip:1293711355:3ac1821b0984e027a40f164fdc66dc759aa02660a65ef53340d7020b65da1e33"
  "08_K560N_neuron.zip:91107697:9c088a01e38cba995c97ddae646aeb74e2037e4092a2dfdaef165996b4e61c7c"
  "09_K560C_U2OS_8nm_steps.zip:39160622:cb8b31c5379328a2deaef07d61b0b6af74a4369a9105cd770aa7f4e8be9d87c4"
)

for entry in "${ZIPS[@]}"; do
  IFS=: read -r name size want_sha <<<"$entry"
  out="$DL/$name"
  url="$BASE/Files/Astra_upload_files/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] \
      && [ "$(sha256sum "$out" | cut -d' ' -f1)" = "$want_sha" ] \
      && python3 -I "$VALIDATE" zip "$out" "$size" "$MEMBERS"; then
    echo "cache_hit $name"
    continue
  fi
  rm -f "$out"
  part="$out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  ok=0
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" = "$size" ]; then ok=1; break; fi
    echo "fetch $name attempt=$attempt resume_from=$have of $size"
    if curl --fail --location --silent --show-error --user-agent "$UA" \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --output "$part" "$url"; then
      :
    else
      echo "curl exited $? for $name (will resume)"
    fi
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" = "$size" ]; then ok=1; break; fi
    if [ "$have" -gt "$size" ]; then rm -f "$part"; fi
    sleep $((attempt * 10))
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: $name incomplete after retries" >&2
    exit 1
  fi
  mv "$part" "$out"
  if ! python3 -I "$VALIDATE" zip "$out" "$size" "$MEMBERS"; then
    # keep nothing that failed validation; a re-run starts clean
    rm -f "$out"
    echo "FATAL: $name failed semantic validation" >&2
    exit 1
  fi
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$sha" != "$want_sha" ]; then
    rm -f "$out"
    echo "FATAL: $name sha256 $sha != pinned $want_sha" >&2
    exit 1
  fi
  printf '%s  %s\n' "$sha" "$name" > "$out.sha256"
  echo "zip_ok $name bytes=$size sha256=$sha"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
du -sb "$DL"
