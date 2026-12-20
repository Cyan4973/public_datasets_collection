#!/usr/bin/env bash
# Fetch, by exact byte range, the parts of the 44 pinned S-BIAD3605 3-D MINFLUX
# MAT v5 exports this recipe needs: the structural element headers (to re-walk
# the MAT chain locally), the final-iteration itr and dcr columns of the 'itr'
# struct, and the top-level vld flags. The ~9.08 GB of whole files is never
# fetched (about 58 MB of ranges in total).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad3605_minflux_npc_detector_channel_ratio_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
HELPERS="$RECIPE_DIR/scripts/fetch_helpers.py"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/605/S-BIAD3605"
UA="openzl-public-datasets-bia-minflux/1.0"
MAX_ATTEMPTS=10
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/mat" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Small metadata objects (the EBI FTP-over-HTTPS front end intermittently
# answers 403 / empty replies / truncated bodies, so retry generously).
small_get() {
  local url="$1" out="$2" maxsize="$3" attempt
  for attempt in 1 2 3 4 5 6; do
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 6 --retry-delay 5 --retry-all-errors --max-time 300 \
        --max-filesize "$maxsize" --output "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry small_get attempt=$attempt url=$url"
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

small_get "$BASE/S-BIAD3605.json" "$DOWNLOAD_DIR/meta/S-BIAD3605.json" 5000000
python3 -I "$HELPERS" study "$DOWNLOAD_DIR/meta/S-BIAD3605.json"
small_get "$BASE/Files/File_list.json" "$DOWNLOAD_DIR/meta/File_list.json" 5000000
python3 -I "$HELPERS" filelist "$DOWNLOAD_DIR/meta/File_list.json" "$SELECTION"

# One exact byte range -> file, validated: HTTP 206, exact Content-Range with
# the pinned total size, pinned ETag, exact length.
range_get() {
  local url="$1" start="$2" len="$3" size="$4" etag="$5" out="$6" attempt end
  end=$((start + len - 1))
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -f "$out.part" "$out.headers"
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 5 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --range "$start-$end" --dump-header "$out.headers" --output "$out.part" "$url" \
      && [ "$(stat -c %s "$out.part")" = "$len" ] \
      && python3 -I "$HELPERS" range "$out.headers" "$start" "$end" "$size" "$etag"; then
      mv "$out.part" "$out"
      rm -f "$out.headers"
      return 0
    fi
    echo "retry range $start-$end attempt=$attempt url=$url"
    sleep $((attempt * 5))
  done
  echo "FATAL: range $start-$end of $url failed after $MAX_ATTEMPTS attempts" >&2
  return 1
}

declare -i n_done=0 n_total=0
while IFS=$'\t' read -r -u 3 name treatment rel size etag n k hdr_spec hdr_bytes hdr_sha itr_off dcr_off vld_off; do
  case "$name" in ''|'#'*|file_name) continue ;; esac
  n_total+=1
  stem="${name%.mat}"
  url="$BASE/Files/$rel"
  fdir="$DOWNLOAD_DIR/mat/$stem"
  mkdir -p "$fdir"
  echo "--- $treatment $stem (N=$n K=$k size=$size)"

  if [ -s "$fdir/.complete" ] && (cd "$fdir" && sha256sum --check --status .complete) \
     && python3 -I "$HELPERS" bulk "$SELECTION" "$name" "$fdir" >/dev/null; then
    echo "cache_hit $stem"
    n_done+=1
    continue
  fi
  rm -f "$fdir/.complete"

  # 1. Structural element headers (all MAT tags/flags/dims/names up to each
  #    element's data), one curl run reusing the connection; SHA-256 pinned.
  if ! [ -s "$fdir/headers.bin" ]; then
    ok=0
    for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
      rm -f "$fdir"/frag*.part
      python3 -I "$HELPERS" curlcfg "$SELECTION" "$name" "$BASE/Files" "$UA" "$fdir" > "$fdir/headers.curlrc"
      if curl --config "$fdir/headers.curlrc" && python3 -I "$HELPERS" headers "$SELECTION" "$name" "$fdir"; then
        ok=1
        break
      fi
      echo "retry headers $stem attempt=$attempt"
      sleep $((attempt * 5))
    done
    rm -f "$fdir/headers.curlrc" "$fdir"/frag*.part
    [ "$ok" = 1 ] || { echo "FATAL: header fragments of $name failed" >&2; exit 1; }
  fi
  [ "$(sha256sum "$fdir/headers.bin" | cut -d' ' -f1)" = "$hdr_sha" ] || {
    echo "FATAL: headers.bin SHA-256 mismatch for $name" >&2; rm -f "$fdir/headers.bin"; exit 1; }

  # 2. Bulk columns: final-iteration itr (int32, validation only), final-iteration
  #    dcr (float64, the primary payload), top-level vld (uint8 filter).
  [ -s "$fdir/itr_last.i32le" ] && [ "$(stat -c %s "$fdir/itr_last.i32le")" = "$((n * 4))" ] \
    || range_get "$url" "$itr_off" "$((n * 4))" "$size" "$etag" "$fdir/itr_last.i32le"
  [ -s "$fdir/dcr_last.f64le" ] && [ "$(stat -c %s "$fdir/dcr_last.f64le")" = "$((n * 8))" ] \
    || range_get "$url" "$dcr_off" "$((n * 8))" "$size" "$etag" "$fdir/dcr_last.f64le"
  [ -s "$fdir/vld.u8" ] && [ "$(stat -c %s "$fdir/vld.u8")" = "$n" ] \
    || range_get "$url" "$vld_off" "$n" "$size" "$etag" "$fdir/vld.u8"

  # 3. Semantic validation: itr == 9 everywhere, vld in {0,1}, valid dcr finite in [0,1].
  if ! python3 -I "$HELPERS" bulk "$SELECTION" "$name" "$fdir"; then
    rm -f "$fdir/itr_last.i32le" "$fdir/dcr_last.f64le" "$fdir/vld.u8"
    echo "FATAL: semantic validation failed for $name" >&2
    exit 1
  fi
  (cd "$fdir" && sha256sum headers.bin itr_last.i32le dcr_last.f64le vld.u8 > .complete.part && mv .complete.part .complete)
  n_done+=1
done 3< "$SELECTION"

if [ "$n_done" -ne "$n_total" ] || [ "$n_total" -ne 44 ]; then
  echo "FATAL: completed $n_done of $n_total selected files (expected 44)" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_done"
