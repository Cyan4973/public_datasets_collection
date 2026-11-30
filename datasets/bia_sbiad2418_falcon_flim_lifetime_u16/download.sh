#!/usr/bin/env bash
# Download the pinned S-BIAD2418 fast-FLIM lifetime planes (plane 1 of each
# selected ImageJ two-plane TIFF) by exact byte range, plus the study JSON,
# file list, LAS X properties XML, TIFF header and IFD tail needed to validate
# them. The photon-count plane (plane 0) is never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad2418_falcon_flim_lifetime_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
HELPERS="$RECIPE_DIR/scripts/fetch_helpers.py"
# FLIM_BASE_URL / FLIM_CHUNK_BYTES exist only for the offline self-test harness.
BASE="${FLIM_BASE_URL:-https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/418/S-BIAD2418}"
UA="openzl-public-datasets-bia-flim/1.0"
CHUNK_BYTES="${FLIM_CHUNK_BYTES:-$((16 * 1024 * 1024))}"
MAX_CHUNK_ATTEMPTS=12

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/tiff" "$DOWNLOAD_DIR/planes" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Small metadata objects: bounded transfers with retries (the EBI FTP-over-HTTPS
# front end intermittently answers 403 / empty replies / truncated bodies).
small_get() {
  local url="$1" out="$2" maxsize="$3"
  shift 3
  local attempt
  for attempt in 1 2 3 4 5 6; do
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 6 --retry-delay 5 --retry-all-errors --max-time 300 \
        --max-filesize "$maxsize" "$@" --output "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry small_get attempt=$attempt url=$url"
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

small_get "$BASE/S-BIAD2418.json" "$DOWNLOAD_DIR/meta/S-BIAD2418.json" 5000000
python3 -I "$HELPERS" study "$DOWNLOAD_DIR/meta/S-BIAD2418.json"
small_get "$BASE/Files/FLIM/file_list1.json" "$DOWNLOAD_DIR/meta/file_list1.json" 5000000
python3 -I "$HELPERS" filelist "$DOWNLOAD_DIR/meta/file_list1.json" "$SELECTION"

declare -i n_done=0 n_total=0
while IFS=$'\t' read -r -u 3 name leap stype outcome size etag width height ifd0 tail_sha xmlpath xmlsize xml_sha p1 pb plane_sha; do
  case "$name" in ''|'#'*|file_name) continue ;; esac
  n_total+=1
  stem="${name%.tif}"
  url="$BASE/Files/FLIM/raw/$name"
  echo "--- $stem (${width}x${height}, plane1 bytes $p1..$((p1 + pb - 1)))"

  # 1. LAS X properties XML (acquisition-regime evidence, pinned SHA-256).
  xf="$DOWNLOAD_DIR/meta/$(basename "$xmlpath")"
  if ! { [ -s "$xf" ] && python3 -I "$HELPERS" xml "$xf" "$xmlsize" "$xml_sha" "$width" "$height" >/dev/null 2>&1; }; then
    small_get "$BASE/Files/$xmlpath" "$xf" $((xmlsize + 1024))
  fi
  python3 -I "$HELPERS" xml "$xf" "$xmlsize" "$xml_sha" "$width" "$height"

  # 2. TIFF header (8 bytes) and IFD tail (pinned SHA-256), then layout validation.
  hf="$DOWNLOAD_DIR/tiff/$stem.header"
  tf="$DOWNLOAD_DIR/tiff/$stem.tail"
  if ! { [ -s "$hf" ] && python3 -I "$HELPERS" header "$hf" "$ifd0" 2>/dev/null; }; then
    small_get "$url" "$hf" 1024 --range 0-7
  fi
  python3 -I "$HELPERS" header "$hf" "$ifd0"
  if ! { [ -s "$tf" ] && python3 -I "$HELPERS" tail "$hf" "$tf" "$ifd0" "$size" "$tail_sha" "$width" "$height" >/dev/null 2>&1; }; then
    small_get "$url" "$tf" $((size - ifd0 + 1024)) --range "$ifd0-$((size - 1))"
  fi
  python3 -I "$HELPERS" tail "$hf" "$tf" "$ifd0" "$size" "$tail_sha" "$width" "$height"
  if [ "$p1" != "$((8 + pb))" ] || [ "$pb" != "$((width * height * 2))" ]; then
    echo "FATAL: selection row inconsistent with contiguous two-plane layout: $name" >&2
    exit 1
  fi

  # 3. Lifetime plane: exact byte range, fetched in validated 16 MiB chunks
  #    appended to a .part file; re-runs resume from the .part length.
  out="$DOWNLOAD_DIR/planes/$stem.lifetime_plane1.u16le"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$pb" ] && [ -s "$out.sha256" ]; then
    echo "cache_hit plane=$out"
  else
    part="$out.part"
    touch "$part"
    have="$(stat -c %s "$part")"
    if [ "$have" -gt "$pb" ]; then rm -f "$part"; touch "$part"; have=0; fi
    while [ "$have" -lt "$pb" ]; do
      start=$((p1 + have))
      want=$((pb - have)); [ "$want" -gt "$CHUNK_BYTES" ] && want=$CHUNK_BYTES
      end=$((start + want - 1))
      chunk="$out.chunk"
      ok=0
      for attempt in $(seq 1 "$MAX_CHUNK_ATTEMPTS"); do
        rm -f "$chunk" "$chunk.headers"
        if curl --fail --silent --show-error --location --user-agent "$UA" \
            --retry 5 --retry-delay 5 --retry-all-errors \
            --speed-limit 1024 --speed-time 120 \
            --range "$start-$end" --dump-header "$chunk.headers" --output "$chunk" "$url" \
          && [ "$(stat -c %s "$chunk")" = "$want" ] \
          && python3 -I "$HELPERS" range "$chunk.headers" "$start" "$end" "$size" "$etag"; then
          ok=1
          break
        fi
        echo "retry chunk $stem $start-$end attempt=$attempt"
        sleep $((attempt * 5))
      done
      if [ "$ok" != 1 ]; then
        echo "FATAL: chunk $start-$end of $name failed after $MAX_CHUNK_ATTEMPTS attempts" >&2
        exit 1
      fi
      cat "$chunk" >> "$part"
      rm -f "$chunk" "$chunk.headers"
      have="$(stat -c %s "$part")"
      echo "progress $stem $have/$pb"
    done
    actual_sha="$(sha256sum "$part" | cut -d' ' -f1)"
    if [ "$plane_sha" != "-" ] && [ "$actual_sha" != "$plane_sha" ]; then
      echo "FATAL: plane SHA-256 mismatch for $name: $actual_sha != $plane_sha" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$out"
    printf '%s  %s\n' "$actual_sha" "$(basename "$out")" > "$out.sha256"
    echo "plane_ok $stem bytes=$pb sha256=$actual_sha pinned=$([ "$plane_sha" = "-" ] && echo no || echo yes)"
  fi
  # Re-check pinned digest on cache hits too.
  if [ "$plane_sha" != "-" ]; then
    printf '%s  %s\n' "$plane_sha" "$out" | sha256sum --check --status || {
      echo "FATAL: cached plane SHA-256 mismatch for $name" >&2; exit 1; }
  fi
  n_done+=1
done 3< "$SELECTION"

if [ "$n_done" -ne "$n_total" ] || [ "$n_total" -eq 0 ]; then
  echo "FATAL: completed $n_done of $n_total selected planes" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID planes=$n_done"
