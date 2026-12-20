#!/usr/bin/env bash
# Fetch bounded byte ranges of the single AirfRANS ZIP64 archive
# (https://data.isir.upmc.fr/extrality/NeurIPS_2022/Dataset.zip, 10,029,067,577
# bytes, ETag "62f519b5-255c76d39"):
#   1. the central directory + zip64/classic end records (709,678 B), the
#      manifest.json member (42,848 B) and the ODbL license page; the 400-member
#      selection is re-derived from them and must equal selection.tsv;
#   2. for each of the 400 selected <sim>_internal.vtu members, a compressed
#      prefix starting at its local file header (initially 5% of the
#      uncompressed size + 64 KiB, ~0.81 MB), extended by 512 KiB chunks until
#      the deflate stream inflates past the closing </DataArray> of the first
#      PointData array `nut`. A truncated nut array is never accepted.
# Every response must be HTTP 206 with the exact Content-Range over the pinned
# archive size and the pinned ETag; every prefix is decoded and its local
# header (name, CRC32, sizes), VTK structure and nut values validated.
# Resume: completed chunks are appended only after validation, so a rerun
# continues each member from its current prefix length.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="airfrans_openfoam_sst_eddy_viscosity_nut_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
URL="https://data.isir.upmc.fr/extrality/NeurIPS_2022/Dataset.zip"
LICENSE_URL="https://airfrans.readthedocs.io/en/latest/notes/introduction.html"
SELECTION="$RECIPE_DIR/selection.tsv"
HELPER="$RECIPE_DIR/scripts/airfrans_nut.py"
CHUNK=524288
UA="openzl-public-datasets-airfrans/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/prefix"
fi
rm -f "$DOWNLOAD_DIR/DOWNLOAD_OK"
mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/prefix"

python3 -I "$HELPER" selftest

# Range GET into <out>.part with a header dump; stall-bounded, no hard max-time.
range_get() {  # start end out
  local start="$1" end="$2" out="$3" want=$(($2 - $1 + 1)) attempt
  for attempt in 1 2 3 4 5 6; do
    rm -f "$out.part" "$out.http"
    if curl --fail --silent --show-error --location --proto-redir =https \
        --retry 10 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --max-filesize $((want + 4096)) \
        --range "$start-$end" --user-agent "$UA" \
        --dump-header "$out.http" --output "$out.part" "$URL" < /dev/null; then
      if [ "$(wc -c < "$out.part" | tr -d ' ')" = "$want" ]; then
        return 0
      fi
      echo "WARN: range $start-$end returned $(wc -c < "$out.part" | tr -d ' ') bytes (want $want); attempt $attempt" >&2
    else
      echo "WARN: curl failed for range $start-$end; attempt $attempt" >&2
    fi
    sleep 120
  done
  echo "FATAL: could not fetch range $start-$end" >&2
  return 1
}

# 1. Archive metadata and license; re-derive and compare the selection.
M="$DOWNLOAD_DIR/meta"
range_get 10028357899 10029067576 "$M/tail.bin"
mv "$M/tail.bin.part" "$M/tail.bin"
range_get 7116041142 7116083989 "$M/manifest_window.bin"
mv "$M/manifest_window.bin.part" "$M/manifest_window.bin"
rm -f "$M/license_page.html.part"
curl --fail --silent --show-error --location --retry 6 --retry-all-errors --connect-timeout 30 \
  --max-time 120 --max-filesize 2000000 --user-agent "$UA" -o "$M/license_page.html.part" "$LICENSE_URL"
mv "$M/license_page.html.part" "$M/license_page.html"
python3 -I "$HELPER" check-meta --tail "$M/tail.bin" --manifest-window "$M/manifest_window.bin" \
  --selection "$SELECTION" --license-page "$M/license_page.html"

# 2. Per-member compressed prefixes, grown until nut is complete.
python3 -I "$HELPER" plan --selection "$SELECTION" > "$M/plan.txt"
count=0
while read -r seq member_off init_end hard_end; do
  prefix="$DOWNLOAD_DIR/prefix/$(printf '%03d' "$seq").bin"
  if [ -f "$prefix.ok" ] && [ -s "$prefix" ]; then
    count=$((count + 1)); continue
  fi
  while true; do
    have=0
    [ -f "$prefix" ] && have="$(wc -c < "$prefix" | tr -d ' ')"
    if [ "$have" -gt 0 ]; then
      rc=0
      python3 -I "$HELPER" check-prefix --selection "$SELECTION" --seq "$seq" --prefix "$prefix" || rc=$?
      if [ "$rc" = 0 ]; then
        date -Is > "$prefix.ok"; break
      elif [ "$rc" != 3 ]; then
        echo "FATAL: prefix check failed for seq $seq" >&2; exit 1
      fi
      start=$((member_off + have)); end=$((start + CHUNK - 1))
    else
      start="$member_off"; end="$init_end"
    fi
    [ "$end" -gt "$hard_end" ] && end="$hard_end"
    if [ "$start" -gt "$end" ]; then
      echo "FATAL: seq $seq exhausted its member without completing nut" >&2; exit 1
    fi
    chunk="$DOWNLOAD_DIR/prefix/$(printf '%03d' "$seq").chunk"
    range_get "$start" "$end" "$chunk"
    python3 -I "$HELPER" append-chunk --http "$chunk.http" --part "$chunk.part" --prefix "$prefix" \
      --start "$start" --end "$end" --member-offset "$member_off"
    mv "$chunk.http" "$prefix.$start.http"
  done
  count=$((count + 1))
  if [ $((count % 25)) = 0 ]; then echo "[$(date -Is)] $count members complete"; fi
done < "$M/plan.txt"

# 3. Re-validate every prefix.
python3 -I "$HELPER" check-download --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"

date -Is > "$DOWNLOAD_DIR/DOWNLOAD_OK"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
