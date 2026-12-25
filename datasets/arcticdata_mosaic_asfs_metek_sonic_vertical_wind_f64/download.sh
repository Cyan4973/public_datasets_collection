#!/usr/bin/env bash
# Fetch, for 48 pinned MOSAiC ASFS Level-1 'fast' station-day netCDF-4 files
# (NSF Arctic Data Center, CC0; ASFS30/40/50 packages), only the HDF5 byte
# ranges needed to resolve and decode the variable 'metek_z' (superblock, root
# group dense link storage, metek_z object header, its v1 chunk B-tree and its
# compressed chunks). Ranges are pinned in days.tsv (regenerable: discover.sh).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_mosaic_asfs_metek_sonic_vertical_wind_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DAYS="$RECIPE_DIR/days.tsv"
HELPER="$RECIPE_DIR/scripts/asfs_metek.py"
BASE="https://arcticdata.io/metacat/d1/mn/v2"
UA="openzl-public-datasets-asfs-metek/1.0"
EXPECTED_DAYS=48

mkdir -p "$DL/metadata" "$DL/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/hdf5lite.py"

# --- package metadata (license evidence) and listings -------------------------
# station  doi_suffix  eml_bytes  eml_sha256
PACKAGES="30 A20C4SM1J 785824 f936a83c99945e9782b5743ea2853e3d146814d874faa8d63813acb58882187e
40 A2CJ87M7G 427508 e4422761eb914a3bbb251ab7d3d4e718ce580606eda3e2cec97d87d6107bd2d1
50 A2445HD46 657598 65227bafd630f20fd548ac55b75fd79487e9069f11b853ce7f1191a5bd7edb97"

while read -r station suffix eml_bytes eml_sha; do
  eml="$DL/metadata/eml_doi_10.18739_$suffix.xml"
  if [ ! -s "$eml" ] || ! printf '%s  %s\n' "$eml_sha" "$eml" | sha256sum --check --status; then
    rm -f "$eml.part"
    curl -fL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --connect-timeout 60 --user-agent "$UA" -o "$eml.part" "$BASE/object/doi%3A10.18739%2F$suffix"
    mv "$eml.part" "$eml"
  fi
  [ "$(wc -c < "$eml" | tr -d ' ')" = "$eml_bytes" ] || { echo "FATAL: EML $suffix size mismatch" >&2; exit 1; }
  printf '%s  %s\n' "$eml_sha" "$eml" | sha256sum --check --status || { echo "FATAL: EML $suffix sha256 mismatch" >&2; exit 1; }
  python3 -I "$HELPER" check-eml --eml "$eml" --station "$station"

  listing="$DL/metadata/solr_listing_$suffix.json"
  curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 --user-agent "$UA" \
    -o "$listing.part" \
    "$BASE/query/solr/?q=isDocumentedBy:%22doi:10.18739/$suffix%22&fl=identifier,fileName,size,checksum,obsoletedBy&rows=2000&wt=json"
  mv "$listing.part" "$listing"
  python3 -I "$HELPER" check-listing --days "$DAYS" --listing "$listing" --station "$station"
done <<< "$PACKAGES"

# --- resumable exact byte-range fetch ----------------------------------------
# fetch_range <url> <begin> <end_exclusive> <out>
# curl cannot combine --range with --continue-at, so resume is manual: each
# attempt requests the remaining range, requires HTTP 206 with a matching
# Content-Range start, and appends whatever valid prefix arrived.
fetch_range() {
  local url="$1" begin="$2" endx="$3" out="$4"
  local nbytes=$((endx - begin))
  local part="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$nbytes" ]; then
    return 0
  fi
  rm -f "$out"
  local attempt have start end code
  for attempt in $(seq 1 20); do
    have=0
    [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
    if [ "$have" -gt "$nbytes" ]; then rm -f "$part"; have=0; fi
    [ "$have" = "$nbytes" ] && break
    start=$((begin + have))
    end=$((endx - 1))
    rm -f "$chunk" "$hdr"
    code="$(curl -sS -L --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" -r "$start-$end" -D "$hdr" -o "$chunk" -w '%{http_code}' "$url")" || true
    if [ "$code" = "206" ] && grep -qiE "^content-range: bytes $start-$end/" "$hdr"; then
      [ -s "$chunk" ] && cat "$chunk" >> "$part"
    else
      echo "attempt=$attempt range=$start-$end http=$code (no usable data)" >&2
      sleep 5
    fi
  done
  rm -f "$chunk" "$hdr"
  have=0
  [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
  if [ "$have" != "$nbytes" ]; then
    echo "FATAL: $(basename "$out") got $have of $nbytes bytes" >&2
    exit 1
  fi
  mv "$part" "$out"
}

# --- per-day metek_z ranges ----------------------------------------------------
sums="$DL/download_manifest.tsv"
printf 'file_name\trange\tsha256\tbytes\n' > "$sums.tmp"
total=0
pinned_total=0
count=0
while IFS=$'\t' read -r -u 3 station file_name object_id file_size file_sha256 sonic_height value_count n_chunks chunk_bytes chunk_index_sha256 small_chunk_share range_bytes ranges; do
  [ "$station" = "station" ] && continue
  stem="${file_name%.000000.nc}"
  url="$BASE/object/${object_id//:/%3A}"
  mkdir -p "$DL/ranges/$stem"
  IFS=';' read -r -a rlist <<< "$ranges"
  for r in "${rlist[@]}"; do
    b="${r%-*}"; e="${r#*-}"
    out="$DL/ranges/$stem/$b-$e.bin"
    fetch_range "$url" "$b" "$e" "$out"
    printf '%s\t%s\t%s\t%s\n' "$file_name" "$r" "$(sha256sum "$out" | cut -d' ' -f1)" "$((e - b))" >> "$sums.tmp"
    total=$((total + e - b))
  done
  python3 -I "$HELPER" check-file --days "$DAYS" --downloads "$DL" --file-name "$file_name"
  pinned_total=$((pinned_total + range_bytes))
  count=$((count + 1))
done 3< "$DAYS"
mv "$sums.tmp" "$sums"

[ "$count" = "$EXPECTED_DAYS" ] || { echo "FATAL: expected $EXPECTED_DAYS days, processed $count" >&2; exit 1; }
[ "$total" = "$pinned_total" ] || { echo "FATAL: range total $total != pinned $pinned_total" >&2; exit 1; }
echo "download_ok days=$count range_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
