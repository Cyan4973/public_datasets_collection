#!/usr/bin/env bash
# Range-fetch every 40th raw LISST-Holo hologram (plus deterministic fallbacks
# for dark frames) from BCO-DMO dataset 718403 RAW.zip (12.26 GB ZIP64,
# CC BY 4.0). The whole archive is never downloaded.
#
# 1. Dataset page (markdown): must carry the CC BY 4.0 license line and list RAW.zip.
# 2. RAW.zip tail (last 65,536 bytes) -> ZIP64 EOCD; entry count, CD offset and
#    size must equal the pins in scripts/holo_tool.py.
# 3. Exact central directory (930,698 bytes, SHA-256 pinned): 9,142 deflated
#    members; the two '004-NNNN copy.pgm' duplicates are dropped, leaving
#    9,140 canonical frames in central-directory order.
# 4. Slot s = 0..228 covers canonical members 40s..40s+39. Candidate 40s is
#    fetched (local header + deflate data, byte span up to the next local
#    header), the local header re-parsed with its own name/extra lengths,
#    inflated, CRC-32 checked, PGM header and instrument trailer validated.
#    A dark/degenerate frame (pixel range < 64 or modal value > 50 %) makes
#    the next member of the same window the candidate; all fetched candidates
#    are kept so build.sh can re-derive the selection locally.
#
# datadocs.bco-dmo.org answers with a 307 to a presigned S3 URL that expires
# after 3600 s. The signed URL is never reused or hard-coded: every request
# (including curl retries) starts again from the stable datadocs URL. Note that
# curl --dump-header records the 307 'location:' header (the full, short-lived
# presigned URL) in the *.h header files next to each cached span.
# Every range response must be HTTP 206 with the exact Content-Range and total.
# Re-runs reuse validated cached spans; FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bcodmo_magi_lisst_holo_inline_holograms_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/holo_tool.py"
PAGE_URL="https://www.bco-dmo.org/dataset/718403.md"
ZIP_URL="https://datadocs.bco-dmo.org/dataset/718403/file/8XB0xvMuYp2MM4/RAW.zip"
ZIP_TOTAL=12256385706
UA="openzl-public-datasets-bcodmo/1.0"
INTERVAL="${REQUEST_INTERVAL:-0.2}"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DL/members" "$DL/tail.bin" "$DL/tail.bin.h" "$DL/cd.bin" "$DL/cd.bin.h" "$DL/dataset_718403.md"
fi
mkdir -p "$DL/members"

py() { python3 -I "$TOOL" "$@"; }

# range START END OUT : exact inclusive byte range of RAW.zip, headers to OUT.h.
range() {
  local start="$1" end="$2" out="$3"
  rm -f "$out.part" "$out.h.part"
  curl --fail --silent --show-error --location --retry 8 --retry-all-errors --retry-max-time 900 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((end - start + 1 + 4096))" --user-agent "$UA" \
    --range "$start-$end" --dump-header "$out.h.part" --output "$out.part" "$ZIP_URL"
  mv "$out.h.part" "$out.h"
  mv "$out.part" "$out"
  sleep "$INTERVAL"
}

# 1. license evidence
curl --fail --silent --show-error --location --retry 5 --retry-all-errors --connect-timeout 30 \
  --max-time 300 --max-filesize 2000000 --user-agent "$UA" --output "$DL/dataset_718403.md.part" "$PAGE_URL"
mv "$DL/dataset_718403.md.part" "$DL/dataset_718403.md"
py check-page --page "$DL/dataset_718403.md"

# 2. tail -> central directory location
t="$DL/tail.bin"
ts=$((ZIP_TOTAL - 65536)); te=$((ZIP_TOTAL - 1))
if [ ! -s "$t" ] || ! py check-range --headers "$t.h" --file "$t" --start "$ts" --end "$te" --total "$ZIP_TOTAL" >/dev/null 2>&1; then
  range "$ts" "$te" "$t"
fi
py check-range --headers "$t.h" --file "$t" --start "$ts" --end "$te" --total "$ZIP_TOTAL"
read -r cs ce <<<"$(py locate --tail "$t")"

# 3. exact central directory
c="$DL/cd.bin"
if [ ! -s "$c" ] || ! py check-cd --cd "$c" >/dev/null 2>&1; then
  range "$cs" "$ce" "$c"
fi
py check-range --headers "$c.h" --file "$c" --start "$cs" --end "$ce" --total "$ZIP_TOTAL"
py check-cd --cd "$c"

# 4. one frame per 40-member slot
n_slots=229
n_emit=0; n_fallback=0; n_fetch=0; n_empty=0
for ((slot = 0; slot < n_slots; slot++)); do
  chosen=""
  for ((attempt = 0; attempt < 40; attempt++)); do
    cand="$(py candidate --cd "$c" --slot "$slot" --attempt "$attempt")"
    [ "$cand" = "NONE" ] && break
    read -r idx name ms me <<<"$cand"
    m="$DL/members/${name%.pgm}.zipspan"
    set +e
    if [ -s "$m" ]; then py check-member --cd "$c" --file "$m" --index "$idx" >/dev/null 2>&1; rc=$?; else rc=1; fi
    set -e
    if [ "$rc" != 0 ] && [ "$rc" != 3 ]; then
      range "$ms" "$me" "$m"
      n_fetch=$((n_fetch + 1))
      py check-range --headers "$m.h" --file "$m" --start "$ms" --end "$me" --total "$ZIP_TOTAL"
      set +e
      py check-member --cd "$c" --file "$m" --index "$idx"
      rc=$?
      set -e
    fi
    if [ "$rc" = 0 ]; then chosen="$name"; break; fi
    if [ "$rc" != 3 ]; then echo "FATAL: slot $slot member $name failed validation" >&2; exit 1; fi
    echo "slot $slot: $name degenerate, trying next member"
    n_fallback=$((n_fallback + 1))
  done
  if [ -z "$chosen" ]; then
    echo "WARN: slot $slot has no non-degenerate frame"
    n_empty=$((n_empty + 1))
  else
    n_emit=$((n_emit + 1))
  fi
  if [ $((slot % 10)) = 0 ]; then echo "slot $slot/$n_slots chosen=$chosen fetched=$n_fetch"; fi
done

echo "slots=$n_slots frames=$n_emit degenerate_fallbacks=$n_fallback empty_slots=$n_empty fetched_now=$n_fetch"
if [ "$n_emit" -lt 200 ]; then
  echo "FATAL: only $n_emit frames selected (expected about 229)" >&2
  exit 1
fi
du -sb "$DL" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
