#!/usr/bin/env bash
# Footer-driven range projection of the CESNET-QUICEXT-25 canonical flow parquet on Hugging Face
# (Lystea/CESNET-QUICEXT25-PARQUET, pinned revision, CC BY 4.0). For each of the 24 pinned
# collection days in days.tsv (the 1st and 15th of every month, 2024-06-01 .. 2025-05-15) this
# fetches ONLY:
#   * the 8-byte parquet trailer and the footer (11-22 KB)
#   * the ppi_ipt.list.element column chunk of every row group (the primary payload)
#   * the ppi_len column chunk of every row group (7-550 KB per day; used only to cross-check
#     flow boundaries and leaf counts, never emitted)
# Whole day files (1.5-91 MB each) are never fetched. Projected total: 196,026,092 bytes.
# Validation: the resolve redirect must report the pinned X-Linked-Size and X-Linked-ETag (the LFS
# sha256 from the HF tree API), every range response must be HTTP 206 with exactly the requested
# length and a Content-Range total equal to the pinned file size, the footer must have the pinned
# length and sha256, and every fetched chunk must decode fully (row counts, ppi_len == list lengths,
# leaf count == sum(ppi_len), no null/empty lists, every ppi_ipt float an exact integer in 0..65535).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REV="4180d7d97e440e7fdf9e43693e052509074999a4"
BASE_URL="https://huggingface.co/datasets/Lystea/CESNET-QUICEXT25-PARQUET/resolve/$REV"
UA="openzl-public-datasets-cesnet-quicext25-ppi/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/cesnet_ppi.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

python3 -I -B "$RECIPE_DIR/scripts/selftest_cesnet_pq.py"

# range_get URL START LENGTH TOTAL DEST : exact-length 206 response of the pinned object, or failure.
range_get() {
  local url="$1" start="$2" len="$3" total="$4" dest="$5" end code got crange
  end=$((start + len - 1))
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$len" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    return 0
  fi
  rm -f "$dest" "$dest.part" "$dest.hdr"
  for attempt in 1 2 3 4 5 6; do
    code="$(curl --silent --show-error --location --range "$start-$end" \
      --max-filesize $((len + 4096)) --speed-limit 1024 --speed-time 120 \
      --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
      --dump-header "$dest.hdr" --output "$dest.part" --write-out '%{http_code}' "$url" || true)"
    got="$(stat -c %s "$dest.part" 2>/dev/null || echo 0)"
    crange="$(tr -d '\r' < "$dest.hdr" 2>/dev/null | awk -F': ' 'tolower($1)=="content-range"{v=$2} END{print v}')"
    if [ "$code" = "206" ] && [ "$got" = "$len" ] && [ "$crange" = "bytes $start-$end/$total" ]; then
      mv "$dest.part" "$dest"
      rm -f "$dest.hdr"
      return 0
    fi
    echo "range_get retry $attempt: $url bytes=$start-$end http=$code got=$got content-range='$crange'" >&2
    rm -f "$dest.part" "$dest.hdr"
    sleep $((attempt * 5))
  done
  echo "ERROR: range GET failed: $url bytes=$start-$end" >&2
  return 1
}

total=0
ndays=0
while IFS=$'\t' read -r day file size lfs flen fsha rows rgs nvals iptb lenb; do
  case "$day" in ''|'#'*) continue ;; esac
  url="$BASE_URL/$file"
  dir="$DOWNLOAD_DIR/$day"
  mkdir -p "$dir"

  # 1. pin check: the resolve redirect advertises the LFS object size and sha256
  head="$(curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$url" | tr -d '\r')"
  r_size="$(awk -F': ' 'tolower($1)=="x-linked-size"{v=$2} END{print v}' <<<"$head")"
  r_etag="$(awk -F': ' 'tolower($1)=="x-linked-etag"{v=$2} END{print v}' <<<"$head" | tr -d '"')"
  if [ "$r_size" != "$size" ] || [ "$r_etag" != "$lfs" ]; then
    echo "ERROR: $day remote object differs: x-linked-size=$r_size x-linked-etag=$r_etag (pinned $size $lfs)" >&2
    exit 1
  fi

  # 2. footer: trailer -> pinned length -> exact footer range -> pinned sha256
  range_get "$url" $((size - 8)) 8 "$size" "$dir/tail8.bin"
  meta_len="$("${PY[@]}" footer-len "$dir/tail8.bin")"
  if [ $((meta_len + 8)) != "$flen" ]; then
    echo "ERROR: $day footer length $((meta_len + 8)) != pinned $flen" >&2
    exit 1
  fi
  range_get "$url" $((size - flen)) "$flen" "$size" "$dir/footer.bin"
  if [ "$(sha256sum "$dir/footer.bin" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $day footer sha256 differs from the pinned value" >&2
    rm -f "$dir/footer.bin"
    exit 1
  fi

  # 3. plan the ppi_ipt and ppi_len chunks of every row group, then fetch them
  "${PY[@]}" plan "$dir/footer.bin" "$size" > "$dir/plan.tsv"
  day_bytes=$((flen + 8))
  while IFS=$'\t' read -r rg col start len; do
    range_get "$url" "$start" "$len" "$size" "$dir/rg$rg.$col.bin"
    day_bytes=$((day_bytes + len))
  done < "$dir/plan.tsv"
  if [ "$day_bytes" != $((flen + 8 + iptb + lenb)) ]; then
    echo "ERROR: $day fetched $day_bytes bytes, pinned plan says $((flen + 8 + iptb + lenb))" >&2
    exit 1
  fi

  # 4. semantic validation: decode every fetched chunk
  "${PY[@]}" check "$dir" "$size" "$rows"
  total=$((total + day_bytes))
  ndays=$((ndays + 1))
  echo "[$(date -Is)] $day ok bytes=$day_bytes"
done < "$RECIPE_DIR/days.tsv"

if [ "$ndays" != 24 ]; then
  echo "ERROR: expected 24 pinned days, processed $ndays" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ndays fetched_bytes=$total"
